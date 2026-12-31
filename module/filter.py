"""Filter for download"""

import operator
import re
from datetime import datetime
from itertools import pairwise
from typing import Any, Optional, Tuple

from ply import lex, yacc

from utils.format import get_byte_from_str
from utils.meta_data import MetaData, NoneObj, ReString


_COMPARISONS = {
    ">": operator.gt,
    "<": operator.lt,
    ">=": operator.ge,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
    "=": operator.eq,  # Legacy syntax, rejected during preflight.
}
# As token types.
_LOGIC = {"AND", "OR", "LAND", "LOR"}
_SIGNS = _LOGIC | {"GE", "LE", "EQ", "NE", "=", "<", ">"}


# pylint: disable = R0904
class BaseFilter:
    """for normal filter"""

    def __init__(self, debug: bool = False):
        """
         Parameters
        ----------
        debug: bool
            If output debug info

        """
        self.names: dict = {}
        self.preflight = False
        self._skipping = False
        self.failed_clause = ""
        self.debug = debug
        # Build the lexer and parser
        self.lexer = lex.lex(module=self)
        self.yacc = yacc.yacc(module=self, write_tables=False, debug=False)

    def reset(self):
        """Reset all symbol"""
        self.names.clear()

    def exec(self, filter_str: str) -> Any:
        """Exec filter str"""
        # A syntax error can interrupt a skipped branch before its reduction.
        self._skipping = False
        self.failed_clause = ""
        # PLY otherwise uses the lexer from the most recently created filter.
        return self.yacc.parse(filter_str, lexer=self.lexer, debug=self.debug)

    def _output(self, output_str: str):
        """For print debug info"""
        if self.debug:
            print(output_str)

    reserved = {
        "and": "AND",
        "or": "OR",
    }

    tokens = (
        "NAME",
        "NUMBER",
        "GE",
        "LE",
        "LOR",
        "LAND",
        "STRING",
        "RESTRING",
        "BYTE",
        "EQ",
        "NE",
        "TIME",
        "AND",
        "OR",
    )

    literals = ["=", "+", "-", "*", "/", "(", ")", ">", "<"]

    # t_NAME = r'[a-zA-Z_][a-zA-Z0-9_]*'
    t_GE = r">="
    t_LE = r"<="
    t_LOR = r"\|\|"
    t_LAND = r"&&"
    t_EQ = r"=="
    t_NE = r"!="

    def t_BYTE(self, t):
        r"\d{1,}(B|KB|MB|GB|TB)"
        t.value = get_byte_from_str(t.value)
        t.type = "NUMBER"
        return t

    def t_TIME(self, t):
        r"\d{4}-\d{1,2}-\d{1,2}[ ]{1,}\d{1,2}:\d{1,2}:\d{1,2}"
        t.value = datetime.strptime(t.value, "%Y-%m-%d %H:%M:%S")
        return t

    def t_STRING(self, t):
        r"'.*?'"
        # r"'([^\\']+|\\'|\\\\)*'"
        t.value = t.value[1:-1]
        return t

    def t_RESTRING(self, t):
        r"r'.*?'"
        # r"r'([^\\']+|\\'|\\\\)*'"
        t.value = t.value[2:-1]
        return t

    def t_NAME(self, t):
        r"[a-zA-Z_][a-zA-Z0-9_]*"
        t.type = BaseFilter.reserved.get(t.value, "NAME")
        return t

    def t_NUMBER(self, t):
        r"\d+"
        t.value = int(t.value)
        return t

    t_ignore = " \t"

    def t_newline(self, t):
        r"\n+"
        t.lexer.lineno += t.value.count("\n")

    def t_error(self, t):
        """print error"""
        if self.preflight:
            raise ValueError("Invalid filter character")
        print(f"Illegal character '{t.value[0]}'")
        t.lexer.skip(1)

    precedence = (
        ("left", "LOR", "OR"),
        ("left", "LAND", "AND"),
        ("left", "EQ", "NE"),
        ("nonassoc", ">", "<", "GE", "LE"),
        ("left", "+", "-"),
        ("left", "*", "/"),
        ("right", "UMINUS"),
    )

    def p_statement_assign(self, p: yacc.YaccProduction) -> None:
        'statement : NAME "=" expression'
        if self.preflight:
            raise ValueError("Use == for comparison")
        self.p_expression_compare(p)

    def p_statement_expr(self, p: yacc.YaccProduction) -> None:
        "statement : expression"
        self._output(p[1])
        p[0] = p[1]
        # Keep the source of the first failed AND clause, never the values
        # substituted from a message. A failed OR is one collective decision.
        if not self.preflight and not p[0]:
            start, end = getattr(p.slice[1], "failed_span", (None, None))
            self.failed_clause = self.lexer.lexdata[start:end].strip()

    def p_expression_binop(self, p: yacc.YaccProduction) -> None:
        """expression : expression '+' expression
        | expression '-' expression
        | expression '*' expression
        | expression '/' expression"""
        # Missing operands propagate through arithmetic until a comparison fails.
        if self._skipping or p[1] is None or p[3] is None:
            p[0] = None
            return
        self.check_type(p)
        if self.preflight and (type(p[1]) is bool or type(p[3]) is bool):
            raise ValueError("Boolean arithmetic is not supported")
        if isinstance(p[1], NoneObj):
            p[1] = 0
        if isinstance(p[3], NoneObj):
            p[3] = 0

        if p[2] == "+":
            p[0] = p[1] + p[3]
        elif p[2] == "-":
            p[0] = p[1] - p[3]
        elif p[2] == "*":
            p[0] = p[1] * p[3]
        elif p[2] == "/":
            if not self.preflight and p[3] == 0:
                p[0] = None
                return
            p[0] = p[1] / p[3]

        self._output(f"binop {p[1]} {p[2]} {p[3]} = {p[0]}")

    def p_expression_uminus(self, p: yacc.YaccProduction) -> None:
        "expression : '-' expression %prec UMINUS"
        if self._skipping or p[2] is None:
            p[0] = None
            return
        if self.preflight and type(p[2]) is bool:
            raise ValueError("Boolean arithmetic is not supported")
        p[0] = -p[2]

    def p_expression_compare(self, p: yacc.YaccProduction) -> None:
        """expression : expression '>' expression
        | expression '<' expression
        | expression GE expression
        | expression LE expression
        | expression EQ expression
        | expression NE expression"""
        if self._skipping:
            return
        self.check_type(p)
        left, op, right = p[1], p[2], p[3]
        if isinstance(left, NoneObj) or isinstance(right, NoneObj):
            p[0] = True
            return

        if left is None or right is None:
            p[0] = False
            return

        if op in ("==", "!=", "=") and (
            isinstance(left, ReString) or isinstance(right, ReString)
        ):
            pattern, text = (left, right) if isinstance(left, ReString) else (right, left)
            if not isinstance(text, str):
                p[0] = False
                return
            # Captions keep their line breaks, so "." has to match them too.
            flags = re.MULTILINE | re.DOTALL
            matched = re.fullmatch(pattern.re_string, text, flags) is not None
            p[0] = not matched if op == "!=" else matched
        else:
            p[0] = _COMPARISONS[op](left, right)
        self._output(f"{left} {op} {right} = {p[0]}")

    def p_expression_group(self, p):
        "expression : '(' expression ')'"
        p[0] = p[2]

    def p_expression_number(self, p):
        "expression : NUMBER"
        p[0] = p[1]

    def p_expression_time(self, p):
        "expression : TIME"
        p[0] = p[1]

    def p_expression_byte(self, p):
        "expression : BYTE"
        p[0] = p[1]

    def p_expression_name(self, p: yacc.YaccProduction) -> None:
        "expression : NAME"
        if self._skipping:
            return
        try:
            p[0] = self.names[p[1]]
        except Exception as e:
            self._output(f"Undefined name '{p[1]}'")
            raise ValueError(f"Undefined name {p[1]}") from e
            # FIXME: not support not exist name
            # p[0] = NoneObj()

    def p_logic_guard(self, p: yacc.YaccProduction) -> None:
        "logic_guard :"
        # PLY reduces this empty production immediately after the operator.
        # Save the enclosing guard on the parse stack for nested expressions.
        p[0] = self._skipping
        if self.preflight or self._skipping:
            return
        left, op = p[-2], p[-1]
        self._skipping = bool(left) if op in ("or", "||") else not left

    def p_expression_logic(self, p: yacc.YaccProduction) -> None:
        """expression : expression LOR logic_guard expression
        | expression LAND logic_guard expression
        | expression OR logic_guard expression
        | expression AND logic_guard expression"""
        self._skipping = p[3]
        if self._skipping:
            return
        if self.preflight and (type(p[1]) is not bool or type(p[4]) is not bool):
            raise ValueError("Logical operators require two comparisons")
        if p[2] in ("or", "||"):
            p[0] = p[1] or p[4]
        else:
            p[0] = p[1] and p[4]
            if not self.preflight and not p[0]:
                if not p[1]:
                    start, end = getattr(p.slice[1], "failed_span", (None, None))
                    p.slice[0].failed_span = start, end or p.lexpos(2)
                else:
                    p.slice[0].failed_span = p.lexpos(2) + len(p[2]), None

    def p_expression_string(self, p):
        "expression : STRING"
        p[0] = p[1]

    def p_expression_restring(self, p):
        "expression : RESTRING"
        p[0] = ReString(p[1])
        self._output("RESTRING : " + p[0].re_string)

    # pylint: disable = C0116
    def p_error(self, p):
        if p:
            raise ValueError(f"Syntax error at '{p.value}'")

        raise ValueError("Syntax error at EOF")

    def check_type(self, p):
        """Check filter type if is right"""
        if self.preflight:
            left, op, right = type(p[1]), p[2], type(p[3])
            if bool in (left, right):
                if left is right and op in ("==", "!="):
                    return
                raise ValueError("Booleans only support equality with another boolean")
            if ReString in (left, right):
                if str in (left, right) and op in ("==", "!="):
                    return
                raise ValueError("A regular expression must be compared with text")
            if left in (int, float) and right in (int, float):
                return
            if left is not right or left not in (str, datetime):
                raise ValueError("Incompatible filter operands")
            return
        if p[1] is None or p[1] is NoneObj or p[3] is None or p[3] is NoneObj:
            return
        if isinstance(p[1], str):
            if not isinstance(p[3], str) and not isinstance(p[3], ReString):
                raise ValueError(f"{p[1]} is str but {p[3]} is not")
        elif type(p[1]) in (int, float):
            if type(p[3]) not in (int, float):
                raise ValueError(f"{p[1]} is {type(p[1]).__name__} but {p[3]} is not")
        elif isinstance(p[1], bool):
            if not isinstance(p[3], bool):
                raise ValueError(f"{p[1]} is bool but {p[3]} is not")
        elif isinstance(p[1], datetime):
            if not isinstance(p[3], datetime):
                raise ValueError(f"{p[1]} is datetime but {p[3]} is not")


