import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  Check,
  ChevronRight,
  Download,
  ExternalLink,
  FileDown,
  Filter,
  History,
  RefreshCw,
  SlidersHorizontal,
  Trash2,
  X,
} from 'lucide-react';
import { Combo, Confirm, ErrorLine, IconButton, Modal } from './Controls';
import { FileArt } from './Parts';
import { FilterDialog, summary } from './DownloadFilter';
import { useI18n } from './I18n';
import { requestKey } from './api';
import { useEdges } from './motion';
import { Spin } from './Waiting';
import {
  exportHistory,
  formatSize,
  formatTime,
  resultCount,
  reasonLabel,
  request,
  statuses,
  useHistory,
  useHistoryPage,
  useTopicBreakdown,
} from './historyData';
import {
  resultIcons,
  TopicColors,
  TopicFilter,
  TopicLabel,
  TopicMetadata,
  TopicSummary,
  TopicTabs,
} from './TopicResults';
import { ArchiveBrowser } from './ArchiveBrowser';
import { HistorySearch, Pages, RefreshFailed, Unavailable } from './HistoryControls';
import './downloadHistory.css';

const MAX_RETRIES = 20;

export function PendingRetry({ job, past }) {
  const { t } = useI18n();
  if (!job.pendingRetry) return null;
  const key = past
    ? 'records.pendingHistory'
    : job.error
      ? 'records.pendingRetry'
      : 'records.pendingRetryNote';
  return <p className="rec-deferred">{t(key, { n: job.pendingRetry })}</p>;
}

export function DownloadResults({ job, onPrefill, past }) {
  const { t, locale } = useI18n();
  const [list, show] = useState(null);
  const topics = useTopicBreakdown(job);
  const [browsing, browse] = useState(false);
  const open = (status, topic = 'all') => show({ status, topic });
  const [editing, edit] = useState(false);
  const one = job.range === 'one';
  const filter = job.filter || '';
  const filterButton = onPrefill && job.peer && (!one || job.msg) && (
    <button className="edit-task-filter" aria-haspopup="dialog" onClick={() => edit(true)}>
      <SlidersHorizontal size={16} />
      <span>{t('records.filter')}</span>
      <small>{t(filter ? 'records.on' : 'records.off')}</small>
      <ChevronRight size={16} />
    </button>
  );
  return (
    <TopicColors key={job.history || job.id} history={job.history} groups={topics.data?.topics}>
      <section className={'rec-index' + (job.forum ? ' tr-compact' : '')} aria-label={t('records.results')}>
        <div className="rec-caption">
          <h3>{t('records.results')}</h3>
          <span>{t('records.processed', { n: resultCount(job.results).toLocaleString(locale) })}</span>
        </div>
        <PendingRetry job={job} past={past} />
        {statuses.map((k) => {
          const Icon = resultIcons[k];
          return (
            <button
              key={k}
              className="rec-link"
              data-result={k}
              aria-haspopup="dialog"
              onClick={() => open(k)}
            >
              <Icon size={17} />
              <span>{t('records.' + k)}</span>
              <b>{resultCount(job.results, k).toLocaleString(locale)}</b>
              <ChevronRight size={16} />
            </button>
          );
        })}
      </section>
      {job.forum ? (
        <TopicSummary job={job} topics={topics} open={open} browse={() => browse(true)}>
          {filterButton}
        </TopicSummary>
      ) : (
        filterButton
      )}
      {past && filter && (
        <p className="rec-rule">{summary(filter, t, { forum: job.forum, catalog: topics.data?.topics })}</p>
      )}
      {browsing && job.forum && !job.hideFileName && <ArchiveBrowser job={job} close={() => browse(false)} />}
      {editing && (
        <FilterDialog
          value={filter}
          peer={job.peer}
          forum={job.forum}
          close={() => edit(false)}
          applyLabel={t('records.useNew')}
          apply={(expr, topicSource) => {
            edit(false);
            onPrefill({
              peer: job.peer,
              archive: job.archive,
              range: one ? 'one' : 'channel',
              filter: expr,
              topicSource,
              msg: one ? job.msg : undefined,
            });
          }}
        />
      )}
      {list && (
        <ResultList
          key={String(!!job.hideFileName)}
          job={job}
          initial={list}
          topics={topics}
          close={() => show(null)}
        />
      )}
    </TopicColors>
  );
}

