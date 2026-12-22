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
import {
  kindLabels,
  stateLabels,
  sourceLabels,
  actionFor,
  speed,
  title,
  status,
  pair,
  remaining,
  percent,
  deliveryLabel,
  bytes,
} from './jobs';
import { describe } from './api';
import { when, pendingVerification } from './jobs';
import { useMedia, Sheet, FileArt, Track, QuickAction, JobName } from './Parts';
import { Pocket, Speed, Snapshot, Filters, statusKeys } from './Activity';
const origins = { all: Filter, web: Globe2, bot: Bot, config: FileCog2 };
const sources = Object.entries(sourceLabels).map(([value, label]) => ({
  value,
  label,
  icon: origins[value],
}));
const empty = { query: '', source: 'all', status: 'all' };
const listenerLine = {
  active: '等待新消息',
  paused: '已暂停监听',
  waiting: '正在初始化监听',
  stopped: '监听已停止',
};
function routeLine(j) {
  if (j.kind === 'listen') return listenerLine[j.state] || status(j);
  if (j.skipped) return '已跳过 ' + j.skipped + ' 条';
  if (!j.msg) return status(j);
  return '消息 #' + j.msg + (j.end && j.end !== j.msg ? ' – #' + j.end : '');
}
function Info({ job: j }) {
  const f = j.kind === 'download';
  if (j.error)
    return (
      <>
        <span className="progress-cell fail-info">
          <span className="inline-value">
            <CircleAlert size={14} />
            {describe(j.error)}
          </span>
          <span>{f ? pair(j) : '已转发 ' + j.done + ' 条'}</span>
        </span>
        <span className="pace">
          <b>{j.actions.includes('retry') ? '可重试' : status(j)}</b>
        </span>
      </>
    );
  if (!f)
    return (
      <>
        <span className="progress-cell route-data">
          <span className="inline-value">已转发 {j.done} 条</span>
          <span>{routeLine(j)}</span>
        </span>
        <span className="pace">
          <b>{deliveryLabel(j)}</b>
          <span>{j.last != null ? when(j.last) : '暂无记录'}</span>
        </span>
      </>
    );
  if (j.state === 'done')
    return (
      <>
        <span className="progress-cell">
          <span className="inline-value done-label">
            <CheckCircle2 size={14} />
            下载完成
          </span>
          <span>{j.total > 0 ? bytes(j.total) : pair(j)}</span>
        </span>
        <span className="pace">
          <b>已完成</b>
        </span>
      </>
    );
  if (pendingVerification(j))
    return (
      <>
        <span className="progress-cell">
          <span className="inline-value">继续后核验</span>
          <span>已保留下载记录</span>
        </span>
        <span className="pace">
          <b>待核验</b>
        </span>
      </>
    );
  if (!j.total || (j.state === 'waiting' && !j.done))
    return (
      <>
        <span className="progress-cell">
          <span className="inline-value">{j.total > 0 ? bytes(j.total) : pair(j)}</span>
          {j.total > 0 && <span>等待下载</span>}
        </span>
        <span className="pace">
          <b>{j.state === 'active' ? speed(j.rate) : stateLabels[j.state]}</b>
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
        {j.state === 'active' ? (
          <>
            <b>{speed(j.rate)}</b>
            {j.rate > 0 && j.total > j.done && <span>剩余 {remaining(j).replace(/\s/g, '')}</span>}
          </>
        ) : (
          <b>{stateLabels[j.state]}</b>
        )}
      </span>
    </>
  );
}
function TaskRow({ job: j, change, blocked, selected, choose }) {
  const isFile = j.kind === 'download',
    origin = sourceLabels[j.from];
  const description = [
    status(j),
    origin,
    isFile ? j.channel + (j.msg ? ' #' + j.msg : '') : deliveryLabel(j),
    isFile ? describe(j.error) || pair(j) : '已转发 ' + j.done + ' 条',
    isFile && j.state === 'active' ? speed(j.rate) : null,
  ]
    .filter(Boolean)
    .join('，');
  return (
    <li
      data-row-id={j.id}
      className={'transfer ' + j.kind + ' ' + j.state + (selected ? ' selected' : '')}
    >
      <button
        className="transfer-body"
        aria-label={'任务详情 · ' + title(j)}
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
        <Info job={j} />
      </button>
      <div className="one-action">
        {!actionFor(j) ? (
          <button
            className="end-open"
            aria-label={'详情 · ' + title(j)}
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
  return (
    <div className={'filter-box' + (expanded ? ' entered' : '')}>
      <div className="finder">
        <Search size={16} />
        <input
          aria-label="搜索任务"
          ref={input}
          placeholder="搜索文件或频道"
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
            label="清空搜索"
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
          label="任务来源"
          options={sources}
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
  toast,
  settings,
  goSettings,
  notify,
  selection,
}) {
  const [sel, select] = useState(null),
    [create, add] = useState(false),
    [filter, setFilter] = useState(empty),
    [folded, fold] = useState([]),
    [expanded, reveal] = useState(false),
    [mobilePanel, setPanel] = useState(false);
  const mobile = useMedia('(max-width:879px)'),
    compact = useMedia('(max-width:670px)');
  const input = useRef(null),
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
    window.scrollTo({ top: 0, behavior: 'instant' });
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
      });
    }
    return true;
  }
  async function submit(body) {
    if (await dispatch(body, { create: true })) add(false);
  }
  const openNew = () => {
    if (!ready) return;
    clearError();
    notify('');
    add(true);
  };
  const caption = { all: '任务队列', download: '下载任务', forward: '转发任务', listen: '监听转发' }[
    kind
  ];
  const sheetStatus = feedback || syncMessage;
  const sheetBanner = sheetStatus ? (
    <div role="alert" className="sheet-message warning">
      {sheetStatus}
    </div>
  ) : toast ? (
    <div role="status" className="sheet-message">
      {toast.text || toast}
    </div>
  ) : null;
  const details = job ? (
    <Details
      key={job.id}
      {...{ job, change, held, close, mobile, ready, busy, clearError }}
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
                aria-label="按状态筛选"
                aria-haspopup="dialog"
              >
                {filter.status === 'all' ? '全部状态' : stateLabels[filter.status]}
                <span>{list.length}</span>
                <ChevronDown size={15} />
              </button>
            ) : (
              <span aria-label={'共 ' + list.length + ' 个任务'}>{list.length}</span>
            )}
          </div>
          <div className="list-tools">
            {!compact && <SearchLine {...{ filter, patch, expanded, reveal, input }} />}
            {compact && (
              <button
                className="mini-search"
                aria-label={expanded ? '收起搜索' : '搜索和筛选'}
                aria-expanded={expanded}
                onClick={toggleExpanded}
              >
                {expanded ? <X size={19} /> : <Search size={19} />}
              </button>
            )}
            <button
              className="btn primary create-button"
              onClick={openNew}
              disabled={!ready}
              aria-label="新建任务"
            >
              <Plus size={17} strokeWidth={2.35} />
              新建<span>任务</span>
            </button>
          </div>
        </header>
        {compact && expanded && <SearchLine {...{ filter, patch, expanded, reveal, input }} />}
        {mobile && !compact && (
          <div className="mobile-tools">
            <button onClick={openSummary} className="status-trigger" aria-label="按状态筛选">
              <SlidersHorizontal size={15} />
              {filter.status === 'all' ? '全部状态' : stateLabels[filter.status]}
              <ChevronDown size={13} />
            </button>
            {downloadView ? (
              <Pocket engine={engine} toggle={toggle} open={openSummary} />
            ) : (
              <span className="progress-caption">进行中 {counts.active} 项</span>
            )}
          </div>
        )}
        {hasCriteria && (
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
              清除筛选
              <X size={14} />
            </button>
          </div>
        )}
        {feedback && !create && !job && !mobilePanel && (
          <div className="task-error" role="alert">
            {feedback}
            <IconButton label="收起错误" icon={X} onClick={clearError} />
          </div>
        )}
        {heldHint && (
          <div className="paused-alert">
            <Pause size={15} />
            <span>下载队列已暂停，恢复队列后才会下载。</span>
            <button onClick={toggle} disabled={!toggle}>
              恢复下载
            </button>
          </div>
        )}
        <div className="all-batches">
          {compact && downloadView && (
            <div className={'mobile-tools inset-tools' + (!list.length ? ' no-rows' : '')}>
              <Pocket engine={engine} toggle={toggle} open={openSummary} />
            </div>
          )}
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
              正在同步任务…
            </p>
          )}
          {!list.length && ready && (
            <div className="empty-state">
              <Inbox size={34} />
              <h2>{hasCriteria ? '没有符合条件的任务' : '还没有任务'}</h2>
              <p>{hasCriteria ? '换个关键词或清除筛选条件。' : '可以从消息链接或频道创建任务。'}</p>
              <button className="btn plain" onClick={hasCriteria ? clear : openNew}>
                {hasCriteria ? '清除筛选条件' : '新建任务'}
              </button>
            </div>
          )}
        </div>
        <footer className="queue-foot">
          <span>已显示 {list.length} 项</span>
          <span>{ready ? '已同步' : '正在同步…'}</span>
        </footer>
      </div>
      {mobile ? (
        <>
          <Sheet
            message={sheetBanner}
            group="job-sheet"
            label="任务详情"
            open={!!job}
            exit={close}
            returnTo={returnRow}
          >
            {details}
          </Sheet>
          <Sheet
            group="info-sheet"
            message={sheetBanner}
            label="任务概览"
            open={mobilePanel}
            exit={closeSummary}
            returnTo={job ? false : meterButton}
          >
            <div className="mobile-summary">
              <header>
                <h2>任务概览</h2>
                <IconButton label="关闭概览" icon={X} onClick={closeSummary} />
              </header>
              <div className="mobile-card-content" data-base-ui-swipe-ignore="">
                {overview}
                {filters}
              </div>
            </div>
          </Sheet>
        </>
      ) : (
        <aside className="inspect-rail" aria-label={job ? '任务详情' : '任务概览'}>
          {job ? <div className="inspector">{details}</div> : <div className="rail-inner">{sidebar}</div>}
        </aside>
      )}
      {create && (
        <NewTask
          initial={kind}
          settings={settings}
          close={() => {
            if (!busy) {
              add(false);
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
