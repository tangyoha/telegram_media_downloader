import { useEffect, useState } from 'react';
import { api } from './api';

export const statuses = ['saved', 'filtered', 'existing', 'failed'];
export const processed = (job) => statuses.reduce((sum, k) => sum + (job.results?.[k] || 0), 0);
export const request = (action, body, signal) => api('tasks/history', { action, ...body }, signal);

function checkPage(result) {
  if (!Array.isArray(result.items) || !Number.isSafeInteger(result.total) || result.total < 0)
    throw new Error('request_failed');
  return result;
}

// Display one consistent page until the operator changes the query or asks to refresh.
// Queue updates must never move a row under a pending click.
export function useHistory(action, args, delay = 0) {
  const [version, bump] = useState(0);
  const [response, setResponse] = useState(null);
  const key = JSON.stringify(args);
  useEffect(() => {
    const abort = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const result = await request(action, JSON.parse(key), abort.signal);
        const data = action === 'message' ? result : checkPage(result);
        if (!abort.signal.aborted) setResponse({ key, version, data });
      } catch (e) {
        if (!abort.signal.aborted) setResponse({ key, version, error: e.message });
      }
    }, delay);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [action, key, version, delay]);
  const current = response?.key === key && response.version === version ? response : null;
  return {
    data: current?.data,
    error: current?.error,
    loading: !current,
    reload: () => bump((n) => n + 1),
  };
}

export function formatSize(bytes, locale) {
  if (bytes == null || !Number.isFinite(bytes) || bytes < 0) return '—';
  const unit = bytes < 1024 ? 0 : Math.min(4, Math.floor(Math.log2(bytes) / 10));
  return (
    (bytes / 1024 ** unit).toLocaleString(locale, { maximumFractionDigits: 2 }) +
    ' ' +
    ['B', 'KiB', 'MiB', 'GiB', 'TiB'][unit]
  );
}

export function formatTime(timestamp, locale) {
  if (!timestamp) return '—';
  return new Date(timestamp * 1000).toLocaleString(locale, {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function reasonLabel(reason, t) {
  return [
    'filter',
    'type',
    'format',
    'scope',
    'unsupported',
    'exists',
    'saved',
    'failed',
    'size',
    'keyword',
    'name',
    'date',
    'duration',
    'topic',
    'id',
  ].includes(reason)
    ? t('records.reason.' + reason)
    : reason || '—';
}

export function csvLine(values) {
  return (
    values
      .map((value) => {
        const s = String(value ?? '').replaceAll('"', '""');
        // Spreadsheet programs can evaluate even a quoted cell as a formula.
        const unsafe = /^[\s\u0000-\u001f]*[=+\-@＝＋－＠]/u.test(s) || /^[\t\r\n]/.test(s);
        return '"' + (unsafe ? "'" : '') + s + '"';
      })
      .join(',') + '\r\n'
  );
}

export async function exportHistory({ params, selected, total, channel, t, locale, signal }) {
  const parts = [
    '\ufeff',
    csvLine(
      [
        'details.source',
        'details.message',
        'records.file',
        'records.bytes',
        'records.time',
        'records.reason',
        'records.rule',
      ].map((key) => t(key)),
    ),
  ];
  const seen = new Set();
  function collect(rows) {
    const page = [];
    for (const r of rows) {
      if (seen.has(r.id)) throw new Error('history_changed');
      seen.add(r.id);
      page.push(
        csvLine([
          channel,
          r.id,
          r.name,
          r.bytes,
          formatTime(r.date, locale),
          reasonLabel(r.reason, t),
          r.detail,
        ]),
      );
    }
    parts.push(page.join(''));
  }
  if (selected.length) collect(selected);
  else {
    for (let offset = 0; offset < total; ) {
      const page = checkPage(await request('page', { ...params, offset, limit: 100 }, signal));
      if (signal.aborted) return;
      if (page.total !== total || !page.items.length) throw new Error('history_changed');
      collect(page.items);
      offset += page.items.length;
    }
  }
  if (signal.aborted) return;
  const link = document.createElement('a');
  const url = URL.createObjectURL(new Blob(parts, { type: 'text/csv;charset=utf-8' }));
  link.href = url;
  link.download = 'TMD-' + params.status + '-' + seen.size + '.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
