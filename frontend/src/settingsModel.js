import { isMessageId, media, mediaLabel } from './filterRules.js';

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
export const newChannel = { id: '', from: '', to: '', limit: '', filter: '', dest: '' };

// Keep the task preview aligned with TaskRegistry._spec and utils.format.extract_info_from_link.
export function parseMessageLink(link) {
  const match =
    /^https:\/\/(?:www\.)?(?:t\.me|telegram\.me)\/(?:c\/([1-9]\d{0,12})|([A-Za-z0-9_]{1,32}))(?:\/(\d+))?\/(\d+)(?:\?(?:single(?:=1)?|thread=(\d+))(?:&single)?)?$/.exec(link);
  if (!match) return null;
  const [, internal, username, path, msg, thread] = match;
  const topic = path || thread;
  if (path && thread && path !== thread) return null;
  if (!isMessageId(msg) || (topic && !isMessageId(topic))) return null;
  let peer = username;
  if (internal) {
    const id = Number(internal);
    if (id > 3_000_000_000_000 || (id > 997_852_516_352 && id < 1_002_147_483_649)) return null;
    peer = String(-1_000_000_000_000 - id);
  } else if (!peerOK(peer)) return null;
  return { peer, msg: Number(msg), topic: topic ? Number(topic) : null };
}

