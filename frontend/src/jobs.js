export const taskKinds = ['all', 'download', 'forward', 'listen'];
export const pc = (j) =>
  j.total ? Math.min(j.state === 'done' ? 100 : 99.9, (j.done / j.total) * 100) : 0;
export const actionFor = (j) => ['retry', 'resume', 'pause', 'check'].find((action) => j.actions.includes(action));

export function onlySkipped(j) {
  return (
    j.kind === 'download' &&
    j.state === 'done' &&
    !j.history &&
    !j.pendingRetry &&
    j.completed === 0 &&
    j.skipped > 0
  );
}

// Channel and range downloads find their files as they go. The total keeps growing until the task
// ends, so a share of it, or a time left, would be wrong all the way through.
export const isScan = (j) =>
  j.kind === 'download' &&
  (j.range === 'channel' || j.from === 'config' || (j.from === 'bot' && j.end > 0 && j.end !== j.msg));
// Everything is read. The task stays in the queue and looks for new messages at an interval.
export const watching = (j) => !!j.follow && j.state === 'waiting' && j.actions.includes('check');
export const openTotal = (j) => isScan(j) && j.state !== 'done';
// The records also count what a task saved before a restart.
export const savedFiles = (j) => j.results?.saved ?? j.completed;
// Nothing has arrived yet: say so instead of showing a speed of zero.
// A paused queue is not waiting for data.
export const idle = (j, held) => !!held && !(j.rate > 0);
export const noData = (j) => j.state === 'active' && !j.done && !(j.rate > 0);

// Older saved requests have no progress snapshot.
export function pendingVerification(j) {
  return (
    j.kind === 'download' &&
    j.from === 'web' &&
    j.range !== 'channel' &&
    j.state === 'paused' &&
    j.msg > 0 &&
    (!j.end || j.end === j.msg) &&
    !j.total &&
    !j.done &&
    !j.verified &&
    !j.completed
  );
}

// Construct labels and formatters once per locale, outside the queue's render loop.
export function jobText(t, locale) {
  const labels = (prefix, keys) => Object.fromEntries(keys.map((k) => [k, t(prefix + '.' + k)]));
  const kindLabels = labels('kind', taskKinds);
  const stateLabels = labels('state', ['all', 'active', 'waiting', 'paused', 'failure', 'done', 'stopped']);
  const sourceLabels = { all: t('source.all'), bot: 'Bot', config: t('source.config'), web: 'Web' };
  const actions = labels('common', ['pause', 'resume', 'retry', 'stop', 'remove', 'check']);
  function status(j) {
    if (j.state === 'done' && j.pendingRetry > 0) return t('records.pendingRetry', { n: j.pendingRetry });
    if (watching(j)) return t('listener.ready');
    return j.state === 'active' ? t('state.' + j.kind) : stateLabels[j.state];
  }
  const decimal = (digits) =>
    new Intl.NumberFormat(locale, {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
      useGrouping: false,
    }).format;
  const one = decimal(1),
    two = decimal(2);
  const progress = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format;
  const rate = (n) => (n > 0 && n < 0.1 ? '<' + one(0.1) : one(n));
  const speed = (n) => rate(n) + ' MiB/s';
  const pace = (j, held) => (noData(j) && !idle(j, held) ? t('tasks.noData') : speed(j.rate));
  // Files that were already on disk count towards the bytes, so the size would not match the count.
  const extra = (j) => {
    if (j.skipped > 0 && (!j.results || j.results.existing > 0)) return t('tasks.skipped', { n: j.skipped });
    return j.done > 0 ? bytes(j.done) : '';
  };
  const percent = (j) => (j.total > 0 ? progress(pc(j)) + '%' : '—');
  const bytes = (n) => (n >= 1024 ? two(n / 1024) + ' GiB' : rate(n) + ' MiB');
  function duration(seconds) {
    const n = Math.ceil(seconds);
    if (!Number.isFinite(n)) return t('eta.wait');
    if (n >= 3600) return t('eta.hours', { h: Math.floor(n / 3600), m: Math.floor((n % 3600) / 60) });
    if (n >= 60) return t('eta.minutes', { m: Math.floor(n / 60), s: n % 60 });
    return t('eta.seconds', { s: Math.max(1, n) });
  }
  // The smoothed rate and coarser steps keep a long estimate from flickering every second.
  function remaining(j) {
    if (!(j.rate > 0 && j.total > j.done)) return '—';
    const left = (j.total - j.done) / (j.steady || j.rate);
    return duration(left > 90 ? Math.round(left / 5) * 5 : left);
  }
  function progressNote(j) {
    // Resuming a saved request can precede the first live progress event.
    if (j.restoredProgress !== true || j.kind !== 'download' || !j.total) return null;
    if (j.state === 'paused') return t('tasks.restoredProgress');
    if (j.state === 'waiting' || j.state === 'active') return t('tasks.awaitingVerification');
    return null;
  }
  function pair(j, brief) {
    if (pendingVerification(j)) return t('tasks.verify');
    if (onlySkipped(j)) return t('tasks.skipped', { n: j.skipped });
    if (openTotal(j))
      return j.state === 'waiting' && !watching(j) && !savedFiles(j) && !j.done
        ? t('tasks.waitInfo')
        : [t('tasks.got', { n: savedFiles(j) }), !brief && extra(j)].filter(Boolean).join(' · ');
    if (!j.total)
      return j.files ? t('tasks.files', { done: j.completed, total: j.files }) : t('tasks.waitInfo');
    const gib = j.total >= 2048;
    const fmt = (n) => (gib ? two(n / 1024) : rate(n));
    return fmt(j.done) + ' / ' + fmt(j.total) + (gib ? ' GiB' : ' MiB');
  }
  function when(s) {
    if (s < 5) return t('time.just');
    if (s < 60) return t('time.seconds', { n: Math.floor(s) });
    if (s < 3600) return t('time.minutes', { n: Math.floor(s / 60) });
    return t('time.hours', { n: Math.floor(s / 3600) });
  }
  function title(j) {
    if (isScan(j)) return j.channel || j.peer || t('tasks.channel');
    if (j.kind === 'download')
      return j.name || (j.msg ? t('tasks.message', { id: j.msg }) : t('tasks.channel'));
    return (j.channel || j.peer) + ' → ' + (j.dest || t('tasks.pending'));
  }
  function deliveryLabel(j) {
    if (j.mode === 'forward' || j.mode === 'copy') return t('mode.' + j.mode);
    return t(j.mode === 'upload' || j.from === 'config' ? 'mode.upload' : 'mode.config');
  }
  return {
    actions,
    kindLabels,
    stateLabels,
    sourceLabels,
    status,
    bytes,
    pair,
    duration,
    progressNote,
    rate,
    speed,
    pace,
    extra,
    percent,
    remaining,
    when,
    title,
    deliveryLabel,
  };
}
