import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Hash,
  Search,
  X,
  ChevronDown,
  MessagesSquare,
  SearchX,
  FolderTree,
  ChevronRight,
} from 'lucide-react';
import { Modal, IconButton } from './Controls';
import { useI18n } from './I18n';
import { api } from './api';
import { peerOK } from './settingsModel';
import { filterLength, isMessageId, maxFilterLength, topicIds, topicSelection } from './filterRules';
import { ArchiveEditor, archiveExample } from './ArchiveEditor';
import './topicPicker.css';

// Most lookups end sooner. A hint that only flashes would move the form.
const slowLookup = 1000;
const merge = (prev, items) => [...new Map([...prev, ...items].map((t) => [t.id, t])).values()];
function label(id, topics) {
  const name = topics.catalog?.find((item) => item.id === +id)?.name;
  if (!name) return '#' + id;
  return topics.catalog.some((item) => item.id !== +id && item.name === name) ? name + ' #' + id : name;
}
export const topicSummary = (ids, topics) => ids.map((id) => label(id, topics)).join(', ');

async function fetchPage(peer, query, offset, signal) {
  const page = await api(
    'tasks/topics',
    { peer, ...(query && { query }), ...(offset && { offset }) },
    signal,
  );
  if (
    typeof page.forum !== 'boolean' ||
    (page.forum && (!Number.isSafeInteger(page.chatId) || page.chatId >= 0)) ||
    !Array.isArray(page.topics) ||
    !page.topics.every(
      (item) => item && Number.isInteger(item.id) && isMessageId(item.id) && typeof item.name === 'string',
    ) ||
    (page.more && (!Number.isInteger(page.offset) || page.offset <= offset))
  )
    throw new Error('request_failed');
  return page;
}

// Discovery and the picker share the first page. Retain names from subsequent
// pages for the current source only, even when a search is cleared.
export function useTopics(source, forum) {
  const peer = source && peerOK(String(source)) && forum !== false ? String(source).trim() : '';
  const [data, set] = useState(null);
  const [attempt, retry] = useState(0);
  // Clearing and retyping the same username starts a distinct lookup.
  const lookup = useMemo(() => ({ peer, attempt }), [peer, attempt]);
  useEffect(() => {
    if (!peer) return;
    const controller = new AbortController();
    const { signal } = controller;
    const hint = setTimeout(() => set({ lookup, loading: true, slow: true }), 400 + slowLookup);
    const timer = setTimeout(async () => {
      try {
        const page = await fetchPage(peer, '', 0, signal);
        if (!signal.aborted) set({ ...page, lookup, catalog: page.topics });
      } catch (error) {
        if (!signal.aborted) set({ lookup, failed: error.message });
      } finally {
        clearTimeout(hint);
      }
    }, 400);
    return () => {
      clearTimeout(hint);
      clearTimeout(timer);
      controller.abort();
    };
  }, [peer, lookup]);
  const remember = useCallback(
    (items) =>
      set((old) => (old?.lookup === lookup ? { ...old, catalog: merge(old.catalog || [], items) } : old)),
    [lookup],
  );
  return {
    peer,
    forum,
    remember,
    retry: () => retry((n) => n + 1),
    ...(peer && data?.lookup === lookup ? data : { loading: !!peer }),
  };
}

export function TopicPicker({ topics, value, ...props }) {
  const source = topics.chatId ?? topics.peer;
  const [initial] = useState(source);
  return <TopicDraft key={source} topics={topics} value={source === initial ? value : []} {...props} />;
}

