export const kindName = { all: '全部任务', download: '下载', forward: '转发', listen: '监听转发' };
export const stateName = {
  all: '全部',
  active: '进行中',
  waiting: '排队中',
  paused: '已暂停',
  failure: '失败',
  done: '已完成',
  stopped: '已停止',
};
export const sourceName = { all: '全部来源', bot: 'Bot', config: '配置文件', web: 'Web' };
export const names = { download: '下载中', forward: '转发中', listen: '监听中' };
export const statusText = (j) => (j.state === 'active' ? names[j.kind] : stateName[j.state]);
export const pc = (j) =>
  j.total ? Math.min(j.state === 'done' ? 100 : 99.9, (j.done / j.total) * 100) : 0;
export const size = (n) =>
  n > 0 && n < 0.1 ? '<0.1 MiB' : n >= 1024 ? (n / 1024).toFixed(2) + ' GiB' : n.toFixed(1) + ' MiB';
export function duration(seconds) {
  const n = Math.ceil(seconds);
  return !Number.isFinite(n)
    ? '等待中'
    : n >= 3600
      ? Math.floor(n / 3600) + ' 小时 ' + Math.floor((n % 3600) / 60) + ' 分钟'
      : n >= 60
        ? Math.floor(n / 60) + ' 分 ' + (n % 60) + ' 秒'
        : Math.max(1, n) + ' 秒';
}
// A paused request has no trustworthy byte counts until the worker resumes.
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
export function sizePair(j) {
  if (pendingVerification(j)) return '继续后核验';
  if (!j.total) return j.files ? j.completed + ' / ' + j.files + ' 个文件' : '等待文件信息';
  const g = j.total >= 2048;
  const fmt = (n) => (n > 0 && n < 0.1 && !g ? '<0.1' : g ? (n / 1024).toFixed(2) : n.toFixed(1));
  return fmt(j.done) + ' / ' + fmt(j.total) + (g ? ' GiB' : ' MiB');
}
export const when = (s) =>
  s < 5
    ? '刚刚'
    : s < 60
      ? Math.floor(s) + ' 秒前'
      : s < 3600
        ? Math.floor(s / 60) + ' 分钟前'
        : Math.floor(s / 3600) + ' 小时前';
export const elapsed = (j) =>
  j.rate > 0 && j.total > j.done ? duration((j.total - j.done) / j.rate) : '—';
export const titleOf = (j) => j.name || (j.msg ? '消息 #' + j.msg : '频道任务');

export {
  kindName as kindLabels,
  sourceName as sourceLabels,
  stateName as stateLabels,
  statusText as status,
  sizePair as pair,
  elapsed as remaining,
  size as bytes,
};
export const actions = { pause: '暂停', resume: '继续', retry: '重试', stop: '停止', remove: '移除' };
export const actionFor = (j) => ['retry', 'resume', 'pause'].find((action) => j.actions.includes(action));
export const deliveryLabel = (j) =>
  j.mode === 'forward'
    ? '原样转发'
    : j.mode === 'copy'
      ? '复制消息'
      : j.mode === 'upload' || j.from === 'config'
        ? '重新上传'
        : '按配置转发';
export const title = (j) =>
  j.kind === 'download' ? titleOf(j) : (j.channel || j.peer) + ' → ' + (j.dest || '待确认');
export const percent = (j) => (j.total > 0 ? pc(j).toFixed(1).replace(/\.0$/, '') + '%' : '—');
export const speed = (n) => (n > 0 && n < 0.1 ? '<0.1' : n.toFixed(1)) + ' MiB/s';
