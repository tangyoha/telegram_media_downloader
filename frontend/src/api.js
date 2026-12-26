let csrf = '';

// LAN HTTP lacks randomUUID(). The server accepts an opaque idempotency key.
export const requestKey = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) => n.toString(16).padStart(2, '0')).join('');

export async function api(path, body, signal) {
  const requested = performance.now() / 1000;
  let res;
  try {
    res = await fetch('/api/' + path, {
      method: body === undefined ? 'GET' : 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: body === undefined ? {} : { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(25000)]) : AbortSignal.timeout(25000),
    });
  } catch {
    throw new Error('connection_lost');
  }
  let result;
  try {
    result = await res.json();
  } catch {
    throw new Error('request_failed');
  }
  if (!result || typeof result !== 'object' || Array.isArray(result)) throw new Error('request_failed');
  if (!res.ok) {
    throw Object.assign(new Error(result.error || 'operation_failed'), { retry: result.retryAfter });
  }
  const record = (value) => value && typeof value === 'object' && !Array.isArray(value);
  const prefs = result.settings;
  if (
    (['session', 'unlock', 'logout', 'setup'].includes(path) &&
      (typeof result.authenticated !== 'boolean' || typeof result.csrf !== 'string' || !result.csrf)) ||
    (path === 'setup' && (!result.authenticated && result.setup !== true)) ||
    (path === 'tasks' &&
      body === undefined &&
      (!Array.isArray(result.jobs) ||
        !Array.isArray(result.samples) ||
        typeof result.paused !== 'boolean' ||
        !result.jobs.every(
          (j) =>
            record(j) &&
            typeof j.id === 'string' &&
            !!j.id &&
            Number.isInteger(j.version) &&
            Array.isArray(j.actions) &&
            ['download', 'forward', 'listen'].includes(j.kind) &&
            ['active', 'paused', 'failure', 'waiting', 'stopped', 'done'].includes(j.state) &&
            ['channel', 'name', 'dest', 'peer'].every((k) => typeof j[k] === 'string') &&
            ['total', 'done', 'rate', 'verified'].every((k) => Number.isFinite(j[k]) && j[k] >= 0),
        ))) ||
    (((path === 'tasks' && body !== undefined) || (path === 'tasks/control' && body?.action === 'retry')) &&
      (typeof result.id !== 'string' || !result.id)) ||
    (path === 'tasks/control' && body?.action !== 'retry' && result.ok !== true) ||
    (path === 'settings' &&
      (!record(prefs) ||
        typeof result.revision !== 'string' ||
        !result.revision ||
        !record(prefs.proxy) ||
        typeof prefs.proxy.scheme !== 'string' ||
        !record(prefs.formats) ||
        !['types', 'dir', 'name', 'chats'].every((key) => Array.isArray(prefs[key])))) ||
    (['state', 'login'].includes(path) && (typeof result.phase !== 'string' || !result.phase))
  )
    throw new Error('request_failed');
  if (result.csrf) csrf = result.csrf;
  if (result.phase) {
    result.requested = requested;
    result.received = performance.now() / 1000;
  }
  return result;
}
