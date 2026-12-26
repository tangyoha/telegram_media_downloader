// Small, reversible subset of TMD's download_filter. Never execute a user pattern.
export const media = ['photo', 'video', 'document', 'audio', 'voice', 'video_note'];
export const mediaLabel = (v, t) => t('media.' + (v === 'video_note' ? 'videoNote' : v));
export const maxFilterLength = 2048;
export const filterLength = (text) => [...text].length;
const factors = new Map([
  ['KB', 1024],
  ['MB', 1024 ** 2],
  ['GB', 1024 ** 3],
]);
const numbers = ['==', '!=', '>', '>=', '<', '<='];
const lists = ['==', '!='];
export const topicIds = (value) => (Array.isArray(value) ? value : value ? [value] : []).map(String);
export const sameTopicIds = (ids, next) =>
  ids.length === next.length && ids.every((id, i) => id === next[i]);
export const isMessageId = (value) => /^[1-9]\d{0,9}$/.test(value) && +value <= 2147483647;
const texts = ['contains', 'excludes', '==', '!='];
export const operators = new Map([
  ['media_type', lists],
  ['file_extension', lists],
  ['file_size', numbers],
  ['id', numbers],
  ['topic_id', numbers],
  ['media_duration', numbers],
  ['file_name', texts],
  ['caption', texts],
  ['message_date', ['>=', '<']],
]);
const invalidText = (s) => typeof s !== 'string' || !s.trim() || /[\x00-\x1f]/.test(s);
const validDay = (s) => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s) || s.startsWith('0000')) return false;
  const d = new Date(s + 'T00:00:00Z');
  return Number.isFinite(+d) && d.toISOString().slice(0, 10) === s;
};

export function error(row) {
  const { field, op, value, unit } = row || {};
  const ops = operators.get(field);
  if (!ops) return 'filter.invalid';
  if (!ops.includes(op)) return 'filter.invalid';
  if (field === 'topic_id' && Array.isArray(value)) {
    if (!lists.includes(op) || !value.length || !value.every(isMessageId)) return 'picker.invalid';
    if (new Set(topicIds(value)).size !== value.length) return 'filter.invalid';
  } else if (ops === lists) {
    if (!Array.isArray(value) || !value.length || value.some(invalidText))
      return field === 'media_type' ? 'filter.chooseType' : 'filter.extension';
    if (field === 'media_type' && value.some((s) => !media.includes(s))) return 'filter.chooseType';
    if (
      field === 'file_extension' &&
      value.some((s) => !/^[\p{L}\p{N}_+-]+$/u.test(s) || s !== s.toLowerCase())
    )
      return 'filter.extension';
    if (new Set(value).size !== value.length) return 'filter.invalid';
  } else if (ops === numbers) {
    if (!/^\d+$/.test(String(value ?? ''))) return 'filter.integer';
    if (field === 'file_size' && !factors.has(unit)) return 'filter.invalid';
    if (!Number.isSafeInteger(+value * (field === 'file_size' ? factors.get(unit) : 1)))
      return 'filter.large';
  } else if (ops === texts) {
    if (invalidText(value)) return 'filter.singleLine';
  } else if (!validDay(value)) return 'filter.validDay';
  return '';
}

// Python uses fullmatch. Escape the user's literal, including the delimiter.
const escapeLiteral = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/'/g, '\\x27');
const logic = (join) => (join === 'or' ? ' || ' : ' && ');
function encode({ field, op, value, unit }) {
  const ops = operators.get(field);
  if (Array.isArray(value)) {
    const parts = value.map((s) => field + ' ' + op + ' ' + (field === 'topic_id' ? s : "'" + s + "'"));
    return parts.length === 1 ? parts[0] : '(' + parts.join(op === '==' ? ' || ' : ' && ') + ')';
  }
  if (ops === texts) {
    if (op === 'contains' || op === 'excludes')
      return field + (op === 'contains' ? ' == ' : ' != ') + "r'(?s).*" + escapeLiteral(value) + ".*'";
    return (
      field + ' ' + op + ' ' + (value.includes("'") ? "r'" + escapeLiteral(value) + "'" : "'" + value + "'")
    );
  }
  return (
    field +
    ' ' +
    op +
    ' ' +
    value +
    (field === 'file_size' ? unit : field === 'message_date' ? ' 00:00:00' : '')
  );
}

export function serialize(rows, join = 'and') {
  if (!rows.length || rows.some(error)) return '';
  return rows.map(encode).join(logic(join));
}

