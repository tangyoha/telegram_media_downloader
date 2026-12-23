export const addressSchemes = [
  { value: 'direct', label: '直接连接' },
  { value: 'socks5', label: 'SOCKS5' },
  { value: 'socks4', label: 'SOCKS4' },
  { value: 'http', label: 'HTTP' },
];
export const labelProxy = (p) => (p.scheme === 'direct' ? '直接连接' : p.scheme.toUpperCase());
export const mediaNames = {
  photo: '照片',
  video: '视频',
  document: '文件',
  audio: '音频',
  voice: '语音',
  video_note: '视频消息',
};
export const prefixNames = {
  chat_title: '频道名',
  media_datetime: '日期',
  media_type: '媒体类型',
  message_id: '消息 ID',
  file_name: '原文件名',
  caption: '说明文字',
};
export function hasDiff(a, b) {
  return JSON.stringify(a) !== JSON.stringify(b);
}
export function isPort(p) {
  return /^\d{1,5}$/.test(p) && +p > 0 && +p <= 65535;
}
export function goodHost(s) {
  const v = s.trim();
  if (!v || v.length > 253 || /[\s\/@?#\\]/.test(v)) return false;
  if (v.includes(':')) {
    if (!/^[\da-fA-F:\[\].]+$/.test(v)) return false;
    try {
      const u = new URL('http://' + (v.startsWith('[') ? v : '[' + v + ']'));
      return !u.port && u.hostname.endsWith(']');
    } catch {
      return false;
    }
  }
  if (/^[0-9.]+$/.test(v))
    return v.split('.').length === 4 && v.split('.').every((s) => /^\d{1,3}$/.test(s) && +s < 256);
  return v.split('.').every((s) => /^[A-Za-z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$/.test(s));
}
export function proxyIssue(p) {
  if (p.scheme === 'direct') return '';
  if (!goodHost(p.hostname)) return '请填写 IP 地址或主机名，端口单独填写。';
  if (!isPort(p.port)) return '端口应为 1 至 65535 之间的整数。';
  return '';
}
export const parts = (s) =>
  s
    .split(/[,，\s]+/g)
    .map((t) => t.trim())
    .filter(Boolean);
export const normFormats = (s) => [...new Set(parts(s).map((x) => x.replace(/^\./, '').toLowerCase()))];
export const peerOK = (s) =>
  /^(me|self)$/i.test(s.trim()) ||
  (/^(@?[a-zA-Z][a-zA-Z_\d]{3,31}|-?[1-9]\d{0,15})$/.test(s.trim()) &&
    (isNaN(Number(s)) || Number.isSafeInteger(Number(s))));
export function channelError(row, others, original) {
  if (!peerOK(row.id)) return '请填写频道用户名或数字 ID。';
  if (
    others.some(
      (r) => r.id.trim().replace(/^@/, '').toLowerCase() === row.id.trim().replace(/^@/, '').toLowerCase(),
    )
  )
    return '这个频道已添加。';
  if (![row.from, row.to, row.limit].every((x) => /^\d{0,10}$/.test(x) && +x < 2147483648))
    return '消息 ID 和条数需填写非负整数。';
  if (
    +row.to > 0 &&
    +row.from > +row.to &&
    !(original?.id === row.id && original?.from === row.from && original?.to === row.to)
  )
    return '结束消息 ID 不能小于起始 ID。';
  if (row.dest && !peerOK(row.dest)) return '投递目标需填写频道用户名或数字 ID。';
  return '';
}
export const newChannel = { id: '', from: '', to: '', limit: '', filter: '', dest: '' };
export function validate(s, original = {}) {
  const changed = (key) => JSON.stringify(s[key]) !== JSON.stringify(original[key]);
  if (changed('proxy') && proxyIssue(s.proxy)) return ['proxy', proxyIssue(s.proxy)];
  if (changed('save') && !s.save.trim()) return ['download', '请填写下载保存目录。'];
  if (changed('types') && !s.types.length) return ['download', '至少选择一种媒体类型。'];
  for (const key of Object.keys(s.formats)) {
    if (
      !s.types.includes(key) ||
      (original.types?.includes(key) && original.formats?.[key] === s.formats[key])
    )
      continue;
    const f = normFormats(s.formats[key]);
    if (
      !f.length ||
      f.some((x) => !/^([a-z0-9][a-z0-9_.+-]{0,19})$/.test(x)) ||
      (f.includes('all') && f.length > 1)
    )
      return ['download', mediaNames[key] + '格式请填 all，或用逗号分隔扩展名。'];
  }
  if (changed('name') && !s.name.length) return ['naming', '至少选择一个文件名字段。'];
  if (changed('sep') && /[\\/:*?"<>|]/.test(s.sep)) return ['naming', '分隔符不能包含文件路径保留字符。'];
  if (changed('appId') && s.appId && (!/^[1-9]\d{0,9}$/.test(s.appId) || +s.appId >= 2147483648))
    return ['account', 'API ID 需为有效的正整数。'];
  if (changed('bind') && s.bind && !/^[1-9]\d{0,14}$/.test(s.bind))
    return ['account', '请填写正整数用户 ID，或留空。'];
  if (
    s.bot &&
    (changed('bot') || changed('allow')) &&
    parts(s.allow).some((x) => !/^([1-9]\d{0,14})$/.test(x))
  )
    return ['bot', '用户 ID 需为正整数，可用逗号分隔。'];
  if (s.drive && (changed('drive') || changed('remote') || changed('adapter')) && !s.remote.trim())
    return ['cloud', '请填写网盘目标目录。'];
  if (s.web && (changed('web') || changed('host')) && !goodHost(s.host))
    return ['web', '监听地址应为 IP 地址或主机名。'];
  if (s.web && (changed('web') || changed('webPort')) && !isPort(s.webPort))
    return ['web', 'Web 端口应为 1 至 65535 之间的整数。'];
  if (s.apiHash && !/^[0-9a-f]{32}$/i.test(s.apiHash))
    return ['account', 'API Hash 应为 32 位十六进制字符。'];
  if (s.bot && !s.hasBotToken && !s.botToken) return ['bot', '请填写 Bot Token。'];
  if (s.webSecret && s.webSecret.length < 12) return ['web', '新管理密码至少 12 个字符。'];
  return null;
}
export function sampleName(s, job) {
  const split = job?.name?.lastIndexOf('.') ?? -1;
  const ext = split > 0 ? job.name.slice(split) : '.iso';
  const today = new Date();
  const values = {
    chat_title: 'MiniOS News',
    media_datetime: s.date
      .replaceAll('%Y', String(today.getFullYear()))
      .replaceAll('%m', String(today.getMonth() + 1).padStart(2, '0'))
      .replaceAll('%d', String(today.getDate()).padStart(2, '0')),
    media_type: 'document',
    message_id: '354',
    file_name: 'minios-noble-xfce',
    caption: 'MiniOS 5.0',
  };
  if (job)
    Object.assign(values, {
      chat_title: job.channel,
      media_type: job.icon === 'video' ? 'video' : job.icon === 'music' ? 'audio' : 'document',
      message_id: String(job.msg),
      file_name: split > 0 ? job.name.slice(0, split) : job.name,
      caption: job.channel,
    });
  const basePath = s.save.trim().replace(/[\\/]+$/, '');
  const d = basePath.includes('\\') ? '\\' : '/';
  return [basePath, ...s.dir.map((k) => values[k]), s.name.map((k) => values[k]).join(s.sep) + ext].join(d);
}
