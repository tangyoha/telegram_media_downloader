export const taskKinds = ['all', 'download', 'forward', 'listen'];
export const pc = (j) =>
  j.total ? Math.min(j.state === 'done' ? 100 : 99.9, (j.done / j.total) * 100) : 0;
export const actionFor = (j) => ['retry', 'resume', 'pause'].find((action) => j.actions.includes(action));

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

// Older saved requests have no progress snapshot.
export function pendingVerification(j) {
  return (
    j.kind === 'download' &&
    j.from === 'web' &&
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
  const actions = labels('common', ['pause', 'resume', 'retry', 'stop', 'remove']);
  function status(j) {
    if (j.lookingUp) return t('tasks.lookingUp');
    if (j.state === 'done' && j.pendingRetry > 0) return t('records.pendingRetry', { n: j.pendingRetry });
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
  const percent = (j) => (j.total > 0 ? progress(pc(j)) + '%' : '—');
  const bytes = (n) => (n >= 1024 ? two(n / 1024) + ' GiB' : rate(n) + ' MiB');
  function duration(seconds) {
    const n = Math.ceil(seconds);
    if (!Number.isFinite(n)) return t('eta.wait');
    if (n >= 3600) return t('eta.hours', { h: Math.floor(n / 3600), m: Math.floor((n % 3600) / 60) });
    if (n >= 60) return t('eta.minutes', { m: Math.floor(n / 60), s: n % 60 });
    return t('eta.seconds', { s: Math.max(1, n) });
  }
  const remaining = (j) => (j.rate > 0 && j.total > j.done ? duration((j.total - j.done) / j.rate) : '—');
  function progressNote(j) {
    // Resuming a saved request can precede the first live progress event.
    if (j.restoredProgress !== true || j.kind !== 'download' || !j.total) return null;
    if (j.state === 'paused') return t('tasks.restoredProgress');
    if (j.state === 'waiting' || j.state === 'active') return t('tasks.awaitingVerification');
    return null;
  }
  function pair(j) {
    if (pendingVerification(j)) return t('tasks.verify');
    if (onlySkipped(j)) return t('tasks.skipped', { n: j.skipped });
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
    progressNote,
    rate,
    speed,
    percent,
    remaining,
    when,
    title,
    deliveryLabel,
  };
}
