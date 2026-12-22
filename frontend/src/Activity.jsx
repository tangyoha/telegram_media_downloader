import React, { useId, useState } from 'react';
import {
  Layers3,
  Pause,
  Play,
  Activity,
  Clock3,
  CirclePause,
  CircleAlert,
  CircleCheck,
  CircleSlash,
  ArrowDown,
  ChevronRight,
  Radio,
  Forward,
} from 'lucide-react';
import { stateLabels, speed } from './jobs';
import { when } from './jobs';
const statusIcons = {
  all: Layers3,
  active: Activity,
  waiting: Clock3,
  failure: CircleAlert,
  paused: CirclePause,
  done: CircleCheck,
  stopped: CircleSlash,
};
export const statusKeys = ['all', 'active', 'waiting', 'failure', 'paused', 'done', 'stopped'];
export function Filters({ counts, selected, filter }) {
  return (
    <div className="filter-list">
      <h2>任务状态</h2>
      <nav aria-label="按状态筛选">
        {statusKeys.map((k) => {
          const Icon = statusIcons[k];
          if (k === 'stopped' && !counts[k] && selected !== k) return null;
          return (
            <button
              key={k}
              className={'filter-state ' + k}
              aria-pressed={selected === k}
              onClick={() => filter(k)}
            >
              <Icon size={16} />
              <span>{k === 'all' ? '全部状态' : stateLabels[k]}</span>
              <b>{counts[k]}</b>
            </button>
          );
        })}
      </nav>
    </div>
  );
}
// Timestamp and throughput are supplied by the same server clock, in seconds
// and MiB/s. Never bridge a missed second or fabricate a sample on the client.
export function recent(samples) {
  const unique = new Map();
  for (const row of samples) {
    if (
      Array.isArray(row) &&
      Number.isSafeInteger(row[0]) &&
      row[0] >= 0 &&
      Number.isFinite(row[1]) &&
      row[1] >= 0
    )
      unique.set(row[0], row[1]);
  }
  const sorted = [...unique].sort((a, b) => a[0] - b[0]);
  const end = sorted.at(-1)?.[0];
  return sorted.filter(([stamp]) => end - stamp < 60);
}