export function HistoryButton({ ready, jobs }) {
  const { t } = useI18n();
  const [open, show] = useState(false);
  return (
    <>
      <button
        className="rec-history"
        aria-haspopup="dialog"
        title={t('records.history')}
        aria-label={t('records.history')}
        onClick={() => show(true)}
        disabled={!ready}
      >
        <History size={17} />
        <span>{t('records.history')}</span>
      </button>
      {open && <HistoryList close={() => show(false)} jobs={jobs} />}
    </>
  );
}

function HistoryList({ close, jobs }) {
  const {
    t,
    describe,
    locale,
    jobs: { sourceLabels },
  } = useI18n();
  const [selected, select] = useState(null);
  const [confirm, ask] = useState(null);
  const [busy, wait] = useState(false);
  const [issue, report] = useState('');
  const limit = 8;
  const { data, rows, total, offset, setOffset, error, reload, loading } = useHistoryPage('list', {}, limit);
  const anchor = useRef(null);
  const heading = useRef(null);
  const detail = selected && jobs.find((j) => j.history === selected.history);
  useLayoutEffect(() => {
    if (selected) heading.current?.focus();
    else if (anchor.current?.isConnected) anchor.current.focus({ preventScroll: true });
  }, [selected]);
  async function clear() {
    wait(true);
    report('');
    try {
      await request('clear', { history: confirm.history });
      ask(null);
      reload();
    } catch (e) {
      report(e.message);
    } finally {
      wait(false);
    }
  }
  return (
    <Modal
      title={t('records.history')}
      kind="rec-archive"
      back={!!selected}
      onClose={() => (selected ? select(null) : close())}
      actions={
        selected ? (
          <button className="btn plain" onClick={() => select(null)}>
            {t('common.back')}
          </button>
        ) : (
          <>
            <Pages {...{ offset, limit, total }} jump={setOffset} disabled={loading} />
            <RefreshButton loading={loading} onClick={reload} />
          </>
        )
      }
    >
      <div hidden={!!selected}>
        <p className="rec-retention">{t('records.retention')}</p>
        {!rows.length && <Unavailable error={error} retry={reload} empty={data && t('records.noHistory')} lines={3} />}
        {rows.length > 0 && <RefreshFailed error={error} retry={reload} />}
        {rows.map((r) => (
          <div key={r.history} className="rec-history-row">
            <button
              onClick={(e) => {
                anchor.current = e.currentTarget;
                select(r);
              }}
            >
              <span>
                <strong>
                  {r.channel || r.peer}
                  {r.msg && r.range === 'one' ? ' #' + r.msg : ''}
                </strong>
                <small>
                  {formatTime(r.created, locale)} · {sourceLabels[r.source]}
                  {r.pendingRetry > 0 && ' · ' + t('records.pendingRetry', { n: r.pendingRetry })}
                </small>
              </span>
              <span>{t('records.processed', { n: resultCount(r.results).toLocaleString(locale) })}</span>
              <ChevronRight size={16} />
            </button>
            <IconButton
              label={t('records.clear')}
              icon={Trash2}
              size={16}
              onClick={() => {
                report('');
                ask(r);
              }}
            />
          </div>
        ))}
      </div>
      {selected && (
        <div className="rec-past">
          <h3 ref={heading} tabIndex={-1}>
            {selected.channel || selected.peer}
          </h3>
          <small>{formatTime(selected.created, locale)}</small>
          <DownloadResults job={detail || selected} past />
        </div>
      )}
      {confirm && (
        <Confirm
          title={t('records.clear')}
          label={t('common.remove')}
          danger
          icon={Trash2}
          close={() => !busy && ask(null)}
          confirm={clear}
          busy={busy}
        >
          <p>
            {confirm.channel || confirm.peer} · {formatTime(confirm.created, locale)}
          </p>
          <p>{t('records.confirmClear')}</p>
          <ErrorLine>{describe(issue)}</ErrorLine>
        </Confirm>
      )}
    </Modal>
  );
}

function RefreshButton({ loading, onClick, disabled }) {
  const { t } = useI18n();
  return (
    <button
      type="button"
      className="icon-btn"
      aria-label={t('records.refresh')}
      title={t('records.refresh')}
      aria-busy={loading || undefined}
      disabled={disabled}
      onClick={() => !loading && onClick()}
    >
      <Spin active={loading} icon={RefreshCw} size={19} />
    </button>
  );
}

function CheckRow({ label, checked, partial, disabled, toggle }) {
  const input = useRef(null);
  useLayoutEffect(() => {
    input.current.indeterminate = !!partial;
  }, [partial]);
  return (
    <label className="rec-box">
      <input
        type="checkbox"
        aria-label={label}
        checked={checked}
        disabled={disabled}
        ref={input}
        onChange={(e) => toggle(e.target.checked)}
      />
    </label>
  );
}

