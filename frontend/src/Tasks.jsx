import React, { memo, useCallback, useState, useEffect, useMemo, useRef, useLayoutEffect } from 'react';
import {
  Plus,
  Search,
  X,
  ChevronDown,
  ChevronRight,
  SlidersHorizontal,
  Globe2,
  Bot,
  FileCog2,
  Inbox,
  CircleAlert,
  Pause,
  Filter,
  CheckCircle2,
  Download,
  Forward,
  Radio,
  RefreshCw,
} from 'lucide-react';
import { Combo, IconButton } from './Controls';
import { NewTask } from './JobDialogs';
import Details from './Details';
import { HistoryButton } from './DownloadHistory';
import { resultCount } from './historyData';
import { actionFor, idle, isScan, noData, onlySkipped, openTotal, pendingVerification, watching } from './jobs';
import { useI18n } from './I18n';
import { useMedia, Sheet, FileArt, Track, QuickAction, JobName, Mark } from './Parts';
import { Pocket, Speed, Snapshot, Filters, statusKeys } from './Activity';
import { RowSkeleton, Spin, shake, useDelayed, useLinger } from './Waiting';
import { useListMotion } from './listMotion';
import { edges, useEdges } from './motion';
const origins = { all: Filter, web: Globe2, bot: Bot, config: FileCog2 };
const empty = { query: '', source: 'all', status: 'all' };
function Info({ job: j, restored, held }) {
  const {
    t,
    describe,
    describeJob,
    jobs: { actions, status, pair, deliveryLabel, when, bytes, pace, extra, percent, remaining },
  } = useI18n();

  function routeLine(j) {
    if (j.kind === 'listen') {
      const line = {
        active: 'listener.ready',
        paused: 'listener.paused',
        waiting: 'listener.waiting',
        stopped: 'listener.stopped',
      }[j.state];
      return line ? t(line) : status(j);
    }
    if (j.skipped) return t('tasks.skipped', { n: j.skipped });
    if (!j.msg) return status(j);
    return t('tasks.message', { id: j.msg }) + (j.end && j.end !== j.msg ? ' – #' + j.end : '');
  }
  const f = j.kind === 'download';
  // The narrow column has room for the count. The size goes below the speed.
  const brief = pair(j, true);
  const still = restored || idle(j, held);
  const nothingNew = j.checked != null && !j.found;
  if (j.issue)
    return (
      <span className="progress-cell fail-info undone">
        <span className="inline-value">
          <CircleAlert size={14} />
          {t('tasks.undone', { action: actions[j.issue.action] })}
        </span>
        <span>{describe(j.issue.error)}</span>
      </span>
    );
  // The bar fills, turns green and confirms before the row joins the finished group.
  if (f && j.landed && j.state === 'done')
    return (
      <>
        <span className="progress-cell file-meter">
          <span className="track-line">
            <Track job={{ ...j, done: j.total }} />
            <b>100%</b>
          </span>
          <span>{pair({ ...j, done: j.total })}</span>
        </span>
        <span className="pace">
          <b className="landed">
            <CheckCircle2 size={15} />
            {t('tasks.complete')}
          </b>
        </span>
      </>
    );
  if (f && j.state === 'active' && !j.total && !j.error)
    return (
      <>
        <span className="progress-cell file-meter">
          {!still && (
            <span className="track-line">
              <Track job={j} open />
            </span>
          )}
          <span>{j.files > 1 ? brief : t('tasks.reading')}</span>
        </span>
        <span className="pace">
          <b>{status(j)}</b>
        </span>
      </>
    );
  if (j.error)
    return (
      <>
        <span className="progress-cell fail-info">
          <span className="inline-value">
            <CircleAlert size={14} />
            {j.error === 'configured_peer_changed'
              ? t('records.checkRoute')
              : describeJob(j)}
          </span>
          <span>
            {j.pendingRetry > 0
              ? `${t('records.pendingRetry', { n: j.pendingRetry })} · ${j.pendingIds.map((id) => '#' + id).join(', ')}`
              : f
                ? brief
                : t('tasks.forwarded', { n: j.done })}
          </span>
        </span>
        <span className="pace">
          <b>{j.actions.includes('retry') ? t('tasks.retryable') : status(j)}</b>
        </span>
      </>
    );
  if (j.state === 'done' && j.pendingRetry > 0)
    return (
      <>
        <span className="progress-cell">
          <span className="inline-value">
            <CircleAlert size={14} />
            {status(j)}
          </span>
          {f && j.results && <span>{t('records.processed', { n: resultCount(j.results) })}</span>}
          {!f && <span>{t('tasks.forwarded', { n: j.done })}</span>}
        </span>
        <span className="pace">
          <b>{f ? t('records.saved') + ' · ' + (j.results?.saved ?? j.completed) : deliveryLabel(j)}</b>
        </span>
      </>
    );
  if (!f)
    return (
      <>
        <span className="progress-cell route-data">
          <span className="inline-value">{t('tasks.forwarded', { n: j.done })}</span>
          <span>{routeLine(j)}</span>
        </span>
        <span className="pace">
          <b>{deliveryLabel(j)}</b>
          <span>{j.last != null ? when(j.last) : t('tasks.noHistory')}</span>
        </span>
      </>
    );
  if ((j.state === 'done' || watching(j)) && j.results && j.history)
    return (
      <>
        <span className="progress-cell">
          <span className="inline-value done-label">
            <CheckCircle2 size={14} />
            {t('records.processed', { n: resultCount(j.results) })}
          </span>
          <span>{t('records.saved')} · {j.results.saved}</span>
        </span>
        <span className="pace">
          <b>{status(j)}</b>
          <span>{nothingNew ? t('tasks.noNew') : `${t('records.filtered')} · ${j.results.filtered}`}</span>
        </span>
      </>
    );
  if (j.state === 'done') {
    const skipped = onlySkipped(j);
    return (
      <>
        <span className="progress-cell">
          <span className="inline-value done-label">
            <CheckCircle2 size={14} />
            {skipped ? pair(j) : t('tasks.complete')}
          </span>
          {!skipped && (j.total > 0 || j.files > 0) && <span>{j.total > 0 ? bytes(j.total) : pair(j)}</span>}
        </span>
        <span className="pace">
          <b>{t('state.done')}</b>
          {nothingNew && <span>{t('tasks.noNew')}</span>}
        </span>
      </>
    );
  }
  if (pendingVerification(j))
    return (
      <>
        <span className="progress-cell">
          <span className="inline-value">{t('tasks.verify')}</span>
          <span>{t('tasks.remembered')}</span>
        </span>
        <span className="pace">
          <b>{t('tasks.unverified')}</b>
        </span>
      </>
    );
  if (!j.total || (j.state === 'waiting' && !j.done))
    return (
      <>
        <span className="progress-cell">
          <span className="inline-value">{j.total > 0 && !openTotal(j) ? bytes(j.total) : brief}</span>
          {j.total > 0 && !openTotal(j) && <span>{t('tasks.waiting')}</span>}
        </span>
        <span className="pace">
          <b>{j.state === 'active' ? pace(j, held) : status(j)}</b>
        </span>
      </>
    );
  if (openTotal(j))
    return (
      <>
        <span className="progress-cell file-meter">
          {j.state === 'active' && !still && (
            <span className="track-line">
              <Track job={j} open />
            </span>
          )}
          <span>{brief}</span>
        </span>
        <span className="pace">
          <b>{j.state === 'active' && !restored ? pace(j, held) : status(j)}</b>
          {extra(j) && <span>{extra(j)}</span>}
        </span>
      </>
    );
  return (
    <>
      <span className="progress-cell file-meter">
        <span className="track-line">
          <Track job={idle(j, held) ? { ...j, state: 'paused' } : j} open={noData(j) && !still} />
          <b>{percent(j)}</b>
        </span>
        <span>
          {pair(j)}
          {j.files > 1 && ' · ' + t('tasks.files', { done: j.completed, total: j.files })}
        </span>
      </span>
      <span className="pace">
        {j.state === 'active' && !restored ? (
          <>
            <b>{pace(j, held)}</b>
            {j.rate > 0 && j.total > j.done && <span>{t('eta.left', { time: remaining(j) })}</span>}
          </>
        ) : (
          <b>{status(j)}</b>
        )}
      </span>
    </>
  );
}
const scanFile = (j) => (j.state === 'active' ? j.name : '');
const shaken = new WeakSet();
// The queue refreshes every second. Only rows whose own data changed are drawn again.
const TaskRow = memo(function TaskRow({ job: j, change, blocked, held, selected, choose, find, arrived }) {
  const {
    t,
    describeJob,
    jobs: { status, pair, deliveryLabel, title, sourceLabels, pace, kindLabels, progressNote },
  } = useI18n();

  const isFile = j.kind === 'download',
    scan = isScan(j),
    note = progressNote(j),
    origin = sourceLabels[j.from];
  const description = [
    status(j),
    origin,
    scan ? t('tasks.channel') : isFile ? j.channel + (j.msg ? ' #' + j.msg : '') : deliveryLabel(j),
    isFile ? describeJob(j) || pair(j) : t('tasks.forwarded', { n: j.done }),
    note,
    isFile && j.state === 'active' && !note ? pace(j, held) : null,
  ]
    .filter(Boolean)
    .join(', ');
  const row = useRef(null);
  useEffect(() => {
    // A row is built anew when it moves or the list changes. The same failure shakes it only once.
    if (!j.issue || shaken.has(j.issue)) return;
    shaken.add(j.issue);
    shake(row.current);
  }, [j.issue]);
  useEffect(() => {
    if (j.landed && j.state === 'failure') shake(row.current);
  }, [j.landed, j.state]);
  return (
    <li
      ref={row}
      data-row-id={j.id}
      data-flip={j.id}
      className={'transfer ' + j.kind + ' ' + j.state + (selected ? ' selected' : '') + (arrived ? ' arrived' : '')}
    >
      {arrived && <i className="arrival" aria-hidden="true" />}
      <button
        className="transfer-body"
        aria-label={t('tasks.inspect', { name: title(j) })}
        aria-pressed={selected}
        aria-description={description}
        onClick={(e) => choose(j, e.currentTarget)}
      >
        <span className="file-info">
          <FileArt job={j} />
          <span className="file-lines">
            <strong>
              <JobName job={j} find={find} />
            </strong>
            <span className="byline">
              {/* The title names the channel. While it runs, this line names the file being saved. */}
              <span>
                {isFile ? <Mark text={scan ? scanFile(j) || t('tasks.channel') : j.channel} find={find} /> : kindLabels[j.kind]}
              </span>
              {isFile && !scan && j.msg > 0 && <span>#{j.msg}</span>}
              <i aria-hidden="true" />
              <span>{origin}</span>
            </span>
          </span>
        </span>
        <Info job={j} restored={!!note} held={held} />
        {note && <span className="progress-note">{note}</span>}
      </button>
      <div className="one-action">
        {!actionFor(j) && !j.issue ? (
          <button
            className="end-open"
            aria-label={t('tasks.inspectBrief', { name: title(j) })}
            onClick={(e) => choose(j, e.currentTarget)}
          >
            <ChevronRight size={17} />
          </button>
        ) : (
          <QuickAction job={j} blocked={blocked} change={change} />
        )}
      </div>
    </li>
  );
});
function Group({ state, rows, closed, collapse, sel, arrived, ...props }) {
  const {
    jobs: { stateLabels },
  } = useI18n();

  if (!rows.length) return null;
  return (
    <section className={'batch ' + state} aria-label={stateLabels[state]}>
      <h2 data-flip={'group:' + state}>
        <button className="fold" aria-expanded={!closed} onClick={collapse}>
          <ChevronDown size={15} className="fold-icon" />
          {stateLabels[state]}
          <span className="total">{rows.length}</span>
        </button>
      </h2>
      {!closed && (
        <ul>
          {rows.map((j) => (
            <TaskRow
              key={j.id}
              job={j}
              {...props}
              selected={sel === j.id}
              arrived={arrived === j.id}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
function SearchLine({ filter, patch, expanded, reveal, input }) {
  const {
    t,
    jobs: { sourceLabels },
  } = useI18n();

  return (
    <div className={'filter-box' + (expanded ? ' entered' : '')}>
      <div className="finder">
        <Search size={16} />
        <input
          aria-label={t('tasks.search')}
          ref={input}
          placeholder={t('tasks.find')}
          type="text"
          inputMode="search"
          enterKeyHint="search"
          autoCapitalize="none"
          autoComplete="off"
          value={filter.query}
          onChange={(e) => patch({ query: e.target.value })}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.preventDefault();
              e.stopPropagation();
              if (filter.query) patch({ query: '' });
              else {
                e.currentTarget.blur();
                reveal(false);
              }
            }
          }}
        />
        {filter.query ? (
          <IconButton
            label={t('tasks.clearSearch')}
            className="clear-s"
            icon={X}
            size={14}
            onClick={() => {
              patch({ query: '' });
              input.current?.focus();
            }}
          />
        ) : (
          <kbd>/</kbd>
        )}
      </div>
      <div className="origin-filter">
        <Combo
          compact
          label={t('tasks.source')}
          options={Object.entries(sourceLabels).map(([value, label]) => ({
            value,
            label,
            icon: origins[value],
          }))}
          value={filter.source}
          onChange={(source) => patch({ source })}
        />
      </div>
    </div>
  );
}
// Starting points for an empty queue. Each opens the form with its type already chosen.
const starters = [
  ['download', 'kind.newDownload', 'tasks.startDownload', Download],
  ['forward', 'kind.newForward', 'tasks.startForward', Forward],
  ['listen', 'kind.newListen', 'tasks.startListen', Radio],
];
function Starters({ kind, open, disabled }) {
  const { t } = useI18n();
  const offered = starters.filter(([key]) => kind === 'all' || key === kind);
  return (
    <div className="empty-state first-use">
      <h2>{t('tasks.empty')}</h2>
      <p>{t('tasks.emptyHint')}</p>
      <div className="starters">
        {offered.map(([key, name, hint, Icon]) => (
          <button key={key} type="button" disabled={disabled} onClick={() => open({ kind: key })}>
            <span className={'art ' + (key === 'download' ? '' : key)}>
              <Icon size={20} strokeWidth={1.9} />
            </span>
            <span>
              <strong>{t(name)}</strong>
              <small>{t(hint)}</small>
            </span>
            <ChevronRight size={16} />
          </button>
        ))}
      </div>
    </div>
  );
}
export default function Tasks({ kind, queue, covered, syncMessage, noticeText, settings, goSettings, notify }) {
  const {
    t,
    describe,
    jobs: { kindLabels, sourceLabels, stateLabels, actions, title },
  } = useI18n();
  const { engine, ready, loaded, selection, creating } = queue;

  const [sel, select] = useState(null),
    [create, add] = useState(null),
    [filter, setFilter] = useState(empty),
    [folded, fold] = useState([]),
    [expanded, reveal] = useState(false),
    [mobilePanel, setPanel] = useState(false),
    [arrived, arrive] = useState(null),
    [refreshing, setRefreshing] = useState(false);
  const mobile = useMedia('(max-width:879px)'),
    compact = useMedia('(max-width:670px)');
  const listRef = useRef(null),
    ghosts = useRef(null),
    messages = useRef(null),
    input = useRef(null),
    restore = useRef(null),
    meterButton = useRef(null);
  const loading = useDelayed(!loaded);
  const shown = loaded && !loading;
  const { jobs, paused: held } = engine,
    job = jobs.find((j) => j.id === sel);
  const area = jobs.filter((j) => kind === 'all' || j.kind === kind);
  const search = filter.query.trim().toLowerCase().replace(/^[@#]/, '');
  const pre = area.filter(
    (j) =>
      (filter.source === 'all' || filter.source === j.from) &&
      [j.channel, isScan(j) ? scanFile(j) : j.name, j.peer, j.dest, j.msg || null, kindLabels[j.kind], sourceLabels[j.from]]
        .join(' ')
        .toLowerCase()
        .includes(search),
  );
  // `group` lags behind `state` for a moment, so a row settles before it moves.
  const list = pre.filter((j) => filter.status === 'all' || filter.status === j.group);
  const counts = Object.fromEntries(
    statusKeys.map((k) => [k, k === 'all' ? pre.length : pre.filter((j) => j.state === k).length]),
  );
  const groups = statusKeys.slice(1).map((k) => [k, list.filter((j) => j.group === k)]);
  const hasCriteria = filter.query || filter.source !== 'all' || filter.status !== 'all';
  // The open mobile search already shows the query and its clear button.
  const showCriteria =
    hasCriteria && (!compact || !expanded || filter.status !== 'all' || filter.source !== 'all');
  const downloadView = kind === 'all' || kind === 'download',
    toggle = ready ? queue.toggleAll : null;
  // A row that changes groups is built anew, and so is the panel of a retried task.
  // Hand the focus over, so the keyboard keeps its place.
  const focused = document.activeElement;
  const focusedRow = focused?.closest('[data-row-id]');
  const focusedPanel = focused?.closest('.details');
  useLayoutEffect(() => {
    // A closing panel turns inert before it leaves.
    const lost = (el) => !el?.isConnected || !!el.closest('.inspector[inert]');
    if ((!focusedRow && !focusedPanel) || !lost(focused)) return;
    // The replacement of a retried task is selected right after this commit.
    if (focusedPanel && sel && !job) return;
    if (document.activeElement !== document.body && document.activeElement !== focused) return;
    const keys = document.documentElement.dataset.keys;
    const part = focused.matches('.transfer-body') ? '.transfer-body' : '.quick, .end-open';
    const action = document.querySelector('.details .detail-actions .primary');
    const next = focusedPanel
      ? lost(action)
        ? returnRow()
        : action
      : row(focusedRow.dataset.rowId)?.querySelector(part) || (keys && resting());
    next?.focus({ preventScroll: true });
    if (keys) next?.scrollIntoView({ block: 'nearest' });
  });
  const listArea = useEdges(listRef);
  useListMotion(listRef, ghosts, {
    order: groups.map(([k, rows]) => k + (folded.includes(k) ? '-' : ':') + rows.map((j) => j.id)).join('|'),
    filter: [kind, filter.query, filter.source, filter.status].join('|'),
    ready: shown,
  });

  // Each task type remembers its own filter and scroll position.
  const places = useRef(new Map());
  const seen = useRef({ kind, filter, top: 0 });
  useLayoutEffect(() => {
    const last = seen.current;
    if (last.kind !== kind) {
      places.current.set(last.kind, { filter: last.filter, top: last.top });
      const place = places.current.get(kind) || { filter: empty, top: 0 };
      if (last.filter === filter) setFilter(place.filter);
      fold([]);
      select((id) => {
        const current = jobs.find((j) => j.id === id);
        return current && (kind === 'all' || current.kind === kind) ? id : null;
      });
      const top = () => listRef.current?.scrollTo({ top: place.top, behavior: 'instant' });
      top();
      requestAnimationFrame(top);
      seen.current = { kind, filter: place.filter, top: place.top };
    } else seen.current.filter = filter;
  });

  const close = useCallback(() => select(null), []);
  const lastId = useRef(null);
  const remember = (j, el) => {
    restore.current = el;
    lastId.current = j.id;
  };
  const row = (id) => document.querySelector('[data-row-id="' + CSS.escape(id) + '"]');
  const resting = () => document.querySelector('.clear-all') || document.querySelector('.create-button');
  const returnRow = () =>
    (lastId.current && row(lastId.current)?.querySelector('.transfer-body')) ||
    (restore.current?.isConnected ? restore.current : document.querySelector('.create-button'));
  const patch = (fields) => {
    listRef.current?.scrollTo({ top: 0, behavior: 'instant' });
    setFilter((prev) => ({ ...prev, ...fields }));
    close();
    fold([]);
  };
  const closeSummary = () => setPanel(false);
  const openSummary = (e) => {
    meterButton.current = e.currentTarget;
    notify('');
    setPanel(true);
  };
  const choose = (j, el) => {
    remember(j, el);
    setPanel(false);
    notify('');
    select(j.id === sel ? null : j.id);
  };
  const changeStatus = (status) => {
    patch({ status });
    setPanel(false);
  };
  const clear = () => {
    patch(empty);
    reveal(false);
  };
  const focusSearch = () => {
    reveal(true);
    requestAnimationFrame(() => input.current?.focus());
  };
  useEffect(() => {
    const press = (e) => {
      if (
        e.defaultPrevented ||
        e.metaKey ||
        e.altKey ||
        e.ctrlKey ||
        e.target.closest('input,textarea,[contenteditable]') ||
        document.querySelector('dialog[open],[role=dialog],.choices,[role=menu]')
      )
        return;
      if (e.key === '/') {
        e.preventDefault();
        focusSearch();
      } else if (e.key === 'Escape' && expanded && !sel) reveal(false);
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, [expanded, sel]);
  useEffect(() => {
    if (!mobile) setPanel(false);
  }, [mobile]);
  useLayoutEffect(() => {
    if (!compact) reveal(false);
  }, [compact]);
  const heldHint = held && downloadView;
  const handled = useRef(null);
  useLayoutEffect(() => {
    if (!selection || handled.current === selection) return;
    handled.current = selection;
    if (selection.replaces) {
      if (lastId.current === selection.replaces) lastId.current = selection.id;
      select((id) => (id === selection.replaces ? selection.id : id));
      return;
    }
    clear();
    lastId.current = selection.id;
    if (selection.open) select(selection.id);
    if (selection.created) arrive(selection.id);
    const frame = requestAnimationFrame(() => row(selection.id)?.scrollIntoView({ block: 'nearest' }));
    return () => cancelAnimationFrame(frame);
  }, [selection]);
  useEffect(() => {
    if (!arrived) return;
    const timer = setTimeout(() => arrive(null), 2400);
    return () => clearTimeout(timer);
  }, [arrived]);
  // A retried task leaves the queue under its old id. Keep the panel until the new one is known.
  const replacing = !!sel && !!queue.waitingFor(sel);
  useEffect(() => {
    if (sel && !job && loaded && !replacing) select((current) => (current === sel ? null : current));
  }, [sel, job, loaded, replacing]);
  useEffect(() => {
    if (engine.issue) shake(messages.current);
  }, [engine.issue]);

  // A finished download normally confirms itself in its row. Speak up only when that row is
  // out of sight, and keep a failure on screen until someone deals with it.
  const reported = useRef(null);
  useEffect(() => {
    // Behind a window the row cannot be seen. Report it once the queue is in view again.
    if (!queue.events || reported.current === queue.events || covered || create) return;
    reported.current = queue.events;
    const box = listRef.current?.getBoundingClientRect();
    const hidden = queue.events.items.filter(({ id }) => {
      const r = row(id)?.getBoundingClientRect();
      return !r || !box || r.bottom < box.top + 8 || r.top > box.bottom - 8;
    });
    if (!hidden.length) return;
    const first = jobs.find((j) => j.id === hidden[0].id);
    const failure = hidden.some((e) => e.state === 'failure');
    notify({
      key: hidden.length > 1 ? 'notice.finishedMany' : failure ? 'notice.failed' : 'notice.finished',
      n: hidden.length,
      name: first ? (first.name ? title(first) : first.channel) : '',
      alert: failure,
      view: first && (() => {
        setFilter(empty);
        select(first.id);
        lastId.current = first.id;
        requestAnimationFrame(() => row(first.id)?.scrollIntoView({ block: 'nearest' }));
      }),
    });
  }, [queue.events, covered, !create]);

  async function change(j, action, quick = false) {
    if (!ready) return false;
    const keyboard = quick && document.documentElement.dataset.keys;
    // A row that leaves the filtered list takes its button along, so offer the way back in a notice.
    const ok = await queue.change(j, action, { announce: filter.status !== 'all' });
    if (!ok) return false;
    if (keyboard) {
      requestAnimationFrame(() => {
        const next = handled.current?.replaces === j.id ? handled.current.id : j.id;
        const focus = row(next)?.querySelector('.quick') || resting();
        focus?.focus({ preventScroll: true });
        focus?.scrollIntoView({ block: 'nearest' });
      });
    }
    return true;
  }
  async function submit(body) {
    if (await queue.create(body)) add(null);
  }
  async function refresh() {
    if (refreshing) return;
    setRefreshing(true);
    try {
      await queue.refresh();
    } catch {
      // The connection notice already explains an interrupted refresh.
    } finally {
      setRefreshing(false);
    }
  }
  const latest = useRef();
  latest.current = { choose, change };
  const handlers = useMemo(
    () => ({
      choose: (...args) => latest.current.choose(...args),
      change: (...args) => latest.current.change(...args),
    }),
    [],
  );
  const openNew = (prefill) => {
    if (!ready && !prefill) return;
    queue.clearProblem();
    notify('');
    add({ prefill });
  };
  const caption = {
    all: t('tasks.title'),
    download: t('tasks.downloads'),
    forward: t('tasks.forwards'),
    listen: t('kind.listen'),
  }[kind];
  const sheetStatus = syncMessage;
  const sheetBanner = sheetStatus ? (
    <div role="alert" className="sheet-message warning">
      {sheetStatus}
    </div>
  ) : noticeText ? (
    <div role="status" className="sheet-message">
      {noticeText}
    </div>
  ) : null;
  // The phone overview covers the list, so a failure started there is explained there.
  const queueError = engine.issue && (
    <div className="task-error" role="alert">
      <CircleAlert size={16} />
      <span>
        {t(engine.issue.action === 'pause_downloads' ? 'activity.pauseAll' : 'activity.resumeAll')}
        {' · '}
        {describe(engine.issue.error)}
      </span>
      <button type="button" className="link-btn" onClick={queue.retryAll} disabled={!ready}>
        {t('common.retry')}
      </button>
      <IconButton label={t('tasks.dismiss')} icon={X} onClick={() => queue.dismiss('queue')} />
    </div>
  );
  const inspected = useLinger(job, 240);
  const details = inspected ? (
    <Details
      key={inspected.id}
      {...{ job: inspected, change, held, close, mobile, ready }}
      clearError={() => queue.dismiss(inspected.id)}
      onPrefill={openNew}
      feedback=""
      proxy={() => goSettings('proxy')}
    />
  ) : null;
  const overview = downloadView ? (
    <Speed {...{ engine, toggle }} loading={!shown} />
  ) : (
    <Snapshot {...{ area, kind, choose }} />
  );
  const filters = (
    <Filters counts={counts} selected={filter.status} filter={changeStatus} loading={!shown} />
  );
  const sidebar = (
    <>
      {overview}
      {filters}
    </>
  );
  const toggleExpanded = () => {
    if (expanded) {
      reveal(false);
      input.current?.blur();
    } else focusSearch();
  };
  return (
    <main id="main" className="workspace-main">
      <div className="queue-pane">
        <header className="list-head">
          <div className="queue-title">
            <h1 tabIndex={-1} className={compact ? 'screen-only' : undefined}>
              {caption}
            </h1>
            {compact ? (
              <button
                onClick={openSummary}
                className="status-trigger title-filter"
                aria-label={t('activity.filter')}
                aria-haspopup="dialog"
              >
                {filter.status === 'all' ? t('activity.all') : stateLabels[filter.status]}
                <span>{shown ? list.length : '·'}</span>
                <ChevronDown size={15} />
              </button>
            ) : (
              <span aria-label={t('tasks.count', { n: list.length })}>{shown ? list.length : '·'}</span>
            )}
          </div>
          <div className="list-tools">
            {!compact && <SearchLine {...{ filter, patch, expanded, reveal, input }} />}
            {compact && (
              <button
                className="mini-search"
                aria-label={expanded ? t('tasks.hideSearch') : t('tasks.filters')}
                aria-expanded={expanded}
                onClick={toggleExpanded}
              >
                {expanded ? <X size={19} /> : <Search size={19} />}
              </button>
            )}
            <button
              className="btn primary create-button"
              onClick={() => openNew()}
              disabled={!ready}
              aria-label={t('tasks.new')}
            >
              <Plus size={17} strokeWidth={2.35} />
              <span>{compact ? t('tasks.shortNew') : t('tasks.new')}</span>
            </button>
          </div>
        </header>
        {compact && expanded && <SearchLine {...{ filter, patch, expanded, reveal, input }} />}
        {mobile && !compact && (
          <div className="mobile-tools">
            <button onClick={openSummary} className="status-trigger" aria-label={t('activity.filter')}>
              <SlidersHorizontal size={15} />
              {filter.status === 'all' ? t('activity.all') : stateLabels[filter.status]}
              <ChevronDown size={13} />
            </button>
            {downloadView ? (
              <Pocket engine={engine} toggle={toggle} open={openSummary} />
            ) : (
              <span className="progress-caption">{t('tasks.active', { n: counts.active })}</span>
            )}
          </div>
        )}
        <div className="queue-messages" ref={messages}>
          {showCriteria && (
            <div className="applied">
              <span>
                {[
                  filter.status !== 'all' && stateLabels[filter.status],
                  filter.source !== 'all' && sourceLabels[filter.source],
                  filter.query,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
              <button className="clear-all" onClick={clear}>
                {t('tasks.clear')}
                <X size={14} />
              </button>
            </div>
          )}
          {!mobilePanel && queueError}
          {heldHint && (
            <div className="paused-alert">
              <Pause size={15} />
              <span>{t('tasks.held')}</span>
              <button onClick={toggle} disabled={!toggle}>
                {t('activity.resume')}
              </button>
            </div>
          )}
        </div>
        <div
          className="all-batches"
          ref={listArea}
          role="region"
          aria-label={caption}
          aria-busy={!shown}
          tabIndex={0}
          onScroll={(e) => (seen.current.top = e.currentTarget.scrollTop)}
        >
          {shown &&
            groups.map(([k, rows]) => (
              <Group
                key={k}
                state={k}
                rows={rows}
                closed={folded.includes(k)}
                collapse={() =>
                  fold((prev) => (prev.includes(k) ? prev.filter((a) => a !== k) : [...prev, k]))
                }
                {...{ sel, arrived }}
                {...handlers}
                find={search}
                blocked={!ready}
                held={held}
              />
            ))}
          <div className="row-ghosts" ref={ghosts} aria-hidden="true" inert />
          {loading && <RowSkeleton rows={7} />}
          {!shown && (
            <p className="screen-only" role="status">
              {t('tasks.sync')}
            </p>
          )}
          {shown &&
            !list.length &&
            (hasCriteria ? (
              <div className="empty-state">
                <Inbox size={34} />
                <h2>{t('tasks.noMatches')}</h2>
                <p>{t('tasks.noMatchesHint')}</p>
                <button className="btn plain" onClick={clear}>
                  {t('tasks.clearAll')}
                </button>
              </div>
            ) : (
              <Starters kind={kind} open={openNew} disabled={!ready} />
            ))}
        </div>
        <footer className="queue-foot">
          <div className="queue-summary">
            <span>{shown && t('tasks.showing', { n: list.length })}</span>
            <button
              type="button"
              className="refresh"
              aria-label={t('tasks.refresh')}
              title={t('tasks.refresh')}
              aria-busy={refreshing || undefined}
              disabled={!ready && !refreshing}
              onClick={refresh}
            >
              <Spin active={refreshing} icon={RefreshCw} size={13} />
              <span>{ready ? t('tasks.synced') : t('tasks.syncing')}</span>
            </button>
          </div>
          {downloadView && (engine.history || jobs.some((j) => j.history)) && (
            <HistoryButton ready={ready} jobs={jobs} />
          )}
          {compact && downloadView && <Pocket engine={engine} toggle={toggle} open={openSummary} />}
        </footer>
      </div>
      {mobile ? (
        <>
          <Sheet
            message={sheetBanner}
            group="job-sheet"
            label={t('details.title')}
            open={!!job}
            exit={close}
            returnTo={returnRow}
          >
            {details}
          </Sheet>
          <Sheet
            group="info-sheet"
            message={(!sheetStatus && queueError) || sheetBanner}
            label={t('tasks.overview')}
            open={mobilePanel}
            exit={closeSummary}
            returnTo={job ? false : meterButton}
          >
            <div className="mobile-summary">
              <header>
                <h2>{t('tasks.overview')}</h2>
                <IconButton label={t('tasks.closeOverview')} icon={X} onClick={closeSummary} />
              </header>
              <div className="mobile-card-content" ref={edges} data-base-ui-swipe-ignore="">
                {overview}
                {filters}
              </div>
            </div>
          </Sheet>
        </>
      ) : (
        <aside className="inspect-rail" aria-label={job ? t('details.title') : t('tasks.overview')}>
          <div className="rail-inner" ref={edges} inert={!!job}>
            {sidebar}
          </div>
          {details && (
            <div className="inspector" data-shown={job ? '' : undefined} inert={!job}>
              {details}
            </div>
          )}
        </aside>
      )}
      {create && (
        <NewTask
          initial={kind}
          prefill={create.prefill}
          settings={settings}
          close={() => {
            if (!creating) {
              add(null);
              queue.clearProblem();
            }
          }}
          create={submit}
          submitting={creating}
          busy={!ready || creating}
          feedback={describe(queue.problem) || syncMessage}
          clearError={queue.clearProblem}
        />
      )}
    </main>
  );
}
