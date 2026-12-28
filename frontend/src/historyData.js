import { useEffect, useEffectEvent, useState } from 'react';
import { api } from './api.js';

const palette = ['#3177cd', '#27a17c', '#d59737', '#9765cb', '#d86f79', '#368da6', '#72849b'];

// Allocate once per topic, independent of message totals and rank. Keep the
// short palette distinct, then space additional hues around the color wheel.
export function topicColors(groups, previous = new Map()) {
  let colors = previous;
  for (const { id } of groups) {
    if (colors.has(id)) continue;
    if (colors === previous) colors = new Map(previous);
    const i = colors.size;
    colors.set(id, palette[i] || 'hsl(' + ((i * 137.508) % 360).toFixed(3) + ' 56% ' + (41 + (i % 5) * 4) + '%)');
  }
  return colors;
}

// Keep recently viewed jobs consistent across detail panels and remounts.
export function createTopicColorCache(limit = 32) {
  const recent = new Map();
  return (history, groups) => {
    const colors = topicColors(groups, recent.get(history));
    recent.delete(history);
    recent.set(history, colors);
    if (recent.size > limit) recent.delete(recent.keys().next().value);
    return colors;
  };
}

export const statuses = ['saved', 'filtered', 'existing', 'failed'];
export const resultCount = (results, status = 'all') =>
  status === 'all' ? statuses.reduce((sum, k) => sum + (results?.[k] || 0), 0) : results?.[status] || 0;
export const archived = (row) => row.status === 'saved' || row.status === 'existing';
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
    if (!action) return;
    const abort = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const result = await request(action, JSON.parse(key), abort.signal);
        if (action === 'topics' && !Array.isArray(result.topics)) throw new Error('request_failed');
        const data = action === 'message' || action === 'topics' ? result : checkPage(result);
        if (!abort.signal.aborted) setResponse({ key, version, data });
      } catch (e) {
        // A failed refresh keeps what the same query showed before, next to the reason.
        if (!abort.signal.aborted)
          setResponse((last) => ({
            key,
            version,
            error: e.message,
            data: last?.key === key ? last.data : undefined,
          }));
      }
    }, delay);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [action, key, version, delay]);
  const current = response?.key === key && response.version === version ? response : null;
  // Refreshing or paging through the same history keeps the rows already on screen.
  const kept =
    (action === 'topics' && response?.key === key) ||
    (['page', 'list'].includes(action) &&
      !current &&
      response?.data &&
      JSON.parse(response.key).history === args.history &&
      JSON.parse(response.key).status === args.status);
  return {
    data: kept ? response.data : current?.data,
    error: current?.error,
    loading: !!action && !current,
    reload: () => bump((n) => n + 1),
  };
}

export function useHistoryPage(action, params, limit) {
  const [offset, setOffset] = useState(0);
  const page = useHistory(action, { ...params, offset, limit }, params.query ? 240 : 0);
  const total = page.data?.total;
  useEffect(() => {
    // Rows may disappear on refresh. Wait for a response before correcting the offset.
    if (total != null && offset && offset >= total) setOffset(Math.max(0, Math.ceil(total / limit) - 1) * limit);
  }, [total, limit, offset]);
  return { ...page, rows: page.data?.items || [], total: total ?? 0, offset, setOffset };
}

// Coalesce live progress updates, leaving the displayed table and selected rows undisturbed.
export function useTopicBreakdown(job) {
  const history = job.forum && job.history;
  const topics = useHistory(history ? 'topics' : null, { history });
  const counts = statuses.map((s) => job.results?.[s] || 0).join(',');
  const [last, setLast] = useState(counts);
  const dirty = !!history && counts !== last && !topics.loading;
  const refresh = useEffectEvent(() => {
    setLast(counts);
    topics.reload();
  });
  useEffect(() => {
    if (!dirty) return;
    const timer = setTimeout(() => refresh(), 2000);
    return () => clearTimeout(timer);
  }, [dirty, history]);
  return topics;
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

export async function historyCsv({
  params,
  selected,
  total,
  channel,
  forum,
  hideFileName,
  t,
  locale,
  signal,
}) {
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
        ...(forum ? ['topicDetails.topicId', 'topicDetails.topic', 'topicDetails.status'] : []),
        ...(forum && !hideFileName ? ['topicDetails.actual', 'topicDetails.expected'] : []),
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
          hideFileName ? '' : r.name,
          r.bytes,
          formatTime(r.date, locale),
          reasonLabel(r.reason, t),
          r.detail,
          ...(forum ? [r.topicId, r.topicName, t('records.' + r.status)] : []),
          ...(forum && !hideFileName ? [archived(r) ? r.path : '', archived(r) ? '' : r.path] : []),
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
      if (page.total !== total || !page.items.length || offset + page.items.length > total)
        throw new Error('history_changed');
      collect(page.items);
      offset += page.items.length;
    }
  }
  if (signal.aborted) return;
  return new Blob(parts, { type: 'text/csv;charset=utf-8' });
}

export async function exportHistory(options) {
  const blob = await historyCsv(options);
  if (!blob || options.signal.aborted) return;
  const link = document.createElement('a');
  const url = URL.createObjectURL(blob);
  link.href = url;
  link.download = 'TMD-' + options.params.status + '-' + (options.selected.length || options.total) + '.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
