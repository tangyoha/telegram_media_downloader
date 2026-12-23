import { useI18n, Message } from './I18n';
import React, { useState, useRef } from 'react';
import { Download, Forward, Radio, RadioTower, MessageSquareText } from 'lucide-react';
import { Combo, Modal, Confirm, TextField, ErrorLine } from './Controls';
import { peerOK } from './settingsModel';
import { FilterField, summary } from './DownloadFilter';
import { TaskTopics, useTopics } from './TopicPicker';
import { archiveDefaults, archiveOverride } from './ArchiveEditor';

const kinds = [
  ['download', 'kind.newDownload', Download],
  ['forward', 'kind.newForward', Forward],
  ['listen', 'kind.newListen', Radio],
];
// LAN HTTP lacks randomUUID(). The server accepts an opaque idempotency key.
const newId = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) => n.toString(16).padStart(2, '0')).join('');
const isId = (value) => /^[1-9]\d{0,9}$/.test(value) && Number(value) <= 2147483647;
export function NewTask({
  initial,
  close,
  create,
  settings,
  busy,
  feedback,
  clearError,
  submitting,
  prefill,
}) {
  const { t } = useI18n();

  const [kind, pick] = useState(prefill || initial === 'all' ? 'download' : initial),
    [full, setFull] = useState(prefill?.range === 'channel'),
    [filter, setFilter] = useState(prefill?.filter || ''),
    [archiveChoice, setArchiveChoice] = useState({ peer: prefill?.peer, value: prefill?.archive }),
    [rulePeer, setRulePeer] = useState(prefill?.peer || ''),
    [link, set] = useState(String(prefill?.peer ?? '')),
    [channel, setChannel] = useState(String(prefill?.peer ?? '')),
    [dest, target] = useState(''),
    [fromId, from] = useState(prefill?.msg ? String(prefill.msg) : ''),
    [toId, end] = useState(''),
    [mode, method] = useState(settings.mode || 'copy'),
    [tried, mark] = useState(false),
    [confirm, ask] = useState(false);
  const last = useRef(null);
  const d = kind === 'download',
    whole = d && full,
    live = kind === 'listen',
    value = whole
      ? channel.trim().replace(/^https:\/\/(?:www\.)?(?:t\.me|telegram\.me)\/([a-zA-Z_0-9]+)\/?$/i, '@$1')
      : link.trim(),
    peer = dest.trim();
  const parsed =
    d &&
    !whole &&
    /^https:\/\/(?:www\.)?(?:t\.me|telegram\.me)\/(?:c\/[0-9]+|[A-Za-z0-9_]+)(?:\/[1-9]\d{0,9})?\/([1-9]\d{0,9})(?:\?(?:single(?:=1)?|thread=[1-9]\d{0,9})(?:&single)?)?$/.exec(
      value,
    );
  const mid = parsed?.[1] || fromId.trim(),
    high = toId.trim() || mid;
  const normalize = (s) => String(s).trim().replace(/^@/, '').toLowerCase();
  const source = parsed
    ? value.split('/')[3] === 'c'
      ? '-100' + value.split('/')[4]
      : value.split('/')[3]
    : value;
  const saved = d && source && settings.chats?.find((c) => normalize(c.id) === normalize(source));
  const topics = useTopics(d ? source : '');
  const defaults = archiveDefaults(settings);
  const archive =
    archiveChoice.value && normalize(archiveChoice.peer) === normalize(source)
      ? archiveChoice.value
      : defaults;
  const thread =
    parsed &&
    (value.match(/[?&]thread=(\d+)/)?.[1] || value.match(/\.me\/(?:c\/\d+|[\w]+)\/(\d+)\/\d+/)?.[1]);
  const changedSource = rulePeer && normalize(rulePeer) !== normalize(source) && /\btopic_id\b/.test(filter);
  const issue =
    !parsed && !peerOK(value)
      ? d && !whole
        ? t('create.linkError')
        : t('create.sourceError')
      : !live && !whole && !isId(mid)
        ? t('create.messageError')
        : kind === 'forward' && (!isId(high) || +high < +mid)
          ? t('create.rangeError')
          : !d && !peerOK(peer)
            ? t('create.destError')
            : !d && value.toLowerCase() === peer.toLowerCase()
              ? t('create.loop')
              : '';
  const send = () => {
    if (busy || issue) return;
    ask(false);
    const body = whole
      ? { kind, peer: value, range: 'channel', confirm: true }
      : parsed
        ? { kind, link: value }
        : {
            kind,
            peer: value,
            ...(live ? {} : { msg: +mid }),
            ...(kind === 'forward' ? { end: +high } : {}),
            ...(d ? {} : { dest: peer, mode, confirm: true }),
          };
    if (d && filter) body.filter = filter;
    if (d && archiveOverride(archive, defaults)) body.archive = archive;
    const fingerprint = JSON.stringify(body);
    if (last.current?.fingerprint !== fingerprint) last.current = { key: newId(), fingerprint };
    create({ ...body, key: last.current.key });
  };
  function submit() {
    mark(true);
    if (!issue) {
      if (d && !whole) send();
      else ask(true);
    }
  }
  return (
    <Modal
      kind={d ? 'df-create' : ''}
      title={t('tasks.new')}
      onClose={close}
      actions={
        <>
          <button className="btn plain" onClick={close} disabled={submitting}>
            {t('common.cancel')}
          </button>
          <button className="btn primary" disabled={busy} onClick={submit}>
            {d ? t('create.submit') : t('create.review')}
          </button>
        </>
      }
    >
      <div className="form-stack" onChange={clearError}>
        <Combo
          label={t('nav.tasks')}
          value={kind}
          options={kinds.map(([value, label, icon]) => ({ value, label: t(label), icon }))}
          onChange={(v) => {
            pick(v);
            mark(false);
            clearError();
          }}
        />
        {d && (
          <div className="df-options df-range" role="group" aria-label={t('filter.range')}>
            {[
              ['channel', RadioTower],
              ['single', MessageSquareText],
            ].map(([key, Icon]) => (
              <button
                key={key}
                aria-pressed={(key === 'channel') === whole}
                onClick={() => {
                  if ((key === 'channel') === whole) return;
                  if (!whole && !channel && peerOK(source)) setChannel(source);
                  if (whole && !link) set(value);
                  setFull(!whole);
                  mark(false);
                  clearError();
                }}
              >
                <Icon size={16} />
                {t('filter.' + key)}
              </button>
            ))}
          </div>
        )}
        <TextField
          label={d && !whole ? t('create.link') : live ? t('create.watch') : t('details.source')}
          placeholder={d && !whole ? 'https://t.me/channel/123' : t('create.peer')}
          value={whole ? channel : link}
          onChange={(e) => (whole ? setChannel : set)(e.target.value)}
        />
        {!live && !whole && !parsed && (
          <div className={d ? '' : 'pair'}>
            <TextField
              label={d ? t('details.message') : t('create.from')}
              inputMode="numeric"
              placeholder={t('create.integer')}
              value={fromId}
              onChange={(e) => from(e.target.value)}
            />
            {!d && (
              <TextField
                label={t('create.to')}
                inputMode="numeric"
                placeholder={t('create.single')}
                value={toId}
                onChange={(e) => end(e.target.value)}
              />
            )}
          </div>
        )}
        {!d && (
          <>
            <TextField
              label={t('details.target')}
              placeholder={t('create.peer')}
              value={dest}
              onChange={(e) => target(e.target.value)}
            />
            <Combo
              label={t('create.method')}
              options={[
                { value: 'copy', label: t('mode.copy') },
                { value: 'forward', label: t('mode.forward') },
              ]}
              value={mode}
              onChange={method}
            />
          </>
        )}
        {d && (
          <FilterField
            key={normalize(source)}
            value={filter}
            topics={topics}
            channelRule={saved?.filter}
            onChange={(v) => {
              setRulePeer(source);
              setFilter(v);
              clearError();
            }}
          >
            {(openRules, change) => (
              <>
                <TaskTopics
                  topics={topics}
                  single={!whole}
                  thread={thread}
                  filter={filter}
                  change={change}
                  settings={settings}
                  archive={archive}
                  setArchive={(next) => {
                    setArchiveChoice({ peer: source, value: next });
                    clearError();
                  }}
                  openRules={openRules}
                />
                {changedSource && (
                  <small className="note" role="status">
                    {t('picker.review')}
                  </small>
                )}
              </>
            )}
          </FilterField>
        )}
        <small className="note">
          {whole
            ? t('filter.allHint')
            : d
              ? t('create.downloadHint')
              : live
                ? t('create.listenHint')
                : t('create.forwardHint')}
        </small>
        <ErrorLine>{feedback || (tried && issue)}</ErrorLine>
      </div>
      {confirm && whole && (
        <Confirm
          title={t('filter.checkAll')}
          label={t('filter.start')}
          close={() => ask(false)}
          confirm={send}
          disabled={busy}
        >
          <Message id="filter.checkBody" values={{ source: <bdi>{value}</bdi> }} />
          <p className="df-confirm">{summary(filter, t, topics)}</p>
          {topics.forum && (
            <p className="df-confirm">
              {t('picker.archive')} ·{' '}
              {t(archive.order.includes('topic') ? 'picker.' + archive.mode : 'picker.off')}
            </p>
          )}
        </Confirm>
      )}
      {confirm && !whole && (
        <Confirm
          title={live ? t('create.askListen') : t('create.askForward')}
          close={() => ask(false)}
          label={live ? t('create.listen') : t('create.forward')}
          confirm={send}
          disabled={busy}
        >
          <Message
            id={
              live
                ? mode === 'copy'
                  ? 'create.liveCopy'
                  : 'create.liveForward'
                : mode === 'copy'
                  ? 'create.rangeCopy'
                  : 'create.rangeForward'
            }
            values={{
              source: (
                <bdi>
                  <b>{value}</b>
                </bdi>
              ),
              dest: (
                <bdi>
                  <b>{peer}</b>
                </bdi>
              ),
              range: '#' + mid + (high !== mid ? ' – #' + high : ''),
            }}
          />{' '}
          {t('create.real')}
          <ErrorLine>{feedback}</ErrorLine>
        </Confirm>
      )}
    </Modal>
  );
}
