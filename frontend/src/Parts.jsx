import React, { useState, useEffect, useRef } from 'react';
import { Drawer } from '@base-ui/react/drawer';
import {
  ArrowRight,
  Pause,
  Play,
  RotateCw,
  Clock3,
  ArrowDown,
  Check,
  CircleAlert,
  CirclePause,
  Radio,
  Forward,
  CircleStop,
} from 'lucide-react';
import { actionFor, pc } from './jobs';
import { useI18n } from './I18n';
import { Tip } from './Chrome';
export { FileArt } from './Artwork';

export function useMedia(query) {
  const [match, set] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query),
      sync = () => set(m.matches);
    sync();
    m.addEventListener('change', sync);
    return () => m.removeEventListener('change', sync);
  }, [query]);
  return match;
}
export const actionIcon = { pause: Pause, resume: Play, retry: RotateCw };
// Keep the extension and the end of the stem together while retaining the
// complete, selectable filename. Nested spans must not introduce whitespace.
export function FileName({ name }) {
  const tail = name.match(/[\p{L}\p{N}_-]{0,5}\.[a-zA-Z0-9]{1,10}$/u);
  if (!tail) return name;
  return (
    <span className="wrap-filename">
      {name.slice(0, tail.index)}
      <span>{tail[0]}</span>
    </span>
  );
}

export function JobName({ job: j }) {
  const {
    t,
    jobs: { title },
  } = useI18n();

  const name = title(j);
  if (j.kind !== 'download')
    return (
      <span className="route-title">
        <span>{j.channel || j.peer}</span>
        <ArrowRight size={14} aria-hidden="true" />
        <span>{j.dest || t('tasks.pending')}</span>
      </span>
    );
  const ext = name.match(/\.[A-Za-z0-9]{1,8}$/)?.[0] || '';
  return (
    <span className="name-cut">
      <span>{name.slice(0, name.length - ext.length)}</span>
      {ext && <span>{ext}</span>}
    </span>
  );
}
export function Status({ job: j }) {
  const {
    jobs: { status },
  } = useI18n();

  const state = j.state === 'done' && j.pendingRetry > 0 ? 'waiting' : j.state;
  const Icon = {
    active: { listen: Radio, forward: Forward, download: ArrowDown }[j.kind],
    waiting: Clock3,
    paused: CirclePause,
    done: Check,
    failure: CircleAlert,
    stopped: CircleStop,
  }[state];
  return (
    <span className={'status ' + state + ' ' + j.kind}>
      <Icon aria-hidden="true" size={14} />
      {status(j)}
    </span>
  );
}
export function Track({ job: j }) {
  const { t } = useI18n();

  const value = pc(j);
  return (
    <span
      className={'bar-track ' + j.state}
      role="progressbar"
      aria-label={t('tasks.progress')}
      aria-valuemin="0"
      aria-valuemax="100"
      aria-valuenow={+value.toFixed(1)}
    >
      <span style={{ transform: 'scaleX(' + Math.min(1, value / 100) + ')' }} />
    </span>
  );
}
export function QuickAction({ job: j, change, blocked }) {
  const {
    jobs: { actions, title },
  } = useI18n();

  const cmd = actionFor(j);
  if (!cmd) return null;
  const caption = actions[cmd];
  return (
    <Tip label={caption}>
      <button
        type="button"
        disabled={blocked}
        className={'quick ' + cmd}
        aria-label={caption + ' · ' + title(j)}
        onClick={() => change(j, cmd, true)}
      >
        <span className="switch-glyph" aria-hidden="true">
          {Object.entries(actionIcon).map(([k, Icon]) => (
            <Icon
              key={k}
              className={cmd === k ? 'current' : ''}
              size={k === 'retry' ? 16 : 14}
              fill={k === 'retry' ? 'none' : 'currentColor'}
              strokeWidth={k === 'retry' ? 2 : 1.25}
            />
          ))}
        </span>
      </button>
    </Tip>
  );
}
export function Sheet({ open, exit, label, children, group = 'job-sheet', returnTo, message }) {
  // The portal is kept mounted while Base UI finishes closing so a swipe can be reversed.
  const last = useRef(null);
  if (children) last.current = children;
  return (
    <Drawer.Root
      swipeDirection="down"
      open={open}
      onOpenChange={(v, details) => {
        if (!v) {
          if (document.querySelector('dialog[open]')) {
            details.cancel();
            return;
          }
          exit();
        }
      }}
    >
      <Drawer.Portal>
        <Drawer.Backdrop className="sheet-dim" />
        <Drawer.Viewport className="sheet-frame">
          <Drawer.Popup
            className={'bottom-dialog ' + group}
            finalFocus={returnTo}
            aria-describedby={undefined}
          >
            <Drawer.Title className="screen-only">{label}</Drawer.Title>
            <div className="sheet-grip" aria-hidden="true">
              <i />
            </div>
            <Drawer.Content className="sheet-body">
              {message}
              {children || last.current}
            </Drawer.Content>
          </Drawer.Popup>
        </Drawer.Viewport>
      </Drawer.Portal>
    </Drawer.Root>
  );
}