class Filter:
    """filter for telegram download"""

    def __init__(self):
        self.filter = BaseFilter()
        self._validator = None

    def fields(self, expression: str) -> set[str]:
        """Read actual identifiers without changing a running parser's input."""
        lexer = self.filter.lexer.clone()
        lexer.input(expression)
        return {token.value for token in lexer if token.type == "NAME"}

    def topics(self, expression: Optional[str]) -> set[int]:
        """The only forum topics a rule can accept. Empty when there may be others.

        A rule has no "not". What fails while every other comparison holds always fails.
        """
        lexer = self.filter.lexer.clone()
        lexer.input(expression or "")
        try:
            tokens = list(lexer)
            kinds = [token.type for token in tokens]
            signs = [kind for kind in kinds if kind in _SIGNS]
            # Calculated topics are not in the rule, and "(a) == (b)" also holds when both fail.
            if not {"+", "-", "*", "/"}.isdisjoint(kinds) or any(
                a not in _LOGIC and b not in _LOGIC for a, b in pairwise(signs)
            ):
                return set()
            written = {token.value for token in tokens if token.type == "NUMBER"}
            trial = BaseFilter()
            trial.names = {token.value: NoneObj() for token in tokens if token.type == "NAME"}
            accepted = set()
            # The numbers in between stand for every topic that the rule does not name.
            for topic in {n + step for n in written for step in (-1, 0, 1)}:
                trial.names |= {"topic_id": topic, "message_thread_id": topic}
                if trial.exec(expression):
                    accepted.add(topic)
        except Exception:
            return set()
        return accepted if accepted <= written and all(0 < topic < 2**31 for topic in accepted) else set()

    def validate_rule(self, expression: str) -> Tuple[bool, Optional[str]]:
        """Check a task before admission, independently of the last Telegram row."""
        if not isinstance(expression, str) or not expression.strip():
            return False, "Expected a filter expression"
        if self._validator is None:
            parser = BaseFilter()
            parser.preflight = True
            parser.names = MetaData(
                message_date=datetime(2022, 8, 5), message_id=8,
                message_caption="caption", media_file_size=1024, media_width=640,
                media_height=480, media_file_name="example.mp4", media_duration=10,
                media_type="video", file_extension="mp4", sender_id=5,
                sender_name="sender", reply_to_message_id=7, message_thread_id=1,
            ).data()
            self._validator = parser
        try:
            if type(self._validator.exec(expression)) is not bool:
                return False, "Expected a boolean filter"
        except Exception as exc:
            return False, str(exc)
        return True, None

    def set_meta_data(self, meta_data: MetaData):
        """Set meta data for filter"""
        self.filter.reset()
        self.filter.names = meta_data.data()

    def set_debug(self, debug: bool):
        """Set Filter Debug Model"""
        self.filter.debug = debug

    def exec(self, filter_str: str) -> bool:
        """Exec filter str"""

        if self.filter.names:
            res = self.filter.exec(filter_str)
            if isinstance(res, bool):
                return res
            return False
        raise ValueError("meta data cannot be empty!")

    def check_filter(self, filter_str: str) -> Tuple[bool, Optional[str]]:
        """check filter str"""
        try:
            return self.exec(filter_str) is not None, None
        except Exception as e:
            return False, str(e)
