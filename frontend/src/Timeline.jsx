import React, { useState, useId } from 'react';
import { ArrowDown } from 'lucide-react';

export default function Timeline({ samples }) {
  const history = samples.map(([time, down]) => ({ time, down }));
  const [point, show] = useState(null);
  const [frozen, freeze] = useState(null);
  const gradient = useId().replace(/[^a-z0-9]/gi, '');
  const data = frozen || history;
  const end = Math.max(0, data.length - 1);
  const selected = data[point ?? end] || { down: 0 };
  const offset = data.length ? data[end].time - selected.time : 0;
  const max = Math.max(5, Math.ceil(Math.max(...data.map((t) => t.down)) / 5) * 5);
  const y = (v) => 76 - (72 * v) / max;
  const x = (i) => (i * 800) / Math.max(1, end);
  function line(key) {
    return data.map((v, i) => (i ? 'L' : 'M') + x(i).toFixed(2) + ' ' + y(v[key]).toFixed(2)).join(' ');
  }
  function seek(i) {
    if (!data.length) return;
    if (!frozen) freeze(history);
    show(Math.max(0, Math.min(data.length - 1, i)));
  }
  function release() {
    freeze(null);
    show(null);
  }
  function explore(e) {
    const r = e.currentTarget.getBoundingClientRect();
    seek(Math.round(((e.clientX - r.x) / r.width) * (data.length - 1)));
  }
  return (
    <section className="timeline" aria-label="全部任务近一分钟的传输速度">
      <div className="speed-readout">
        <div className="speed-cells">
          {[['down', '下载', ArrowDown]].map(([k, label, I]) => (
            <div key={k} className={'speed-cell ' + k}>
              <div className="speed-label">
                <I strokeWidth={2.4} size={16} />
                {label}速度
              </div>
              <div className="speed-value">
                {selected[k].toFixed(1)}
                <span>MiB/s</span>
              </div>
            </div>
          ))}
        </div>
        <small>全部任务 · {point === null ? '近 60 秒' : !offset ? '当前' : offset + ' 秒前'}</small>
      </div>
      <div className="chart-wrap">
        <div className="y-axis">
          <span>{max}</span>
          <span>0</span>
        </div>
        <div
          className="chart"
          role="slider"
          aria-label="查看过去一分钟的传输速度"
          aria-valuemin={0}
          aria-valuemax={end}
          aria-valuenow={point ?? end}
          aria-valuetext={
            (!offset ? '当前' : offset + ' 秒前') + '，下载 ' + selected.down.toFixed(1) + ' MiB/s'
          }
          tabIndex="0"
          onPointerMove={explore}
          onPointerDown={explore}
          onPointerLeave={release}
          onBlur={release}
          onKeyDown={(e) => {
            const step = {
              ArrowLeft: (point ?? end) - 1,
              ArrowRight: (point ?? end) + 1,
              Home: 0,
              End: end,
            };
            if (e.key in step) {
              e.preventDefault();
              seek(step[e.key]);
            } else if (e.key === 'Escape') release();
          }}
        >
          <svg viewBox="0 0 800 80" preserveAspectRatio="none" aria-hidden="true">
            <defs>
              <linearGradient id={gradient} x1="0%" x2="0%" y1="0%" y2="100%">
                <stop offset="0%" stopColor="var(--bright)" stopOpacity=".20" />
                <stop offset="100%" stopColor="var(--bright)" stopOpacity=".018" />
              </linearGradient>
            </defs>
            {[4, 40, 76].map((y) => (
              <path
                d={'M0 ' + y + 'H800'}
                stroke="var(--line)"
                strokeDasharray={y === 76 ? 'none' : '4 5'}
                key={y}
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {data.length > 1 && <path d={line('down') + 'L800 76 H0Z'} fill={'url(#' + gradient + ')'} />}
            {['down'].map((k) => (
              <path
                key={k}
                d={line(k)}
                fill="none"
                stroke={k === 'down' ? 'var(--bright)' : 'var(--green)'}
                strokeWidth="2"
                strokeLinejoin="round"
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {point !== null && (
              <path
                d={'M' + x(point) + ' 0 V80'}
                stroke="var(--muted)"
                strokeDasharray="3 3"
                vectorEffect="non-scaling-stroke"
              />
            )}
          </svg>
          {point !== null &&
            ['down'].map((k) => (
              <i
                className={'marker ' + k}
                key={k}
                style={{ left: (100 * point) / Math.max(1, end) + '%', top: y(data[point][k]) * 1.25 + '%' }}
              />
            ))}
        </div>
      </div>
    </section>
  );
}