// Raw expressions may use nesting or the legacy message_thread_id alias.
// Match field names outside quoted literals and regular expressions only.
export function hasTopicRule(expr, model = parse(expr)) {
  if (model) return model.rows.some((row) => row.field === 'topic_id');
  return /\b(?:topic_id|message_thread_id)\b/.test(expr.replace(/'[^']*'|"[^"]*"/g, ' '));
}

// Only the simple AND form is editable from the task shortcut. Leave advanced
// rules intact and route them through the full filter editor instead.
export function topicSelection(expr) {
  const model = parse(expr);
  if (!model || (model.join === 'or' && model.rows.length > 1)) return null;
  const topics = model.rows.filter((r) => r.field === 'topic_id');
  if (topics.length > 1 || (topics.length && topics[0].op !== '==')) return null;
  const ids = topicIds(topics[0]?.value);
  if (!ids.every(isMessageId)) return null;
  const rest = model.rows.filter((r) => r.field !== 'topic_id');
  return {
    ids,
    // Keep compact syntax for unchanged IDs. The picker still confirms the current source.
    withIds: (value) =>
      sameTopicIds(ids, value)
        ? expr
        : serialize(value.length ? [{ field: 'topic_id', op: '==', value }, ...rest] : rest),
  };
}

export function presetWithTopics(model, rows) {
  const topics = model?.rows.filter((r) => r.field === 'topic_id') || [];
  if (model?.join === 'or' && topics.length > 1 && topics.every((r) => r.op === '==')) {
    const ids = [...new Set(topics.flatMap((r) => topicIds(r.value)))];
    if (ids.every(isMessageId)) return [{ ...topics[0], value: ids }, ...rows];
  }
  return [...topics, ...rows];
}

export function test(row, file) {
  if (error(row)) return false;
  const { field, op, value, unit } = row;
  const actual = file?.[field];
  if (actual == null) return false;
  if (Array.isArray(value)) {
    const found = field === 'topic_id' ? topicIds(value).includes(String(actual)) : value.includes(actual);
    return op === '==' ? found : !found;
  }
  if (op === 'contains' || op === 'excludes') return (op === 'contains') === String(actual).includes(value);
  const rhs =
    operators.get(field) === numbers ? +value * (field === 'file_size' ? factors.get(unit) : 1) : value;
  switch (op) {
    case '==':
      return actual === rhs;
    case '!=':
      return actual !== rhs;
    case '<':
      return actual < rhs;
    case '>':
      return actual > rhs;
    case '<=':
      return actual <= rhs;
    case '>=':
      return actual >= rhs;
    default:
      return false;
  }
}

// Split only outside quoted text and groups. Mixed logic without parentheses
// or arbitrary nesting stays in the expression editor.
function split(s) {
  let depth = 0,
    quoted = false,
    join = null,
    start = 0;
  const parts = [];
  for (const m of s.matchAll(/'|\(|\)|&&|\|\||\band\b|\bor\b/g)) {
    const t = m[0];
    if (t === "'") quoted = !quoted;
    else if (!quoted) {
      if (t === '(') depth++;
      else if (t === ')') {
        if (--depth < 0) return null;
      } else if (depth === 0) {
        const next = t === '&&' || t === 'and' ? 'and' : 'or';
        if (join && next !== join) return null;
        join = next;
        parts.push(s.slice(start, m.index).trim());
        start = m.index + t.length;
      }
    }
  }
  if (depth || quoted) return null;
  parts.push(s.slice(start).trim());
  return parts.some((p) => !p) ? null : { parts, join };
}

function atom(s) {
  const m = /^([a-z_]+)\s*(==|!=|>=|<=|>|<)\s*(.+)$/.exec(s);
  if (!m) return null;
  const [, field, op, raw] = m;
  const ops = operators.get(field);
  const row = { field, op, value: raw, unit: '' };
  if (field === 'file_size') {
    const size = /^(\d+)(KB|MB|GB)$/.exec(raw);
    if (!size) return null;
    row.value = size[1];
    row.unit = size[2];
  } else if (field === 'message_date') {
    row.value = raw.replace(/ 00:00:00$/, '');
  } else if (ops === lists || ops === texts) {
    const quoted = /^'([^']*)'$/.exec(raw);
    if (quoted) row.value = ops === lists ? [quoted[1]] : quoted[1];
    else if (ops === texts && lists.includes(op) && /^r'[^']*'$/.test(raw)) {
      let body = raw.slice(2, -1);
      if (body.startsWith('(?s).*') && body.endsWith('.*')) {
        row.op = op === '==' ? 'contains' : 'excludes';
        body = body.slice(6, -2);
      }
      row.value = body.replace(/\\(x27|.)/g, (_, c) => (c === 'x27' ? "'" : c));
      if (encode(row) !== field + ' ' + op + ' ' + raw) return null;
    } else return null;
  }
  return error(row) ? null : row;
}

function group(s) {
  if (!s.startsWith('(') || !s.endsWith(')')) return atom(s);
  const inner = split(s.slice(1, -1));
  if (!inner) return null;
  const items = inner.parts.map(atom);
  const first = items[0];
  if (!first || items.length === 1) return first;
  if (
    (!Array.isArray(first.value) && !(first.field === 'topic_id' && lists.includes(first.op))) ||
    inner.join !== (first.op === '==' ? 'or' : 'and') ||
    items.some((r) => !r || r.field !== first.field || r.op !== first.op)
  )
    return null;
  const row = { ...first, value: items.flatMap((r) => r.value) };
  return error(row) ? null : row;
}

export function parse(expr) {
  if (typeof expr !== 'string' || filterLength(expr) > maxFilterLength || /[\x00-\x1f]/.test(expr)) return null;
  let s = expr.trim();
  if (!s) return { rows: [], join: 'and' };
  let tree = split(s);
  if (!tree) return null;
  if (!tree.join && s.startsWith('(') && s.endsWith(')')) {
    const single = group(s);
    if (single) return { rows: [single], join: 'and' };
    tree = split(s.slice(1, -1));
    if (!tree) return null;
  }
  const rows = tree.parts.map(group);
  return rows.every(Boolean) ? { rows, join: tree.join || 'and' } : null;
}
