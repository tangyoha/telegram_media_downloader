import { useI18n, Message } from './I18n';
import React, { useState, useRef } from 'react';
import { Download, Forward, Radio, RadioTower, MessageSquareText, Plus, ArrowRight } from 'lucide-react';
import { Combo, Modal, Confirm, TextField, ErrorLine, Toggle } from './Controls';
import { requestKey } from './api';
import { hasTopicRule, isMessageId } from './filterRules';
import { parseChatLink, parseMessageLink, peerOK } from './settingsModel';
import { FilterField, summary } from './DownloadFilter';
import { TaskTopics, useTopics } from './TopicPicker';
import { archiveDefaults } from './ArchiveEditor';
import { BusyButton } from './Waiting';

const kinds = [
  ['download', 'kind.newDownload', Download],
  ['forward', 'kind.newForward', Forward],
  ['listen', 'kind.newListen', Radio],
];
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

  const [kind, pick] = useState(prefill?.kind || (prefill || initial === 'all' ? 'download' : initial)),
    [full, setFull] = useState(prefill?.range === 'channel'),
    [follow, setFollow] = useState(!!prefill?.follow),
    [filter, setFilter] = useState(prefill?.filter || ''),
    [archiveChoice, setArchiveChoice] = useState({ peer: prefill?.peer, value: prefill?.archive }),
    [ruleSource, setRuleSource] = useState({ peer: prefill?.peer, chatId: prefill?.topicSource }),
    [link, set] = useState(String(prefill?.peer ?? '')),
    [channel, setChannel] = useState(null),
    [first, setFirst] = useState(null),
    [dest, target] = useState(''),
    [fromId, from] = useState(prefill?.msg ? String(prefill.msg) : ''),
    [toId, end] = useState(''),
    [mode, method] = useState(settings.mode || 'copy'),
    [tried, mark] = useState(false),
    [confirm, ask] = useState(false);
  const last = useRef(null);
  // The question stays open while its answer is on the way. A failure returns to the form.
  const asked = useRef(false);
  if (asked.current && !submitting && confirm && feedback) ask(false);
  asked.current = submitting;
  const d = kind === 'download',
    whole = d && full,
    live = kind === 'listen';
  const message = d && parseMessageLink(link.trim());
  const parsed = !whole && message;
  const inferred = message?.peer || parseChatLink(link.trim()) || (peerOK(link) ? link.trim() : '');
  const channelInput = channel ?? inferred;
  const entered = channelInput.trim();
  // A message link names the chat and where to begin. The user can still change or clear that ID.
  const entry = channel === null ? message : parseMessageLink(entered);
  const start = (first ?? String(entry?.msg ?? '')).trim();
  const value = whole ? entry?.peer || parseChatLink(entered) || entered : link.trim();
  const peer = dest.trim();
  const mid = parsed ? String(parsed.msg) : fromId.trim(),
    high = toId.trim() || mid;
  const normalize = (s) => String(s).trim().replace(/^@/, '').toLowerCase();
  const source = parsed?.peer || value;
  const saved = d && source && settings.chats?.find((c) => normalize(c.id) === normalize(source));
  const catalog = useTopics(d ? source : '');
  const archive =
    archiveChoice.value && normalize(archiveChoice.peer) === normalize(source)
      ? archiveChoice.value
      : archiveDefaults(settings);
  const topicRule = hasTopicRule(filter);
  const forumId = catalog.forum ? catalog.chatId : undefined;
  const differentPeer = (origin) => !!origin.peer && normalize(origin.peer) !== normalize(source);
  const changedPeer = differentPeer(ruleSource);
  // The active filter and its undo copy can both predate discovery.
  // Pin each to its own first verified forum, even if the other was removed.
  function bindRuleSource(origin) {
    if (!origin || origin.chatId || !forumId || differentPeer(origin)) return origin;
    return { peer: source, chatId: forumId };
  }
  const bound = bindRuleSource(ruleSource);
  if (topicRule && bound !== ruleSource) setRuleSource(bound);
  const topicSource = topicRule ? ruleSource.chatId : parsed?.topic ? forumId : undefined;
  const stale = topicRule && (topicSource && catalog.chatId ? topicSource !== catalog.chatId : changedPeer);
  // Without a catalog the editor can still ask for review using the peer
  // label. Only a verified forum supplies a numeric ID for submission.
  const topics = stale ? { ...catalog, stale, catalog: [], chatId: catalog.chatId ?? source } : catalog;
  const changedSource = topicRule && (changedPeer || stale);
  const issue =
    !parsed && !peerOK(value)
      ? t(whole ? 'create.chatError' : d ? 'create.linkError' : 'create.sourceError')
      : (whole ? start : !live) && !isMessageId(whole ? start : mid)
        ? t('create.messageError')
        : kind === 'forward' && (!isMessageId(high) || +high < +mid)
          ? t('create.rangeError')
          : !d && !peerOK(peer)
            ? t('create.destError')
            : !d && value.toLowerCase() === peer.toLowerCase()
              ? t('create.loop')
              : '';
  const send = () => {
    if (busy || issue || (d && stale)) return;
    const body = whole
      ? {
          kind,
          peer: value,
          range: 'channel',
          confirm: true,
          ...(start && { msg: +start }),
          ...(follow && { follow }),
        }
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
    if (d && topicSource) body.topicSource = topicSource;
    // The running worker may still have the defaults from before the last save.
    if (d) body.archive = archive;
    const fingerprint = JSON.stringify(body);
    if (last.current?.fingerprint !== fingerprint) last.current = { key: requestKey(), fingerprint };
    create({ ...body, key: last.current.key });
  };
  function submit() {
    mark(true);
    if (!issue && !(d && stale)) {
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
          <BusyButton
            className="btn primary"
            icon={d ? Plus : ArrowRight}
            busy={submitting}
            disabled={busy && !submitting}
            onClick={submit}
          >
            {d ? t('create.submit') : t('create.review')}
          </BusyButton>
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
                  if (whole && !link) set(entry ? entered : value);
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
          label={t(whole ? 'create.chat' : d ? 'create.link' : live ? 'create.watch' : 'details.source')}
          placeholder={whole ? t('create.chatHint') : d ? 'https://t.me/channel/123' : t('create.peer')}
          value={whole ? channelInput : link}
          onChange={(e) => {
            if (!whole) set(e.target.value);
            // An ID belongs to the chat it was entered for.
            setChannel(whole ? e.target.value : null);
            setFirst(null);
          }}
        />
        {whole && (
          <>
            <TextField
              label={t('create.from')}
              inputMode="numeric"
              placeholder={t('create.fromFirst')}
              value={start}
              onChange={(e) => setFirst(e.target.value)}
            />
            <Toggle
              label={t('create.follow')}
              description={t('create.followHint')}
              value={follow}
              onChange={setFollow}
            />
          </>
        )}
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
            ruleSource={topicRule ? ruleSource : undefined}
            bindRuleSource={bindRuleSource}
            channelRule={saved?.filter}
            onChange={(v, origin) => {
              setRuleSource(origin ?? { peer: source, chatId: forumId });
              setFilter(v);
              clearError();
            }}
          >
            {(openRules, change) => (
              <>
                <TaskTopics
                  topics={topics}
                  single={!whole}
                  thread={parsed?.topic}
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
          icon={Download}
          busy={submitting}
          close={() => ask(false)}
          confirm={send}
          disabled={busy && !submitting}
        >
          <Message
            id={start ? 'filter.checkFrom' : 'filter.checkBody'}
            values={{ source: <bdi>{value}</bdi>, id: start }}
          />
          {follow && <p className="df-confirm">{t('create.followHint')}</p>}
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
          icon={live ? Radio : Forward}
          busy={submitting}
          confirm={send}
          disabled={busy && !submitting}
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
