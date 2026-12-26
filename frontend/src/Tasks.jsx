import React, { useState, useEffect, useRef, useLayoutEffect } from 'react';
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
} from 'lucide-react';
import { Combo, IconButton } from './Controls';
import { NewTask } from './JobDialogs';
import Details from './Details';
import { HistoryButton } from './DownloadHistory';
import { resultCount } from './historyData';
import { actionFor, onlySkipped, pendingVerification } from './jobs';
import { useI18n } from './I18n';
import { useMedia, Sheet, FileArt, Track, QuickAction, JobName } from './Parts';
import { Pocket, Speed, Snapshot, Filters, statusKeys } from './Activity';
const origins = { all: Filter, web: Globe2, bot: Bot, config: FileCog2 };
const empty = { query: '', source: 'all', status: 'all' };
function Info({ job: j, restored }) {
  const {
    t,
    describeJob,
    jobs: { status, pair, deliveryLabel, when, bytes, speed, stateLabels, percent, remaining },
  } = useI18n();

  function routeLine(j) {
    if (j.lookingUp) return status(j);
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
                ? pair(j)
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
  if (j.state === 'done' && j.results && j.history)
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
          <b>{t('state.done')}</b>
          <span>{t('records.filtered')} · {j.results.filtered}</span>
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
          {!skipped && <span>{j.total > 0 ? bytes(j.total) : pair(j)}</span>}
        </span>
        <span className="pace">
          <b>{t('state.done')}</b>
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
          <span className="inline-value">{j.total > 0 ? bytes(j.total) : pair(j)}</span>
          {j.total > 0 && <span>{t('tasks.waiting')}</span>}
        </span>
        <span className="pace">
          <b>{j.state === 'active' ? speed(j.rate) : status(j)}</b>
        </span>
      </>
    );
  return (
    <>
      <span className="progress-cell file-meter">
        <span className="track-line">
          <Track job={j} />
          <b>{percent(j)}</b>
        </span>
        <span>{pair(j)}</span>
      </span>
      <span className="pace">
        {j.state === 'active' && !restored ? (
          <>
            <b>{speed(j.rate)}</b>
            {j.rate > 0 && j.total > j.done && <span>{t('eta.left', { time: remaining(j) })}</span>}
          </>
        ) : (
          <b>{status(j)}</b>
        )}
      </span>
    </>
  );
}
function TaskRow({ job: j, change, blocked, selected, choose }) {
  const {
    t,
    describeJob,
    jobs: { status, pair, deliveryLabel, title, sourceLabels, speed, kindLabels, progressNote },
  } = useI18n();

  const isFile = j.kind === 'download',
    note = progressNote(j),
    origin = sourceLabels[j.from];
  const description = [
    status(j),
    origin,
    isFile ? j.channel + (j.msg ? ' #' + j.msg : '') : deliveryLabel(j),
    isFile ? describeJob(j) || pair(j) : t('tasks.forwarded', { n: j.done }),
    note,
    isFile && j.state === 'active' && !note ? speed(j.rate) : null,
  ]
    .filter(Boolean)
    .join(', ');
  return (
    <li
      data-row-id={j.id}
      className={'transfer ' + j.kind + ' ' + j.state + (selected ? ' selected' : '')}
    >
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
              <JobName job={j} />
            </strong>
            <span className="byline">
              <span>{isFile ? j.channel : kindLabels[j.kind]}</span>
              {isFile && j.msg > 0 && <span>#{j.msg}</span>}
              <i aria-hidden="true" />
              <span>{origin}</span>
            </span>
          </span>
        </span>
        <Info job={j} restored={!!note} />
        {note && <span className="progress-note">{note}</span>}
      </button>
      <div className="one-action">
        {!actionFor(j) ? (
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
}
function Group({ state, rows, closed, collapse, ...props }) {
  const {
    jobs: { stateLabels },
  } = useI18n();

  if (!rows.length) return null;
  return (
    <section className={'batch ' + state} aria-label={stateLabels[state]}>
      <h2>
        <button className="fold" aria-expanded={!closed} onClick={collapse}>
          <ChevronDown size={15} className="fold-icon" />
          {stateLabels[state]}
          <span className="total">{rows.length}</span>
        </button>
      </h2>
      {!closed && (
        <ul>
          {rows.map((j) => (
            <TaskRow key={j.id} job={j} {...props} selected={props.sel === j.id} />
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
export default function Tasks({
  kind,
  engine,
  dispatch,
  busy,
  ready,
  feedback,
  clearError,
  syncMessage,
  noticeText,
  settings,
  goSettings,
  notify,
  selection,
  bot,
  botError,
}) {
  const {
    t,
    jobs: { kindLabels, sourceLabels, stateLabels },
  } = useI18n();

  const [sel, select] = useState(null),
    [create, add] = useState(null),
    [filter, setFilter] = useState(empty),
    [folded, fold] = useState([]),
    [expanded, reveal] = useState(false),
    [mobilePanel, setPanel] = useState(false);
  const mobile = useMedia('(max-width:879px)'),
    compact = useMedia('(max-width:670px)');
  const listRef = useRef(null),
    input = useRef(null),
    restore = useRef(null),
    meterButton = useRef(null);
  const { jobs, paused: held } = engine,
    job = jobs.find((j) => j.id === sel);
  const area = jobs.filter((j) => kind === 'all' || j.kind === kind);
  const search = filter.query.trim().toLowerCase().replace(/^[@#]/, '');
  const pre = area.filter(
    (j) =>
      (filter.source === 'all' || filter.source === j.from) &&
      [j.channel, j.name, j.peer, j.dest, j.msg || null, kindLabels[j.kind], sourceLabels[j.from]]
        .join(' ')
        .toLowerCase()
        .includes(search),
  );
  const list = pre.filter((j) => filter.status === 'all' || filter.status === j.state);
  const counts = Object.fromEntries(
    statusKeys.map((k) => [k, k === 'all' ? pre.length : pre.filter((j) => j.state === k).length]),
  );
  const hasCriteria = filter.query || filter.source !== 'all' || filter.status !== 'all';
  // The open mobile search already shows the query and its clear button.
  const showCriteria =
    hasCriteria && (!compact || !expanded || filter.status !== 'all' || filter.source !== 'all');
  const downloadView = kind === 'all' || kind === 'download',
    toggle = ready ? () => dispatch({ action: held ? 'resume_downloads' : 'pause_downloads' }) : null;
  const close = () => {
    clearError();
    select(null);
  };
  const remember = (j, el) => {
    restore.current = el;
    lastId.current = j.id;
  };
  const lastId = useRef(null);
  const returnRow = () =>
    (lastId.current && row(lastId.current)?.querySelector('.transfer-body')) ||
    (restore.current?.isConnected ? restore.current : document.querySelector('.create-button'));
  const patch = (fields) => {
    listRef.current?.scrollTo({ top: 0, behavior: 'instant' });
    setFilter((prev) => ({ ...prev, ...fields }));
    close();
    fold([]);
  };
  const closeSummary = () => {
    setPanel(false);
    clearError();
  };
  const openSummary = (e) => {
    clearError();
    meterButton.current = e.currentTarget;
    notify('');
    setPanel(true);
  };
  const choose = (j, el) => {
    if (busy) return;
    clearError();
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
  const row = (id) => document.querySelector('[data-row-id="' + CSS.escape(id) + '"]');
  useLayoutEffect(() => {
    if (!selection || handled.current === selection) return;
    handled.current = selection;
    clear();
    lastId.current = selection.id;
    if (selection.open) select(selection.id);
    const frame = requestAnimationFrame(
      () => selection.id && row(selection.id)?.scrollIntoView({ block: 'nearest' }),
    );
    return () => cancelAnimationFrame(frame);
  }, [selection]);
  useEffect(() => {
    if (sel && !job) select((current) => (current === sel ? null : current));
  }, [sel, job]);
  async function change(j, action, quick = false) {
    if (!ready) return false;
    const keyboard = quick && document.documentElement.dataset.keys;
    const ok = await dispatch({ action, id: j.id, version: j.version }, { quick });
    if (!ok) return false;
    fold([]);
    if (keyboard) {
      requestAnimationFrame(() => {
        const focus =
          row(j.id)?.querySelector('.quick') ||
          document.querySelector('.clear-all') ||
          document.querySelector('.create-button');
        focus?.focus({ preventScroll: true });
        focus?.scrollIntoView({ block: 'nearest' });
      });
    }
    return true;
  }
  async function submit(body) {
    if (await dispatch(body, { create: true })) add(null);
  }
  const openNew = (prefill) => {
    if (!ready && !prefill) return;
    clearError();
    notify('');
    add({ prefill });
  };
  const caption = {
    all: t('tasks.title'),
    download: t('tasks.downloads'),
    forward: t('tasks.forwards'),
    listen: t('kind.listen'),
  }[kind];
  const sheetStatus = feedback || syncMessage;
  const sheetBanner = sheetStatus ? (
    <div role="alert" className="sheet-message warning">
      {sheetStatus}
    </div>
  ) : noticeText ? (
    <div role="status" className="sheet-message">
      {noticeText}
    </div>
  ) : null;
  const details = job ? (
    <Details
      key={job.id}
      {...{ job, change, held, close, mobile, ready, busy, clearError }}
      onPrefill={openNew}
      feedback={feedback || (mobile && syncMessage)}
      proxy={() => {
        close();
        goSettings('proxy');
      }}
    />
  ) : null;
  const overview = downloadView ? (
    <Speed {...{ engine, toggle }} />
  ) : (
    <Snapshot {...{ area, kind, choose }} />
  );
  const filters = <Filters counts={counts} selected={filter.status} filter={changeStatus} />;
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
                <span>{list.length}</span>
                <ChevronDown size={15} />
              </button>
            ) : (
              <span aria-label={t('tasks.count', { n: list.length })}>{list.length}</span>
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
        <div className="queue-messages">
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
          {feedback && !create && !job && !mobilePanel && (
            <div className="task-error" role="alert">
              {feedback}
              <IconButton label={t('tasks.dismiss')} icon={X} onClick={clearError} />
            </div>
          )}
          {bot && (
            <div className="paused-alert" role="status">
              <CircleAlert size={15} />
              <span>{bot === 'failed' ? t('bot.failed', { reason: botError }) : t('bot.connecting')}</span>
              <button onClick={() => goSettings(bot === 'failed' ? 'bot' : 'proxy')}>
                {t(bot === 'failed' ? 'bot.settings' : 'details.proxy')}
              </button>
            </div>
          )}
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
        <div className="all-batches" ref={listRef} role="region" aria-label={caption} tabIndex={0}>
          {statusKeys.slice(1).map((k) => (
            <Group
              key={k}
              state={k}
              rows={list.filter((j) => j.state === k)}
              closed={folded.includes(k)}
              collapse={() =>
                fold((prev) => (prev.includes(k) ? prev.filter((a) => a !== k) : [...prev, k]))
              }
              {...{ choose, change, sel }}
              blocked={!ready}
            />
          ))}
          {!list.length && !ready && (
            <p className="queue-sync" role="status">
              {t('tasks.sync')}
            </p>
          )}
          {!list.length && ready && (
            <div className="empty-state">
              <Inbox size={34} />
              <h2>{hasCriteria ? t('tasks.noMatches') : t('tasks.empty')}</h2>
              <p>{hasCriteria ? t('tasks.noMatchesHint') : t('tasks.emptyHint')}</p>
              <button className="btn plain" onClick={hasCriteria ? clear : () => openNew()}>
                {hasCriteria ? t('tasks.clearAll') : t('tasks.new')}
              </button>
            </div>
          )}
        </div>
        <footer className="queue-foot">
          <div className="queue-summary">
            <span>{t('tasks.showing', { n: list.length })}</span>
            <span>{ready ? t('tasks.synced') : t('tasks.syncing')}</span>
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
            message={sheetBanner}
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
              <div className="mobile-card-content" data-base-ui-swipe-ignore="">
                {overview}
                {filters}
              </div>
            </div>
          </Sheet>
        </>
      ) : (
        <aside className="inspect-rail" aria-label={job ? t('details.title') : t('tasks.overview')}>
          {job ? (
            <div className="inspector">{details}</div>
          ) : (
            <div className="rail-inner">{sidebar}</div>
          )}
        </aside>
      )}
      {create && (
        <NewTask
          initial={kind}
          prefill={create.prefill}
          settings={settings}
          close={() => {
            if (!busy) {
              add(null);
              clearError();
            }
          }}
          create={submit}
          submitting={busy}
          busy={!ready}
          feedback={feedback || syncMessage}
          clearError={clearError}
        />
      )}
    </main>
  );
}