function Reason({ row, showStatus, topics }) {
  const { t } = useI18n();
  return (
    <span className="rec-reason">
      {showStatus ? (
        <b className={'tr-status tr-' + row.status}>{t('records.' + row.status)}</b>
      ) : (
        <b>{reasonLabel(row.reason, t)}</b>
      )}
      {row.detail && (
        <span>
          <em>{t('records.rule')}</em>
          {summary(row.detail, t, topics)}
        </span>
      )}
    </span>
  );
}

function Original({ job, row, topics }) {
  const { t, locale } = useI18n();
  const { data, error, reload } = useHistory('message', { history: job.history, id: row.id });
  const heading = useRef(null);
  useLayoutEffect(() => {
    heading.current?.focus();
  }, []);
  return (
    <div className="rec-original">
      <div className="rec-file">
        <FileArt job={{ kind: 'download', name: row.name || '' }} />
        <div>
          <b tabIndex={-1} ref={heading}>
            {row.name || t('tasks.message', { id: row.id })}
          </b>
          <small>
            {formatSize(row.bytes, locale)} · {formatTime(row.date, locale)}
          </small>
        </div>
      </div>
      {job.forum && <TopicMetadata row={row} hidden={job.hideFileName} />}
      {data ? <p>{data.text || t('records.noText')}</p> : <Unavailable error={error} retry={reload} />}
      <Reason row={row} topics={topics} />
      {typeof data?.link === 'string' && /^https:\/\/t\.me\//i.test(data.link) && (
        <a href={data.link} target="_blank" rel="noopener noreferrer" className="link-btn">
          <ExternalLink size={16} />
          {t('records.open')}
        </a>
      )}
    </div>
  );
}

