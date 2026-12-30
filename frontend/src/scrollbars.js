import { useEffect } from 'react';

// Scroll areas hide the system scrollbar (see ui.css). A thin bar lies over the content instead.
// It shows while someone scrolls or the pointer is at the edge, and then fades. A list that
// moves by itself, as on a new filter, does not call it up.
const EDGE = 12;
const REST = 900;
const GAP = 3;
const LEAST = 30;
const INTENT = 400;
const keys = ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown', 'Home', 'End', ' '];
// Touch screens and forced colours keep what the system draws. ui.css has the same condition.
const system = '(pointer: coarse), (forced-colors: active)';

const axes = {
  y: { view: 'clientHeight', all: 'scrollHeight', at: 'scrollTop', flow: 'overflowY', point: 'clientY' },
  x: { view: 'clientWidth', all: 'scrollWidth', at: 'scrollLeft', flow: 'overflowX', point: 'clientX' },
};
const room = (el, a) => el[a.all] - el[a.view];
const scrolls = (el, a) =>
  room(el, a) > 1 &&
  (el === document.scrollingElement || /auto|scroll/.test(getComputedStyle(el)[a.flow]));

function build(axis) {
  const a = axes[axis];
  const bar = document.createElement('div');
  const thumb = bar.appendChild(document.createElement('i'));
  bar.className = 'scroll-bar';
  bar.dataset.axis = axis;
  bar.ariaHidden = 'true';
  let el, timer, grab, size, track;

  const rest = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (grab == null && !bar.matches(':hover')) delete bar.dataset.shown;
    }, REST);
  };
  const drop = () => {
    grab = null;
    delete bar.dataset.held;
  };
  const show = (next) => {
    // Its window may have closed in the middle of a drag.
    if (next !== el) drop();
    const page = next === document.scrollingElement;
    const home = page ? document.body : next.parentElement;
    if (bar.parentElement !== home) home.append(bar);
    el = next;
    const box = page ? { left: 0, top: 0 } : el.getBoundingClientRect();
    const left = box.left + (page ? 0 : el.clientLeft);
    const top = box.top + (page ? 0 : el.clientTop);
    // An ancestor can move the origin of fixed boxes, so measure where the bar really is.
    const now = bar.getBoundingClientRect();
    const x = (parseFloat(bar.style.left) || 0) - now.left + left + (axis === 'y' ? el.clientWidth - now.width : 0);
    const y = (parseFloat(bar.style.top) || 0) - now.top + top + (axis === 'x' ? el.clientHeight - now.height : 0);
    track = el[a.view] - 2 * GAP;
    size = Math.max(LEAST, (track * el[a.view]) / el[a.all]);
    const share = Math.min(1, Math.max(0, el[a.at] / room(el, a)));
    bar.style.left = x + 'px';
    bar.style.top = y + 'px';
    bar.style[axis === 'y' ? 'height' : 'width'] = el[a.view] + 'px';
    thumb.style[axis === 'y' ? 'height' : 'width'] = size + 'px';
    thumb.style.transform = 'translate' + axis.toUpperCase() + '(' + (GAP + (track - size) * share) + 'px)';
    bar.dataset.shown = 'true';
    rest();
  };
  const drag = (e) => {
    const box = bar.getBoundingClientRect();
    const at = e[a.point] - (axis === 'y' ? box.top : box.left) - GAP - grab;
    el[a.at] = (at / (track - size)) * room(el, a);
  };
  bar.onpointerdown = (e) => {
    if (e.button) return;
    const box = thumb.getBoundingClientRect();
    const at = e[a.point] - (axis === 'y' ? box.top : box.left);
    grab = at >= 0 && at <= size ? at : size / 2;
    bar.setPointerCapture(e.pointerId);
    bar.dataset.held = 'true';
    drag(e);
  };
  bar.onpointermove = (e) => grab != null && drag(e);
  bar.onlostpointercapture = () => {
    drop();
    rest();
  };
  bar.onpointerleave = rest;
  // The keyboard focus stays where it was.
  bar.onmousedown = (e) => e.preventDefault();
  // The bar lies next to its area, so the wheel would otherwise move whatever is behind it.
  bar.onwheel = (e) => {
    e.preventDefault();
    el.scrollBy(e.deltaX, e.deltaY);
  };
  const owns = (other) => other === el && !!bar.dataset.shown;
  const near = (e, box) => (axis === 'y' ? box.right - e.clientX : box.bottom - e.clientY) < EDGE;
  return { a, bar, show, near, owns, held: () => grab != null && bar.isConnected };
}

function start() {
  const bars = Object.keys(axes).map(build);
  const last = new WeakMap();
  let asked = -INTENT;
  const ask = (e) => {
    if (e.type !== 'keydown' || keys.includes(e.key)) asked = performance.now();
  };
  const moved = (e) => {
    const el = e.target === document ? document.scrollingElement : e.target;
    const before = last.get(el) || {};
    const wanted = performance.now() - asked < INTENT;
    for (const { a, show, owns, held } of bars)
      if ((owns(el) || (wanted && !held())) && el[a.at] !== (before[a.at] || 0) && scrolls(el, a)) show(el);
    last.set(el, { scrollTop: el.scrollTop, scrollLeft: el.scrollLeft });
  };
  let frame;
  const point = (e) => {
    if (e.buttons || frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      if (e.target.closest?.('.scroll-bar')) return;
      const page = document.scrollingElement;
      const view = { right: page.clientWidth, bottom: page.clientHeight };
      for (const { a, show, near } of bars)
        for (let el = e.target; el instanceof Element; el = el.parentElement)
          if (room(el, a) > 1 && near(e, el === page ? view : el.getBoundingClientRect()) && scrolls(el, a)) {
            show(el);
            break;
          }
    });
  };
  document.addEventListener('scroll', moved, { capture: true, passive: true });
  document.addEventListener('pointermove', point, { passive: true });
  document.addEventListener('wheel', ask, { capture: true, passive: true });
  document.addEventListener('touchmove', ask, { capture: true, passive: true });
  document.addEventListener('keydown', ask, true);
  return () => {
    cancelAnimationFrame(frame);
    document.removeEventListener('scroll', moved, true);
    document.removeEventListener('pointermove', point);
    document.removeEventListener('wheel', ask, true);
    document.removeEventListener('touchmove', ask, true);
    document.removeEventListener('keydown', ask, true);
    for (const { bar } of bars) bar.remove();
  };
}
export function useScrollbars() {
  useEffect(() => {
    // A tablet can gain a mouse, and lose it again.
    const media = matchMedia(system);
    let stop;
    const sync = () => {
      stop?.();
      stop = media.matches ? null : start();
    };
    sync();
    media.addEventListener('change', sync);
    return () => {
      media.removeEventListener('change', sync);
      stop?.();
    };
  }, []);
}