function TopicDraft({ value, topics, apply, close, canClear = false, valid }) {
  const { t, describe } = useI18n();
  const [draft, set] = useState(() => topicIds(value));
  const [search, type] = useState('');
  const [offset, more] = useState(0);
  const [result, write] = useState(null);
  const [attempt, retry] = useState(0);
  const term = search.trim();
  const manualId = term.replace(/^#/, '');
  const { peer, chatId, remember, forum, failed } = topics;
  const remote = !!(chatId && forum && !failed && (term || offset || attempt));
  const current = remote ? (result?.term === term ? result : null) : topics;
  const loading = remote ? current?.request !== offset || current?.attempt !== attempt : topics.loading;
  const visible = current?.topics || [];
  const checked = !!visible.length && visible.every(({ id }) => draft.includes(String(id)));
  const tooLong = valid && !valid(draft);
  useEffect(() => {
    if (!remote) return;
    const controller = new AbortController();
    const { signal } = controller;
    const timer = setTimeout(
      async () => {
        try {
          // A username may change hands between the first page and a search.
          const page = await fetchPage(chatId, term, offset, signal);
          if (!page.forum || page.chatId !== chatId) throw new Error('topic_source_changed');
          if (!signal.aborted) {
            remember(page.topics);
            write((old) => ({
              ...page,
              term,
              request: offset,
              attempt,
              topics: offset ? merge(old?.topics || [], page.topics) : page.topics,
            }));
          }
        } catch (error) {
          if (!signal.aborted)
            write((old) => ({ ...(offset && old), term, request: offset, attempt, failed: error.message }));
        }
      },
      offset ? 0 : 300,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [chatId, term, remote, offset, attempt, remember]);
  function searchFor(next) {
    type(next);
    if (next.trim() === term) return;
    more(0);
    write(null);
  }
  function retryPage() {
    // A Telegram cursor can expire while the dialog is open. Restart the
    // current search from its first page without losing any checked IDs.
    more(0);
    write(null);
    if (failed) topics.retry();
    else retry((n) => n + 1);
  }
  function loadMore() {
    write({ topics: visible, term });
    more(current.offset);
  }
  const toggle = (id) => set(draft.includes(id) ? draft.filter((i) => i !== id) : [...draft, id]);
  const selectVisible = () => {
    const ids = visible.map((item) => String(item.id));
    set(checked ? draft.filter((id) => !ids.includes(id)) : [...new Set([...draft, ...ids])]);
  };
  const problem = current?.failed || current?.problem || topics.problem;
  const manual = topics.limited || current?.limited || current?.failed || !peer || !forum;
  return (
    <Modal
      title={t('picker.choose')}
      kind="tp-picker"
      onClose={close}
      actions={
        <>
          <span className="tp-selection" role="status">
            {t('picker.selected', { n: draft.length })}
          </span>
          <button className="btn plain" onClick={close}>
            {t('common.cancel')}
          </button>
          <button className="btn primary" disabled={!draft.length || tooLong} onClick={() => apply(draft)}>
            {t('common.confirm')}
          </button>
        </>
      }
    >
      {peer && (
        <div className="tp-peer">
          <MessagesSquare size={17} />
          <bdi>{topics.channel || peer}</bdi>
          {!topics.more && !topics.limited && topics.topics?.length > 0 && (
            <span>{t('picker.total', { n: topics.topics.length })}</span>
          )}
        </div>
      )}
      <div className="tp-search">
        <Search size={17} />
        <input
          data-initial=""
          aria-label={t('picker.search')}
          placeholder={t('picker.search')}
          value={search}
          maxLength={100}
          onChange={(e) => searchFor(e.target.value)}
        />
        {search && <IconButton label={t('picker.reset')} icon={X} onClick={() => searchFor('')} />}
      </div>
      {manual && (
        <p className="note tp-limited">
          {!loading && problem && describe(problem) + ' '}
          {t('picker.limited')}
        </p>
      )}
      {manual && isMessageId(manualId) && !draft.includes(manualId) && (
        <button
          className="link-btn"
          onClick={() => {
            toggle(manualId);
            searchFor('');
          }}
        >
          {t('common.add')} #{manualId}
        </button>
      )}
      <div className="tp-bulk">
        <button disabled={!visible.length} onClick={selectVisible}>
          {t(checked ? 'picker.unselect' : 'picker.select')}
        </button>
        {canClear ? (
          <button onClick={() => apply([])}>{t('picker.any')}</button>
        ) : (
          <button disabled={!draft.length} onClick={() => set([])}>
            {t('picker.clear')}
          </button>
        )}
      </div>
      <div className="tp-options" role="group" aria-label={t('picker.topic')} aria-busy={!!loading}>
        {visible.map(({ id, name }) => (
          <label key={id} className="tp-row">
            <input
              type="checkbox"
              checked={draft.includes(String(id))}
              onChange={() => toggle(String(id))}
              aria-label={name + ' #' + id}
            />
            <span className="tp-badge">
              <Hash size={17} />
            </span>
            <strong dir="auto">{name}</strong>
            <small>#{id}</small>
          </label>
        ))}
        {loading ? (
          <p className="note" role="status">
            {t('records.loading')}
          </p>
        ) : current?.failed ? (
          <button className="link-btn" onClick={retryPage}>
            {t('common.retry')}
          </button>
        ) : current?.more ? (
          <button className="link-btn" onClick={loadMore}>
            {t('picker.more')}
          </button>
        ) : (
          !visible.length && (
            <div className="tp-empty">
              <SearchX size={26} />
              <span>{t('common.noMatches')}</span>
              {term && <button onClick={() => searchFor('')}>{t('picker.all')}</button>}
            </div>
          )
        )}
      </div>
      {draft.length > 0 && (
        <div className="tp-chips">
          {draft.map((id) => (
            <button
              key={id}
              onClick={() => toggle(id)}
              aria-label={t('naming.remove', { field: label(id, topics) })}
            >
              <bdi>{label(id, topics)}</bdi>
              <X size={13} />
            </button>
          ))}
        </div>
      )}
      {tooLong && (
        <p className="df-error" role="alert">
          {t('filter.length')}
        </p>
      )}
    </Modal>
  );
}

export function TopicField({ value, topics, change }) {
  const { t } = useI18n();
  const [open, show] = useState(false);
  const ids = topicIds(value);
  const text = ids.length > 2 ? t('picker.selected', { n: ids.length }) : topicSummary(ids, topics);
  return (
    <div className="tp-field">
      <button
        className="combo-open"
        aria-haspopup="dialog"
        aria-label={t('picker.choose') + ' ' + text}
        onClick={() => show(true)}
      >
        <span>{text || t('picker.choose')}</span>
        <ChevronDown size={16} />
      </button>
      {open && (
        <TopicPicker
          value={ids}
          topics={topics}
          close={() => show(false)}
          apply={(ids) => {
            change(ids);
            show(false);
          }}
        />
      )}
    </div>
  );
}

function ArchiveModal({ value, settings, source, apply, close }) {
  const { t } = useI18n();
  const [draft, set] = useState(value);
  return (
    <Modal
      title={t('picker.once')}
      kind="tp-archive-dialog"
      onClose={close}
      actions={
        <>
          <button className="btn plain" onClick={close}>
            {t('common.cancel')}
          </button>
          <button className="btn primary" onClick={() => apply(draft)}>
            {t('filter.apply')}
          </button>
        </>
      }
    >
      <ArchiveEditor value={draft} onChange={set} source={source} settings={settings} />
    </Modal>
  );
}

export function TaskTopics({
  topics,
  single,
  thread,
  filter,
  change,
  settings,
  archive,
  setArchive,
  openRules,
}) {
  const { t, describe } = useI18n();
  const [layer, show] = useState('');
  if (topics.slow)
    return (
      <small className="note" role="status">
        {t('picker.lookingUp')}
      </small>
    );
  if (topics.failed && !topics.forum)
    return (
      <small className="note">
        {t('picker.failed')} {describe(topics.failed)}{' '}
        <button className="link-btn" onClick={topics.retry}>
          {t('common.retry')}
        </button>
      </small>
    );
  if (!topics.forum) return null;
  const rule = topicSelection(filter);
  const current = topics.stale ? [] : rule?.ids || [];
  const ids = single ? (thread ? [thread] : []) : current;
  const items = ids.length
    ? ids.map((id) => topics.catalog?.find((item) => item.id === +id) || { id: +id })
    : topics.catalog;
  const source = { channel: topics.channel || topics.peer, items };
  const selected = !rule ? t('picker.advanced') : topicSummary(current, topics) || t('picker.all');
  const active = archive.order.includes('topic');
  const close = () => show('');
  return (
    <>
      <div className="tp-compose">
        {single ? (
          <div className="tp-item tp-readonly">
            <Hash size={16} />
            <span>{t('picker.belongs')}</span>
            <b>{thread ? label(thread, topics) : t('picker.detect')}</b>
          </div>
        ) : (
          <button
            className="tp-item"
            aria-haspopup="dialog"
            onClick={() => (rule ? show('pick') : openRules())}
          >
            <Hash size={16} />
            <span>{t('picker.download')}</span>
            <b title={selected}>{selected}</b>
            <ChevronRight size={16} />
          </button>
        )}
        <button className="tp-item" aria-haspopup="dialog" onClick={() => show('archive')}>
          <FolderTree size={16} />
          <span>{t('picker.archive')}</span>
          <b>{t(active ? 'picker.' + archive.mode : 'picker.off')}</b>
          <ChevronRight size={16} />
        </button>
        {active && (
          <div className="tp-path">
            <span>{t('picker.path')}</span>
            <bdi>{archiveExample(archive, settings, source, t)[0].directory}</bdi>
          </div>
        )}
      </div>
      {layer === 'pick' && rule && (
        <TopicPicker
          canClear
          value={current}
          topics={topics}
          close={close}
          valid={(ids) => filterLength(rule.withIds(ids)) <= maxFilterLength}
          apply={(ids) => {
            change(rule.withIds(ids), topics.chatId);
            close();
          }}
        />
      )}
      {layer === 'archive' && (
        <ArchiveModal
          value={archive}
          settings={settings}
          source={source}
          close={close}
          apply={(next) => {
            setArchive(next);
            close();
          }}
        />
      )}
    </>
  );
}
