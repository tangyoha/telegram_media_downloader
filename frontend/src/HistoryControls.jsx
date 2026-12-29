import React, { useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Search, SearchX, X } from 'lucide-react';
import { ErrorLine, IconButton } from './Controls';
import { useI18n } from './I18n';

export function Pages({ offset, limit, total, jump, disabled }) {
  const { t, locale } = useI18n();
  const n = Math.floor(offset / limit) + 1;
  const pages = Math.max(1, Math.ceil(total / limit));
  const [input, write] = useState(null);
  function submit(e) {
    e.preventDefault();
    if (input !== null && /^[1-9]\d*$/.test(input) && +input <= pages) jump((+input - 1) * limit);
    write(null);
  }
  return (
    <form className="rec-pages" onSubmit={submit}>
      <span className="rec-range">
        {total ? offset + 1 : 0}–{Math.min(offset + limit, total)} / {total.toLocaleString(locale)}
      </span>
      <IconButton
        icon={ChevronLeft}
        label={t('records.prev')}
        disabled={disabled || !offset}
        onClick={() => jump(Math.max(0, offset - limit))}
      />
      <label>
        <input
          aria-label={t('records.page')}
          value={input ?? n}
          inputMode="numeric"
          onChange={(e) => write(e.target.value)}
          onBlur={() => write(null)}
          onFocus={(e) => e.target.select()}
          disabled={disabled || pages <= 1}
        />
        / {pages}
      </label>
      <IconButton
        icon={ChevronRight}
        label={t('records.next')}
        disabled={disabled || n >= pages}
        onClick={() => jump(offset + limit)}
      />
    </form>
  );
}

export function Unavailable({ error, retry, empty, children }) {
  const { t, describe } = useI18n();
  return (
    <div role="status" className="rec-empty">
      {error ? (
        <>
          <ErrorLine>{describe(error)}</ErrorLine>
          <button className="btn plain" onClick={retry}>
            {t('common.retry')}
          </button>
        </>
      ) : empty ? (
        <>
          <SearchX size={24} />
          {empty}
          {children}
        </>
      ) : (
        t('records.loading')
      )}
    </div>
  );
}

export function HistorySearch({ label, query, change }) {
  const input = useRef(null);
  const { t } = useI18n();
  return (
    <div className="rec-search">
      <Search size={16} />
      <input
        ref={input}
        placeholder={label}
        aria-label={label}
        value={query}
        maxLength={100}
        onChange={(e) => change(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && query) {
            e.preventDefault();
            e.stopPropagation();
            change('');
          }
        }}
      />
      {query && (
        <IconButton
          label={t('tasks.clearSearch')}
          icon={X}
          size={15}
          onClick={() => {
            change('');
            input.current.focus();
          }}
        />
      )}
    </div>
  );
}
