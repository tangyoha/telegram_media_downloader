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
import { openTotal } from './jobs';
import { useI18n } from './I18n';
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
export function Filters({ counts, selected, filter, loading }) {
  const {
    t,
    jobs: { stateLabels },
  } = useI18n();

  return (
    <div className="filter-list">
      <h2>{t('activity.status')}</h2>
      <nav aria-label={t('activity.filter')}>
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
              <span>{k === 'all' ? t('activity.all') : stateLabels[k]}</span>
              {loading ? <i className="bone thin" /> : <b>{counts[k]}</b>}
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
  const {
    t,
    jobs: { rate, speed },
  } = useI18n();

  const key = useId().replace(/\W/g, '');
  const [focus, review] = useState(null);
  const stats = focus?.data || history;
  if (!stats.length) return mini ? null : <div className="empty-chart">{t('activity.wait')}</div>;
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
        <strong>{rate(value)}</strong>
        <span>MiB/s</span>
        {focus && <em>{off ? t('time.seconds', { n: off }) : t('time.now')}</em>}
      </div>
      <div
        className="speed-chart"
        role="slider"
        tabIndex={0}
        aria-label={t('activity.speed')}
        aria-valuemin={0}
        aria-valuemax={lastIndex}
        aria-valuenow={cursor}
        aria-valuetext={t('activity.point', {
          time: off ? t('time.seconds', { n: off }) : t('time.now'),
          rate: speed(value),
        })}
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
        <span>{t('time.seconds', { n: 60 })}</span>
        <span>{t('time.seconds', { n: 30 })}</span>
        <span>{t('time.now')}</span>
      </div>
    </>
  );
}
export function PauseQueue({ held, toggle, failed, compact = false }) {
  const { t } = useI18n();

  const Icon = held ? Play : Pause;
  return (
    <button
      className={'pause-global' + (held ? ' can-go' : '') + (failed ? ' failed' : '')}
      aria-label={held ? t('activity.resumeAll') : t('activity.pauseAll')}
      disabled={!toggle}
      onClick={toggle}
    >
      <Icon size={compact ? 15 : 12} fill="currentColor" />
      {!compact && <span>{held ? t('activity.resume') : t('activity.pause')}</span>}
    </button>
  );
}
// Bytes still ahead across every download whose whole size is known. A channel still being read has none.
function Outlook({ jobs, held }) {
  const {
    t,
    jobs: { duration, bytes },
  } = useI18n();
  const queue = jobs.filter(
    (j) => j.kind === 'download' && ['active', 'waiting'].includes(j.state) && j.total > 0 && !openTotal(j),
  );
  if (!queue.length) return null;
  const total = queue.reduce((n, j) => n + j.total, 0);
  const done = queue.reduce((n, j) => n + j.done, 0);
  const rate = queue.reduce((n, j) => n + (j.steady || j.rate || 0), 0);
  const left = (total - done) / rate;
  return (
    <div className="outlook">
      <span>
        <b>{t('activity.queue')}</b>
        <span>
          {!held && rate > 0
            ? t('eta.left', { time: duration(left > 90 ? Math.round(left / 30) * 30 : left) })
            : bytes(total - done)}
        </span>
      </span>
      <span className={'bar-track ' + (held ? 'paused' : 'active')} aria-hidden="true">
        <span style={{ '--p': Math.min(0.999, done / total) }} />
      </span>
    </div>
  );
}
export function Speed({ engine, toggle, loading }) {
  const { t } = useI18n();

  const { jobs, paused: held, samples } = engine;
  const using = jobs.filter((j) => j.kind === 'download' && j.state === 'active').length;
  return (
    <section className="speed-block" aria-label={t('activity.overview')}>
      <header className="card-title">
        <h2>{t('activity.rate')}</h2>
        <PauseQueue {...{ held, toggle }} failed={!!engine.issue} />
      </header>
      {loading ? (
        <div className="speed-bones" aria-hidden="true">
          <i className="bone" />
          <i className="bone" />
        </div>
      ) : (
        <ShareLine history={recent(samples)} />
      )}
      {!loading && <Outlook jobs={jobs} held={held} />}
      <div className="capacity">
        <ArrowDown size={14} />
        <span>{held ? t('activity.held') : t('activity.running')}</span>
        {loading ? <i className="bone thin" /> : <b>{using}</b>}
      </div>
    </section>
  );
}
export function Snapshot({ area, kind, choose }) {
  const {
    t,
    jobs: { when },
  } = useI18n();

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
          {live ? t('activity.live') : t('activity.history')}
        </h2>
      </header>
      <div className="speed-main">
        <strong>{area.reduce((n, j) => n + j.done, 0)}</strong>
        <span>{t('activity.forwarded')}</span>
      </div>
      <div className="recent">
        {latest.map((j) => (
          <button key={j.id} onClick={(e) => choose(j, e.currentTarget)}>
            <span>{j.channel}</span>
            <small>{when(j.last)}</small>
            <ChevronRight size={14} />
          </button>
        ))}
        {!latest.length && <p>{t('activity.none')}</p>}
      </div>
    </section>
  );
}
export function Pocket({ engine, toggle, open }) {
  const {
    t,
    jobs: { speed },
  } = useI18n();

  const history = recent(engine.samples);
  return (
    <div className="pocket">
      <button className="pocket-rate" aria-label={t('activity.open')} onClick={open}>
        <ShareLine history={history} mini />
        <ArrowDown size={14} />
        <b>{history.length ? speed(history.at(-1)[1]) : t('activity.waitBrief')}</b>
      </button>
      <PauseQueue compact held={engine.paused} toggle={toggle} />
    </div>
  );
}
