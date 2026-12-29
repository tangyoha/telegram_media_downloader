import { useLayoutEffect, useRef } from 'react';
import { still } from './motion';

const GIVE = 44; // how far the sheet follows a pull past its top, in px
const FLICK = 0.5; // px per ms: fast enough to close over any distance
const RECENT = 60; // ms of movement that count as the speed of the finger
const STIFF = 0.019; // per ms: how quickly a released sheet settles

const resist = (y) => (y < 0 ? -GIVE * (1 - 1 / ((-y * 0.55) / GIVE + 1)) : y);
// The pull that led to a place above the top, to pick the sheet up there without a jump.
const pulled = (y) => (y < 0 ? ((1 - 1 / (1 + Math.max(y, 1 - GIVE) / GIVE)) * GIVE) / 0.55 : y);

// A released sheet keeps the speed of the finger and settles without a bounce.
function glide(from, to, speed, done) {
  const gap = from - to;
  const path = [from];
  for (let t = 1000 / 60; t < 900; t += 1000 / 60) {
    const y = to + (gap + (speed + STIFF * gap) * t) * Math.exp(-STIFF * t);
    path.push(y);
    if (done(y, t)) break;
  }
  return path;
}

// Browsers deliver moves in uneven batches, so one step alone says little about the speed.
// Turning back counts at once: only the steps since then are measured.
function pace(steps, time) {
  let i = steps.length - 1;
  const way = i > 0 && Math.sign(steps[i].y - steps[i - 1].y);
  while (i > 0 && time - steps[i - 1].time <= RECENT && Math.sign(steps[i].y - steps[i - 1].y) === way) i--;
  const last = steps.at(-1);
  return time - last.time > RECENT ? 0 : (last.y - steps[i].y) / Math.max(8, last.time - steps[i].time);
}

// The handle and title bar of a bottom sheet. It follows the finger one to one, can be caught
// while it moves, and closes on distance or on a quick flick. `stays` keeps it open regardless.
export function useSheetDrag(sheet, { on, stays, leave }) {
  const held = useRef(null);
  const runs = useRef([]);
  const leaving = useRef(false);
  const now = useRef();
  now.current = { stays, leave };
  const put = (pull) => {
    const y = resist(pull);
    const el = sheet.current;
    el.style.transform = 'translateY(' + y + 'px)';
    el.style.setProperty('--seen', Math.max(0, Math.min(1, 1 - y / el.offsetHeight)));
  };
  const stop = () => {
    for (const run of runs.current) run.cancel();
    runs.current = [];
  };
  const clear = () => {
    leaving.current = false;
    const el = sheet.current;
    if (!el) return;
    el.style.transform = '';
    el.style.removeProperty('--seen');
    el.removeAttribute('data-held');
  };
  // Positions here are those of the finger. The sheet shows them through resist().
  function release(y, speed, away) {
    const el = sheet.current;
    const height = el.offsetHeight;
    leaving.current = away;
    const end = () => {
      if (!away) return clear();
      // Something was changed while the sheet was on its way out. It returns to ask.
      if (now.current.stays) release(height, 0, false);
      now.current.leave();
    };
    if (still()) return end();
    const path = away
      ? glide(y, height * 1.15, speed, (v) => v >= height)
      : glide(y, 0, speed, (v, t) => Math.abs(v) < 0.4 && t > 60);
    if (!away) path.push(0);
    put(path.at(-1));
    const time = { duration: ((path.length - 1) * 1000) / 60 };
    runs.current = [
      el.animate({ transform: path.map((v) => 'translateY(' + resist(v) + 'px)') }, time),
      el.animate(
        { opacity: path.map((v) => Math.max(0, Math.min(1, 1 - v / height))) },
        { ...time, pseudoElement: '::backdrop' },
      ),
    ];
    runs.current[0].onfinish = () => {
      runs.current = [];
      end();
    };
  }
  // Also when the window closes some other way: a late finish must not close the next one.
  useLayoutEffect(
    () => () => {
      held.current = null;
      stop();
      clear();
    },
    [on],
  );
  if (!on) return null;
  return {
    onPointerDown(e) {
      if (e.target.closest('button') || !e.isPrimary || e.button) return;
      const el = sheet.current;
      // Pick the sheet up where it is, also while it opens, settles or leaves.
      const at = new DOMMatrixReadOnly(getComputedStyle(el).transform).m42;
      el.toggleAttribute('data-held', true);
      stop();
      const pull = pulled(at);
      put(pull);
      held.current = { from: e.clientY - pull, y: pull, steps: [{ y: e.clientY, time: e.timeStamp }] };
      e.currentTarget.setPointerCapture(e.pointerId);
    },
    onPointerMove(e) {
      const h = held.current;
      if (!h || !e.isPrimary) return;
      if (e.clientY !== h.steps.at(-1).y) h.steps.push({ y: e.clientY, time: e.timeStamp });
      h.y = e.clientY - h.from;
      put(h.y);
    },
    onPointerUp(e) {
      const h = held.current;
      if (!h || !e.isPrimary) return;
      held.current = null;
      const speed = pace(h.steps, e.timeStamp);
      const { stays: kept, leave: ask } = now.current;
      // A tap that never moved lets the sheet go on to where it was heading.
      if (h.steps.length < 2) return release(h.y, 0, leaving.current && !kept);
      const wanted = speed > FLICK || (speed > -0.2 && h.y > sheet.current.offsetHeight / 3);
      release(h.y, speed, wanted && !kept);
      if (wanted && kept) ask();
    },
    onPointerCancel() {
      const h = held.current;
      held.current = null;
      if (h) release(h.y, 0, false);
    },
  };
}
