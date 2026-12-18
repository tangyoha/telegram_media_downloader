import React, { useState } from 'react';
import {
  Pause,
  Play,
  Search,
  ArrowRight,
  Download,
  Forward,
  Radio,
  ChevronRight,
  Disc3,
  Film,
  FileArchive,
  FileMusic,
  File,
  Plus,
  X,
  ListFilter,
  CircleCheck,
  Inbox,
  TriangleAlert,
  Bot,
  FileCode2,
  Globe2,
} from 'lucide-react';
import { IconButton, Combo } from './Controls';
import { describe } from './api';
import { titleOf, kindName, stateName, statusText, sourceName, elapsed, when, pc, sizePair } from './jobs';
import Timeline from './Timeline';
import { Details, NewTask, jobAction } from './JobDialogs';

const icons = {
  download: Download,
  forward: Forward,
  listen: Radio,
  iso: Disc3,
  video: Film,
  archive: FileArchive,
  music: FileMusic,
};
const srcIcons = { bot: Bot, config: FileCode2, web: Globe2 };
const opts = Object.entries(sourceName).map(([value, label]) => ({
  value,
  label,
  icon: srcIcons[value] || ListFilter,
}));
const headText = { all: '全部任务', download: '下载任务', forward: '转发任务', listen: '监听转发' };
export const blankFilter = { query: '', status: 'all', source: 'all' };
function JobLine({ j, show, control, busy }) {
  const cmd = jobAction(j),
    art = j.icon || j.kind,
    Art = icons[art] || File;
  const d = j.kind === 'download',
    live = j.kind === 'listen',
    active = j.state === 'active';
  const title = d ? titleOf(j) : j.channel + ' → ' + j.dest;
  return (
    <li className={'job ' + j.state + ' ' + j.kind}>
      <button className="job-main" aria-label={'查看详情，' + title + '，' + statusText(j)} onClick={show}>
        <span className={'job-art ' + art}>
          <Art size={24} />
        </span>
        <span className="job-info">
          <strong title={title}>
            {d ? (
              titleOf(j)
            ) : (
              <>
                <span>{j.channel}</span>
                <ArrowRight size={15} />
                <span>{j.dest}</span>
              </>
            )}
          </strong>
          <span className="job-sub">
            <span>{d ? j.channel + (j.msg ? ' · #' + j.msg : '') : kindName[j.kind]}</span>
            <em>{sourceName[j.from]}</em>
          </span>
        </span>
        <span className="job-progress">
          {live ? (
            <>
              <span className="live-count">
                <Radio size={15} />
                已转发 {j.done} 条
              </span>
              <small>{j.last != null ? '最近活动 ' + when(j.last) : '等待新消息'}</small>
            </>
          ) : (
            <>
              <span className="job-numbers">
                <span>{d ? sizePair(j) : '已转发 ' + j.done + ' 条'}</span>
                {d && j.total > 0 ? <b>{Math.floor(pc(j))}%</b> : null}
              </span>
              {d && j.total > 0 ? (
                <progress className="bar" aria-label="进度" max={j.total} value={j.done} />
              ) : d ? null : (
                <small>{'跳过 ' + j.skipped + ' 条'}</small>
              )}
            </>
          )}
        </span>
        <span className="job-status">
          {active && d ? (
            <>
              <strong>{j.rate.toFixed(1)} MiB/s</strong>
              <small>{elapsed(j) === '—' ? statusText(j) : '剩余 ' + elapsed(j)}</small>
            </>
          ) : (
            <>
              <strong>
                {j.state === 'failure' ? (
                  <TriangleAlert size={15} />
                ) : j.state === 'done' ? (
                  <CircleCheck size={15} />
                ) : active && live ? (
                  <i />
                ) : null}
                {statusText(j)}
              </strong>
              {active && !live && <small>正在处理消息</small>}
              {j.state === 'failure' && <small title={describe(j.error)}>查看详情</small>}
            </>
          )}
        </span>
      </button>
      <div className="job-actions">
        {cmd && (
          <IconButton
            className={'row-action ' + cmd.action}
            icon={cmd.icon}
            size={17}
            label={cmd.label + ' · ' + title}
            disabled={busy}
            onClick={() => control(cmd.action, j)}
          />
        )}
        <IconButton className="more" icon={ChevronRight} label={'任务详情 · ' + title} onClick={show} />
      </div>
    </li>
  );
}
export default function Tasks({
  kind,
  state,
  dispatch,
  settings,
  filter,
  patch,
  changeKind,
  notify,
  busy,
  feedback,
  clearError,
}) {
  const [selected, select] = useState(null),
    [create, add] = useState(false);
  const area = state.items.filter((j) => kind === 'all' || j.kind === kind);
  const { query, status, source } = filter;
  const pre = area.filter(
    (j) =>
      (source === 'all' || source === j.from) &&
      [j.name, j.channel, j.peer, j.msg, j.dest, kindName[j.kind]]
        .join(' ')
        .toLowerCase()
        .includes(query.trim().toLowerCase().replace(/^[@#]/, '')),
  );
  const filtered = pre.filter((j) => status === 'all' || status === j.state);
  const counts = Object.fromEntries(
    Object.keys(stateName).map((t) => [
      t,
      t === 'all' ? pre.length : pre.filter((j) => j.state === t).length,
    ]),
  );
  const job = state.items.find((j) => j.id === selected);
  async function control(action, j) {
    const ok = await dispatch({ action, id: j.id, version: j.version });
    if (ok)
      notify(
        {
          retry: '已安排重试',
          remove: '已移除记录',
          stop: '已停止任务',
          pause: '已暂停任务',
          resume: '已恢复任务',
        }[action],
      );
    return ok;
  }
  return (
    <div className="tasks-view">
      <div className="main-title">
        <h1 tabIndex="-1">{headText[kind]}</h1>
        <div className="actions">
          {['all', 'download'].includes(kind) && (
            <button
              className="btn plain bulk"
              disabled={busy}
              aria-label={state.paused ? '恢复下载队列' : '暂停下载队列'}
              onClick={() => dispatch({ action: state.paused ? 'resume_downloads' : 'pause_downloads' })}
            >
              {state.paused ? <Play size={16} /> : <Pause size={16} />}
              <span>{state.paused ? '恢复下载' : '暂停下载'}</span>
            </button>
          )}
          <button
            className="btn primary add-job"
            onClick={() => {
              clearError();
              add(true);
            }}
          >
            <Plus size={19} />
            新建任务
          </button>
        </div>
      </div>
      {feedback && !create && !job && (
        <p className="form-error" role="alert">
          {feedback}
        </p>
      )}
      {state.paused && <p className="change-notice">下载队列已暂停，当前分片处理完后等待恢复。</p>}
      <Timeline samples={state.samples} />
      <div className="task-filters">
        <nav className="states" aria-label="任务状态">
          {Object.entries(stateName).map(([k, name]) => (
            <button
              key={k}
              className={status === k ? 'active' : ''}
              aria-pressed={status === k}
              onClick={() => patch({ status: k })}
            >
              {name}
              <span>{counts[k]}</span>
            </button>
          ))}
        </nav>
        <div className="filter-fields">
          <div className="search-wrap">
            <Search size={17} />
            <input
              aria-label="搜索任务"
              value={query}
              placeholder="搜索文件、频道或 ID"
              onChange={(e) => patch({ query: e.target.value })}
            />
            {query && (
              <button onClick={() => patch({ query: '' })} aria-label="清空搜索">
                <X size={15} />
              </button>
            )}
          </div>
          <Combo
            compact
            label="任务来源"
            value={source}
            options={opts}
            onChange={(source) => patch({ source })}
          />
        </div>
      </div>
      {filtered.length ? (
        <div className="job-table">
          <div className="job-header">
            <span>任务名称</span>
            <span>{kind === 'listen' ? '最近活动' : '任务进度'}</span>
            <span>{kind === 'download' || kind === 'all' ? '状态 / 速度' : '状态'}</span>
            <span>操作</span>
          </div>
          <ul className="job-list">
            {filtered.map((j) => (
              <JobLine
                key={j.id}
                j={j}
                show={() => {
                  clearError();
                  select(j.id);
                }}
                control={control}
                busy={busy}
              />
            ))}
          </ul>
        </div>
      ) : (
        <div className="empty">
          <Inbox size={44} strokeWidth={1.45} />
          <h2>{query || source !== 'all' || status !== 'all' ? '没有符合条件的任务' : '暂无任务'}</h2>
          {query || source !== 'all' || status !== 'all' ? (
            <button className="link-btn" onClick={() => patch(blankFilter)}>
              清除筛选条件
            </button>
          ) : (
            <button
              className="link-btn"
              onClick={() => {
                clearError();
                add(true);
              }}
            >
              新建任务
            </button>
          )}
        </div>
      )}
      <div className="task-end">共 {filtered.length} 个任务</div>
      {job && (
        <Details
          job={job}
          close={() => {
            select(null);
            clearError();
          }}
          {...{ control, busy, feedback }}
        />
      )}
      {create && (
        <NewTask
          {...{ settings, busy, feedback, clearError }}
          initial={kind}
          close={() => {
            add(false);
            clearError();
          }}
          create={async (body) => {
            if (await dispatch(body, true)) {
              add(false);
              patch(blankFilter);
              if (kind !== 'all' && body.kind !== kind) changeKind(body.kind);
              notify('已提交' + kindName[body.kind] + '任务');
            }
          }}
        />
      )}
    </div>
  );
}
