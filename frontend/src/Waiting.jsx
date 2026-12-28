import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { still } from './motion';

// One rule for every separate loader: stay quiet for the first 300 ms, then
// remain long enough to be read instead of flickering.
export function useDelayed(active, delay = 300, hold = 500) {
  const [shown, show] = useState(false);
  const since = useRef(0);
  useEffect(() => {
    if (active === shown) return;
    const ms = active ? delay : Math.max(0, hold - (performance.now() - since.current));
    const timer = setTimeout(() => {
      since.current = performance.now();
      show(active);
    }, ms);
    return () => clearTimeout(timer);
  }, [active, shown, delay, hold]);
  return shown;
}

// Keep the last value on screen while its container plays a closing transition.
export function useLinger(value, ms) {
  const [last, keep] = useState(value);
  if (value && value !== last) keep(value);
  useEffect(() => {
    if (value || !last) return;
    const timer = setTimeout(() => keep(null), ms);
    return () => clearTimeout(timer);
  }, [value, last, ms]);
  return value || last;
}

const TURN = 640;
// An action icon turns from the press and always finishes on a whole turn.
export function Spin({ active, icon: Icon = LoaderCircle, size = 16, ...props }) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    if (!active) return;
    const el = ref.current;
    if (still()) {
      const pulse = el.animate({ opacity: [1, 0.4, 1] }, { duration: 1600, iterations: Infinity });
      return () => pulse.cancel();
    }
    const run = el.animate({ rotate: ['0deg', '360deg'] }, { duration: TURN, iterations: Infinity });
    return () => {
      const angle = (((run.currentTime || 0) % TURN) / TURN) * 360;
      run.cancel();
      const left = 360 - angle < 80 ? 720 - angle : 360 - angle;
      // The first control point matches the running speed, so the turn slows without a jump.
      el.animate(
        { rotate: [angle + 'deg', angle + left + 'deg'] },
        { duration: (left / 360) * TURN * 1.6, easing: 'cubic-bezier(.25,.4,.5,1)' },
      );
    };
  }, [active]);
  return (
    <span ref={ref} className="spin" aria-hidden="true">
      <Icon size={size} {...props} />
    </span>
  );
}

// The width, label and focus of a button stay put while its icon reports the wait.
export function BusyButton({ busy = false, icon: Icon, size = 16, children, onClick, ...props }) {
  return (
    <button
      type="button"
      {...props}
      aria-busy={busy || undefined}
      aria-disabled={busy || undefined}
      onClick={(e) => !busy && onClick?.(e)}
    >
      <span className={'busy-icon' + (busy ? ' waiting' : '')} aria-hidden="true">
        <Icon size={size} />
        <Spin active={busy} size={size} />
      </span>
      {children}
    </button>
  );
}

export function shake(el) {
  if (!el || still()) return;
  el.animate(
    { translate: ['0', '-6px', '6px', '-6px', '6px', '0'] },
    { duration: 360, easing: 'ease-in-out' },
  );
}

// Shapes match the real row grid, so nothing moves when the data arrives.
const widths = [
  [62, 34, 48],
  [48, 40, 56],
  [70, 28, 40],
  [54, 36, 52],
  [44, 42, 44],
  [66, 30, 50],
];
export function RowSkeleton({ rows = 6 }) {
  return (
    <div className="skeleton" aria-hidden="true">
      <i className="bone bone-head" />
      {Array.from({ length: rows }, (_, i) => {
        const [name, source, meta] = widths[i % widths.length];
        return (
          <div className="transfer" key={i}>
            <span className="transfer-body">
              <span className="file-info">
                <i className="bone art" />
                <span className="file-lines">
                  <i className="bone" style={{ width: name + '%' }} />
                  <i className="bone thin" style={{ width: source + '%' }} />
                </span>
              </span>
              <span className="progress-cell">
                <i className="bone" style={{ width: '78%' }} />
                <i className="bone thin" style={{ width: meta + '%' }} />
              </span>
              <span className="pace">
                <i className="bone" style={{ width: '64%' }} />
              </span>
            </span>
            <span className="one-action">
              <i className="bone round" />
            </span>
          </div>
        );
      })}
    </div>
  );
}
export function LineSkeleton({ rows = 5 }) {
  return (
    <div className="skeleton lines" aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i}>
          <i className="bone art" />
          <span>
            <i className="bone" style={{ width: widths[i % 6][0] + '%' }} />
            <i className="bone thin" style={{ width: widths[i % 6][1] + '%' }} />
          </span>
        </div>
      ))}
    </div>
  );
}