export function cleanTitle(text) {
  const title = (text || '').normalize('NFC').replace(/[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/g, '').trim();
  const safe = title.replace(/[<>:"/\\|?*]/g, '_');
  const bytes = new TextEncoder().encode(safe).subarray(0, 160);
  const base = new TextDecoder().decode(bytes, { stream: true }).replace(/[. ]+$/, '');
  return /^(CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³])$/i.test(base.split('.')[0].trimEnd()) ? '_' + base : base;
}

// Compare like Python casefold(): expand sharp s, unify sigma forms and preserve dotless i.
const folderKey = (name) => name.toLowerCase().replace(/[^\u0131]/gu, (c) => c.toUpperCase());

// Simulate assignments in example order. Only the server knows previous folder reservations.
export function topicFolders(items, mode) {
  const taken = new Set();
  return items.map(({ id, name }) => {
    const fallback = 'Topic_' + id;
    const title = cleanTitle(name);
    const marker = ' (' + id + ')';
    const reserved = /^topic_[1-9]\d{0,9}$/i.test(title) && title.toLowerCase() !== fallback.toLowerCase();
    let folder = fallback;
    if (mode !== 'id' && title && name !== fallback) {
      folder = mode === 'name' && !reserved ? title : title + marker;
    }
    const base = folder.endsWith(marker) ? folder : folder + marker;
    let suffix = folder === base ? 1 : 0;
    while (taken.has(folderKey(folder))) folder = ++suffix === 1 ? base : base + '_' + suffix;
    taken.add(folderKey(folder));
    return folder;
  });
}

export function sampleParts(s, job, topic) {
  const split = job?.name?.lastIndexOf('.') ?? -1;
  const ext = split > 0 ? job.name.slice(split) : '.iso';
  const today = new Date();
  const values = {
    topic,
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
      media_type:
        job.icon === 'video'
          ? 'video'
          : job.icon === 'music'
            ? 'audio'
            : job.icon === 'photo'
              ? 'photo'
              : 'document',
      message_id: String(job.msg),
      file_name: split > 0 ? job.name.slice(0, split) : job.name,
      caption: job.channel,
    });
  const basePath = s.save.trim().replace(/[\\/]+$/, '');
  const d = basePath.includes('\\') ? '\\' : '/';
  const parts = [basePath, ...s.dir.map((k) => values[k]), s.name.map((k) => values[k]).join(s.sep) + ext];
  return { parts, separator: d };
}

export function settingsText(t) {
  const addressSchemes = [
    { value: 'direct', label: t('proxy.direct') },
    { value: 'socks5', label: 'SOCKS5' },
    { value: 'socks4', label: 'SOCKS4' },
    { value: 'http', label: 'HTTP' },
  ];
  const labelProxy = (p) => (p.scheme === 'direct' ? t('proxy.direct') : p.scheme.toUpperCase());
  const mediaNames = Object.fromEntries(media.map((key) => [key, mediaLabel(key, t)]));
  const prefixNames = {
    topic: t('picker.topic'),
    chat_title: t('prefix.chat'),
    media_datetime: t('prefix.date'),
    media_type: t('prefix.type'),
    message_id: t('details.message'),
    file_name: t('prefix.file'),
    caption: t('prefix.caption'),
  };
  function proxyIssue(p) {
    if (p.scheme === 'direct') return '';
    if (!goodHost(p.hostname)) return t('validate.host');
    if (!isPort(p.port)) return t('validate.port');
    return '';
  }
  function channelError(row, others, original) {
    if (!peerOK(row.id)) return t('validate.channel');
    if (
      others.some(
        (r) => r.id.trim().replace(/^@/, '').toLowerCase() === row.id.trim().replace(/^@/, '').toLowerCase(),
      )
    )
      return t('validate.exists');
    // The checkpoint after the final possible message is persisted only by the scanner.
    const atEnd = row.from === '2147483648' && original?.id === row.id && original.from === row.from;
    const inRange = (x) => /^\d{0,10}$/.test(x) && +x < 2147483648;
    if ((!atEnd && !inRange(row.from)) || !inRange(row.to) || !inRange(row.limit)) return t('validate.range');
    if (
      +row.to > 0 &&
      +row.from > +row.to &&
      !(original?.id === row.id && original?.from === row.from && original?.to === row.to)
    )
      return t('validate.order');
    if (row.dest && !peerOK(row.dest)) return t('validate.dest');
    return '';
  }
  function validate(s, original = {}) {
    const changed = (key) => JSON.stringify(s[key]) !== JSON.stringify(original[key]);
    if (changed('proxy') && proxyIssue(s.proxy)) return ['proxy', proxyIssue(s.proxy)];
    if (changed('save') && !s.save.trim()) return ['download', t('validate.folder')];
    if (changed('types') && !s.types.length) return ['download', t('validate.media')];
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
        return ['download', t('validate.formats', { type: mediaNames[key] })];
    }
    if (changed('name') && !s.name.length) return ['naming', t('validate.name')];
    if (changed('sep') && /[\\/:*?"<>|]/.test(s.sep)) return ['naming', t('validate.sep')];
    if (changed('appId') && s.appId && (!/^[1-9]\d{0,9}$/.test(s.appId) || +s.appId >= 2147483648))
      return ['account', t('validate.appId')];
    if (changed('bind') && s.bind && !/^[1-9]\d{0,14}$/.test(s.bind)) return ['account', t('validate.user')];
    if (
      s.bot &&
      (changed('bot') || changed('allow')) &&
      parts(s.allow).some((x) => !/^([1-9]\d{0,14})$/.test(x))
    )
      return ['bot', t('validate.allow')];
    if (s.drive && (changed('drive') || changed('remote') || changed('adapter')) && !s.remote.trim())
      return ['cloud', t('validate.remote')];
    if (s.web && (changed('web') || changed('host')) && !goodHost(s.host)) return ['web', t('validate.bind')];
    if (s.web && (changed('web') || changed('webPort')) && !isPort(s.webPort))
      return ['web', t('validate.webPort')];
    if (s.apiHash && !/^[0-9a-f]{32}$/i.test(s.apiHash)) return ['account', t('validate.hash')];
    if (s.bot && !s.hasBotToken && !s.botToken) return ['bot', t('error.missing_bot_token')];
    // Count Unicode code points, matching Python's len() for non-BMP characters.
    if (s.webSecret && Array.from(s.webSecret).length < 8) return ['web', t('validate.secret')];
    return null;
  }
  return { addressSchemes, labelProxy, mediaNames, prefixNames, proxyIssue, channelError, validate };
}