export function ShareLine({ history, mini = false }) {
  const key = useId().replace(/\W/g, '');
  const [focus, review] = useState(null);
  const stats = focus?.data || history;
  if (!stats.length) return mini ? null : <div className="empty-chart">等待速度采样…</div>;
  const lastIndex = stats.length - 1,
    cursor = focus?.index ?? lastIndex;
  const setIndex = (i) => review({ data: stats, index: Math.max(0, Math.min(lastIndex, i)) });
  const max = Math.max(1, ...stats.map((r) => r[1])),
    value = stats[cursor][1];
  const age = (i) => stats[lastIndex][0] - stats[i][0];
  const x = (i) => 291 - age(i) * (286 / 60),
    y = (i) => 94 - (77 * stats[i][1]) / max;
  const segments = [];
  for (let i = 0; i < stats.length; i++) {
    if (i === 0 || stats[i][0] !== stats[i - 1][0] + 1) {
      segments.push({ start: i, end: i, d: 'M' + x(i) + ' ' + y(i) });
    } else {
      const part = segments.at(-1);
      part.d += ' L' + x(i) + ' ' + y(i);
      part.end = i;
    }
  }
  const off = age(cursor);
  const at = (e) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * 300;
    setIndex(stats.reduce((best, _, i) => (Math.abs(x(i) - px) < Math.abs(x(best) - px) ? i : best), 0));
  };
  const chart = (
    <svg viewBox="0 0 300 100" preserveAspectRatio="none" fill="none" className="wave" aria-hidden="true">
      <defs>
        <linearGradient x1="0" y1="0" x2="0" y2="1" id={key}>
          <stop stopColor="currentColor" stopOpacity=".21" />
          <stop offset=".64" stopColor="currentColor" stopOpacity=".065" />
          <stop offset="1" stopColor="currentColor" stopOpacity=".006" />
        </linearGradient>
      </defs>
      {!mini &&
        [16, 42, 68, 94].map((k) => (
          <path key={k} d={'M5 ' + k + 'H292'} stroke="#d9dfe8" strokeDasharray="2 4" strokeWidth=".85" />
        ))}
      {segments.map(({ start, end, d }) =>
        start === end ? (
          <circle key={start} cx={x(start)} cy={y(start)} r={mini ? 2.5 : 2.1} fill="currentColor" />
        ) : (
          <g key={start}>
            <path d={d + ' V98H' + x(start) + 'Z'} fill={'url(#' + key + ')'} />
            <path
              d={d}
              stroke="currentColor"
              vectorEffect="non-scaling-stroke"
              strokeWidth={mini ? 1.45 : 2.15}
              strokeLinejoin="round"
              strokeLinecap="round"
            />
          </g>
        ),
      )}
      {!mini && focus && (
        <path d={'M' + x(cursor) + ' 4V96'} strokeWidth="1" stroke="currentColor" strokeDasharray="3 3" />
      )}
    </svg>
  );
  if (mini) return chart;
  return (
    <>
      <div className="speed-main">
        <strong>{value > 0 && value < 0.1 ? '<0.1' : value.toFixed(1)}</strong>
        <span>MiB/s</span>
        {focus && <em>{off ? off + ' 秒前' : '现在'}</em>}
      </div>
      <div
        className="speed-chart"
        role="slider"
        tabIndex={0}
        aria-label="查看过去一分钟的传输速度"
        aria-valuemin={0}
        aria-valuemax={lastIndex}
        aria-valuenow={cursor}
        aria-valuetext={(off ? off + ' 秒前' : '现在') + '，' + speed(value)}
        onKeyDown={(e) => {
          const i = {
            ArrowLeft: cursor - 1,
            ArrowRight: cursor + 1,
            Home: 0,
            End: lastIndex,
            ArrowUp: cursor + 1,
            ArrowDown: cursor - 1,
          }[e.key];
          if (i != null) {
            e.preventDefault();
            setIndex(i);
          }
          if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            review(null);
          }
        }}
        onPointerDown={at}
        onPointerMove={(e) => {
          if (e.pointerType !== 'touch' || e.buttons) at(e);
        }}
        onBlur={() => review(null)}
        onPointerLeave={() => review(null)}
        onPointerCancel={() => review(null)}
        onPointerUp={(e) => {
          if (e.pointerType === 'touch') review(null);
        }}
      >
        {chart}
        <span className="tip-dot" style={{ left: x(cursor) / 3 + '%', top: y(cursor) + '%' }} />
      </div>
      <div className="time-scale">
        <span>60 秒前</span>
        <span>30 秒前</span>
        <span>现在</span>
      </div>
    </>
  );
}
export function PauseQueue({ held, toggle, compact = false }) {
  const Icon = held ? Play : Pause;
  return (
    <button
      className={'pause-global' + (held ? ' can-go' : '')}
      aria-label={held ? '恢复下载队列' : '暂停下载队列'}
      disabled={!toggle}
      onClick={toggle}
    >
      <Icon size={compact ? 15 : 12} fill="currentColor" />
      {!compact && <span>{held ? '恢复下载' : '暂停下载'}</span>}
    </button>
  );
}
export function Speed({ engine, toggle }) {
  const { jobs, paused: held, samples } = engine;
  const using = jobs.filter((j) => j.kind === 'download' && j.state === 'active').length;
  return (
    <section className="speed-block" aria-label="下载概览">
      <header className="card-title">
        <h2>下载速度</h2>
        <PauseQueue {...{ held, toggle }} />
      </header>
      <ShareLine history={recent(samples)} />
      <div className="capacity">
        <ArrowDown size={14} />
        <span>{held ? '下载队列已暂停' : '正在下载'}</span>
        <b>
          {using} <small>项</small>
        </b>
      </div>
    </section>
  );
}
export function Snapshot({ area, kind, choose }) {
  const live = kind === 'listen',
    I = live ? Radio : Forward;
  const latest = area
    .filter((j) => j.last != null)
    .sort((a, b) => a.last - b.last)
    .slice(0, 3);
  return (
    <section className={'activity-card ' + kind}>
      <header className="card-title">
        <h2>
          <I size={17} />
          {live ? '监听动态' : '转发记录'}
        </h2>
      </header>
      <div className="speed-main">
        <strong>{area.reduce((n, j) => n + j.done, 0)}</strong>
        <span>条已转发</span>
      </div>
      <div className="recent">
        {latest.map((j) => (
          <button key={j.id} onClick={(e) => choose(j, e.currentTarget)}>
            <span>{j.channel}</span>
            <small>{when(j.last)}</small>
            <ChevronRight size={14} />
          </button>
        ))}
        {!latest.length && <p>还没有转发记录</p>}
      </div>
    </section>
  );
}
export function Pocket({ engine, toggle, open }) {
  const history = recent(engine.samples);
  return (
    <div className="pocket">
      <button className="pocket-rate" aria-label="查看下载概览" onClick={open}>
        <ShareLine history={history} mini />
        <ArrowDown size={14} />
        <b>{history.length ? speed(history.at(-1)[1]) : '等待采样'}</b>
      </button>
      <PauseQueue compact held={engine.paused} toggle={toggle} />
    </div>
  );
}
