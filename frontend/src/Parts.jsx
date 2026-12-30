import React, { useState, useEffect, useRef } from 'react';
import { Drawer } from '@base-ui/react/drawer';
import {
  ArrowRight,
  Pause,
  Play,
  RotateCw,
  RefreshCw,
  Clock3,
  ArrowDown,
  Check,
  CircleAlert,
  CirclePause,
  Radio,
  Forward,
  CircleStop,
} from 'lucide-react';
import { actionFor, isScan, pc } from './jobs';
import { useI18n } from './I18n';
import { Tip } from './Chrome';
import { Spin } from './Waiting';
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
export const actionIcon = { pause: Pause, resume: Play, retry: RotateCw, check: RefreshCw };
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

export function Mark({ text, find }) {
  const at = find ? text.toLowerCase().indexOf(find) : -1;
  if (at < 0) return text;
  return (
    <>
      {text.slice(0, at)}
      <mark>{text.slice(at, at + find.length)}</mark>
      {text.slice(at + find.length)}
    </>
  );
}
export function JobName({ job: j, find }) {
  const {
    t,
    jobs: { title },
  } = useI18n();

  const name = title(j);
  if (j.kind !== 'download')
    return (
      <span className="route-title">
        <span>
          <Mark text={j.channel || j.peer} find={find} />
        </span>
        <ArrowRight size={14} aria-hidden="true" />
        <span>
          <Mark text={j.dest || t('tasks.pending')} find={find} />
        </span>
      </span>
    );
  const ext = isScan(j) ? '' : name.match(/\.[A-Za-z0-9]{1,8}$/)?.[0] || '';
  return (
    <span className="name-cut">
      <span>
        <Mark text={name.slice(0, name.length - ext.length)} find={find} />
      </span>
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
export function Track({ job: j, open = false }) {
  const { t } = useI18n();

  const value = pc(j);
  // The size is still unknown. Show movement and the real stage, never a made-up figure.
  if (open) return <span className="bar-track active unknown" role="progressbar" aria-label={t('tasks.progress')}><span /></span>;
  return (
    <span
      className={'bar-track ' + j.state + (j.landed ? ' landed' : '')}
      role="progressbar"
      aria-label={t('tasks.progress')}
      aria-valuemin="0"
      aria-valuemax="100"
      aria-valuenow={+value.toFixed(1)}
    >
      <span style={{ '--p': value / 100 }} />
    </span>
  );
}
export function QuickAction({ job: j, change, blocked }) {
  const {
    t,
    jobs: { actions, title },
  } = useI18n();

  // After a failure the same button repeats the action that did not go through.
  const again = j.issue?.action;
  const cmd = again || actionFor(j);
  if (!cmd) return null;
  const caption = again ? t('tasks.again', { action: actions[again] }) : actions[cmd];
  const waiting = j.waitingFor === cmd;
  if (again || cmd === 'retry' || cmd === 'check')
    return (
      <Tip label={caption}>
        <button
          type="button"
          disabled={blocked}
          className="quick retry"
          aria-label={caption + ' · ' + title(j)}
          aria-busy={waiting || undefined}
          onClick={() => !j.waitingFor && change(j, cmd, true)}
        >
          <Spin active={waiting} icon={cmd === 'check' ? RefreshCw : RotateCw} size={16} />
        </button>
      </Tip>
    );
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
          {['pause', 'resume'].map((k) => [k, actionIcon[k]]).map(([k, Icon]) => (
            <Icon
              key={k}
              className={cmd === k ? 'current' : ''}
              size={14}
              fill="currentColor"
              strokeWidth={1.25}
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