function ResultList({ job, initial, topics, close }) {
  const { t, locale, describe } = useI18n();
  const history = job.history;
  const [criteria, setCriteria] = useState({ ...initial, query: '', reason: '' });
  const { status, topic, query, reason } = criteria;
  const groups = topics.data?.topics || [];
  const catalog = { forum: job.forum, catalog: groups };
  const [limit] = useState(() => (innerWidth < 790 ? (innerHeight < 700 ? 3 : 5) : 6));
  const [selected, pick] = useState(new Map());
  const [queued, added] = useState(new Set());
  const [peek, show] = useState(null);
  const [feedback, say] = useState('');
  const [confirm, ask] = useState(null);
  const [busy, wait] = useState(false);
  const [problem, warn] = useState('');
  const [exporting, setExporting] = useState(false);
  const exportController = useRef(null);
  const focus = useRef(null);
  const scroll = useRef(null);
  const area = useEdges(scroll);
  const params = {
    history,
    status,
    reason,
    query: query.trim(),
    ...(topic !== 'all' ? { topic: Number(topic) } : {}),
  };
  const { data, rows: items, total, offset, setOffset, loading, error, reload } = useHistoryPage('page', params, limit);
  const rows = job.hideFileName ? items.map((row) => ({ ...row, name: '', path: '' })) : items;
  const filter = status === 'filtered';
  const selectable = filter || status === 'failed';
  const results =
    data?.results || (topic === 'all' ? job.results : groups.find((g) => g.id === Number(topic))?.results);
  const count = resultCount(results, status);
  const label = t(status === 'all' ? 'topicDetails.messages' : 'records.' + status);
  const retryText = (row) => t((row.status || status) === 'filtered' ? 'records.download' : 'common.retry');
  const canRetry = (row) => selectable || (status === 'all' && ['filtered', 'failed'].includes(row.status));
  const eligible = rows.filter((r) => !queued.has(r.id));
  const marked = eligible.filter((r) => selected.has(r.id));
  const reasons = Object.entries(data?.reasons || {}).map(([value, count]) => ({
    value,
    label: reasonLabel(value, t) + ' · ' + count.toLocaleString(locale),
  }));
  if (reason && !reasons.some((item) => item.value === reason))
    reasons.push({ value: reason, label: reasonLabel(reason, t) });
  const choices = [{ value: '', label: t('records.allReasons') }, ...reasons];
  useEffect(() => () => exportController.current?.abort(), []);
  useLayoutEffect(() => {
    if (!peek && focus.current?.isConnected) focus.current.focus({ preventScroll: true });
  }, [peek]);

  function jump(value) {
    say('');
    setOffset(value);
    scroll.current?.scrollTo({ top: 0, behavior: 'instant' });
  }
  function changeCriteria(patch) {
    const next = { ...criteria, ...patch };
    if (next.status !== status || next.topic !== topic) next.reason = '';
    else if (next.query === query && next.reason === reason) return;
    exportController.current?.abort();
    jump(0);
    setCriteria(next);
    pick(new Map());
  }
  function toggle(items, on) {
    const next = new Map(selected);
    for (const row of items) {
      if (on) next.set(row.id, row);
      else next.delete(row.id);
    }
    if (next.size > MAX_RETRIES) {
      say(t('records.max', { n: MAX_RETRIES }));
      return;
    }
    pick(next);
    say('');
  }
  function review(items) {
    warn('');
    ask({ items, key: requestKey() });
  }
  async function enqueue() {
    if (!confirm || busy) return;
    wait(true);
    warn('');
    const ids = confirm.items.map((r) => r.id);
    try {
      const result = await request('retry', { history, ids, key: confirm.key, confirm: true });
      if (!Array.isArray(result.ids) || !Array.isArray(result.failed)) throw new Error('request_failed');
      const accepted = confirm.items.filter((r) => !result.failed.includes(r.id));
      added(new Set([...queued, ...accepted.map((r) => r.id)]));
      toggle(accepted, false);
      ask(null);
      show(null);
      say(
        result.failed.length
          ? t('records.partial', {
              n: accepted.length,
              ids: result.failed.map((id) => '#' + id).join(', '),
            })
          : t('records.added', { n: accepted.length }),
      );
    } catch (e) {
      warn(e.message);
    } finally {
      wait(false);
    }
  }
  async function downloadCSV() {
    const controller = new AbortController();
    exportController.current = controller;
    setExporting(true);
    say('');
    try {
      await exportHistory({
        params,
        selected: [...selected.values()],
        total,
        channel: job.channel || job.peer,
        forum: job.forum,
        hideFileName: job.hideFileName,
        t,
        locale,
        signal: controller.signal,
      });
    } catch (e) {
      if (!controller.signal.aborted) say(describe(e.message));
    } finally {
      setExporting(false);
    }
  }
  function view(row, trigger) {
    focus.current = trigger;
    show(row);
  }
  const title = (
    <>
      {peek ? t('records.original') : label}
      <span className="rec-total">{peek ? '#' + peek.id : count.toLocaleString(locale)}</span>
      <span className="rec-owner">{job.channel || job.peer}</span>
    </>
  );
  const actions = peek ? (
    <>
      <button className="btn plain" onClick={() => show(null)}>
        {t('common.back')}
      </button>
      {canRetry(peek) && (
        <button className="btn primary" disabled={queued.has(peek.id)} onClick={() => review([peek])}>
          {queued.has(peek.id) ? t('records.queued') : retryText(peek)}
        </button>
      )}
    </>
  ) : (
    <>
      <Pages offset={offset} limit={limit} total={total} jump={jump} disabled={loading || exporting} />
      {selectable ? (
        <div className="rec-multi">
          {!!selected.size && (
            <button
              className="rec-reset"
              aria-label={t('records.unselect')}
              title={t('records.unselect')}
              onClick={() => pick(new Map())}
            >
              {selected.size}
              <X size={14} />
            </button>
          )}
          <button
            className="btn primary"
            disabled={!selected.size || loading || !!error}
            onClick={() => review([...selected.values()])}
          >
            <Download size={16} />
            {filter ? t('records.selected') : t('common.retry')}
          </button>
        </div>
      ) : (
        <button className="btn plain" onClick={close}>
          {t('common.close')}
        </button>
      )}
    </>
  );

  return (
    <Modal
      kind={'result-list' + (job.forum ? ' tr-dialog' : '')}
      title={title}
      back={!!peek}
      onClose={() => (peek ? show(null) : close())}
      actions={actions}
    >
      <div className="rec-body" hidden={!!peek}>
        {job.forum && (
          <TopicTabs status={status} results={results} change={(status) => changeCriteria({ status })} />
        )}
        <div className="rec-tools">
          <HistorySearch label={t('records.search')} query={query} change={(query) => changeCriteria({ query })} />
          {job.forum && (
            <TopicFilter topic={topic} groups={groups} change={(topic) => changeCriteria({ topic })} />
          )}
          {selectable && (
            <Combo
              icon={Filter}
              label={t('records.reason')}
              options={choices}
              value={reason}
              onChange={(reason) => changeCriteria({ reason })}
              compact
            />
          )}
          <RefreshButton
            loading={loading}
            disabled={exporting}
            onClick={() => {
              pick(new Map());
              reload();
              if (job.forum) topics.reload();
            }}
          />
          <button
            className="btn plain rec-export"
            title={t('records.export')}
            aria-label={t('records.export')}
            onClick={downloadCSV}
            disabled={exporting || !total}
          >
            <FileDown size={16} />
            <span>{t('records.export')}</span>
          </button>
        </div>
        <div className={'rec-table' + (selectable ? ' selectable' : '')} role="table" aria-label={label}>
          <div role="row" className="rec-head">
            {selectable && (
              <div role="columnheader">
                <CheckRow
                  label={t('records.allPage')}
                  checked={!!eligible.length && marked.length === eligible.length}
                  partial={!!marked.length && marked.length < eligible.length}
                  disabled={!eligible.length}
                  toggle={(on) => toggle(eligible, on)}
                />
              </div>
            )}
            <div role="columnheader">
              {t('records.file')}
              <span className="rec-mobile"> · {total}</span>
            </div>
            <div role="columnheader" className="rec-wide">
              {t('records.size')}
            </div>
            <div role="columnheader" className="rec-wide">
              {t(status === 'all' ? 'topicDetails.status' : 'records.reason')}
            </div>
            <div role="columnheader" className="rec-op">
              {t('records.actions')}
            </div>
          </div>
          <div role="rowgroup" ref={area} className="rec-rows" tabIndex={rows.length ? 0 : -1}>
            {rows.map((row) => {
              const seen = queued.has(row.id);
              const open = (e) => view(row, e.currentTarget);
              const name = row.name || t('tasks.message', { id: row.id });
              const size = formatSize(row.bytes, locale);
              return (
                <div
                  key={row.id}
                  role="row"
                  className={'rec-row' + (selected.has(row.id) ? ' is-picked' : '')}
                >
                  {selectable && (
                    <div role="cell">
                      <CheckRow
                        label={t('records.select', { id: row.id })}
                        checked={selected.has(row.id)}
                        disabled={seen}
                        toggle={(on) => toggle([row], on)}
                      />
                    </div>
                  )}
                  <div role="cell" className="rec-file">
                    <FileArt job={{ name, kind: 'download' }} />
                    <button onClick={open} title={name}>
                      <strong>{name}</strong>
                      <small>
                        #{row.id}
                        <span className="rec-wide"> · {formatTime(row.date, locale)}</span>
                        <span className="rec-mobile"> · {size}</span>
                        {job.forum && <TopicLabel row={row} />}
                      </small>
                    </button>
                  </div>
                  <div className="rec-wide" role="cell">
                    {size}
                  </div>
                  <div role="cell" className="rec-why">
                    <Reason row={row} showStatus={status === 'all'} topics={catalog} />
                  </div>
                  <div className="rec-op" role="cell">
                    <button onClick={open} aria-label={t('records.view') + ' #' + row.id}>
                      {t('records.view')}
                    </button>
                    {canRetry(row) && (
                      <button
                        disabled={seen}
                        onClick={() => review([row])}
                        aria-label={(seen ? t('records.queued') : retryText(row)) + ' #' + row.id}
                      >
                        {seen ? <Check size={16} /> : <Download size={16} />}
                        {seen ? t('records.queued') : retryText(row)}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
        {rows.length > 0 && <RefreshFailed error={error} retry={reload} />}
        {!rows.length && (
          <Unavailable error={error} retry={reload} empty={data && t('common.noMatches')} lines={limit}>
            {(query || reason || topic !== 'all') && (
              <button
                className="link-btn"
                onClick={() => changeCriteria({ topic: 'all', query: '', reason: '' })}
              >
                {t('tasks.clear')}
              </button>
            )}
          </Unavailable>
        )}
        <div className="rec-note" role="status">
          {exporting
            ? t('records.exporting')
            : feedback || (selected.size ? t('records.picked', { n: selected.size }) : t('records.onDemand'))}
        </div>
      </div>
      {peek && <Original row={peek} job={job} topics={catalog} />}
      {confirm && (
        <Confirm
          title={t(
            filter || confirm.items.some((r) => r.status === 'filtered')
              ? 'records.override'
              : 'records.retry',
          )}
          close={() => !busy && ask(null)}
          label={t('common.confirm')}
          confirm={enqueue}
          busy={busy}
        >
          <p>
            {confirm.items.length === 1
              ? confirm.items[0].name || '#' + confirm.items[0].id
              : t('records.picked', { n: confirm.items.length })}
          </p>
          <p>{t('records.confirm')}</p>
          <ErrorLine>{describe(problem)}</ErrorLine>
        </Confirm>
      )}
    </Modal>
  );
}
