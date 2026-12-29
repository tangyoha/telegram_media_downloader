import { useLayoutEffect, useRef } from 'react';
import { still, timing } from './motion';

const shift = (el) => new DOMMatrixReadOnly(getComputedStyle(el).transform).m42;

// Rows change groups as their state changes. Carry each one from its old place to
// its new one, and let its neighbours close the gap, so the eye never loses it.
// Offsets ignore running transforms, which makes an interrupted move continue cleanly.
export function useListMotion(list, ghosts, { order, filter, ready }) {
  const before = useRef({ items: new Map(), order: '', filter, ready: false });
  useLayoutEffect(() => {
    const box = list.current;
    if (!box) return;
    const old = before.current;
    const items = new Map();
    for (const el of box.querySelectorAll('[data-flip]'))
      items.set(el.dataset.flip, { el, top: el.offsetTop, height: el.offsetHeight });
    before.current = { items, order, filter, ready };
    if (!ready || old.order === order) return;
    const calm = still();
    const move = timing('--move-duration', '--drawer');
    const fade = timing('--fade-duration', '--out');

    // The first load replaces the skeleton line by line.
    if (!old.ready) {
      let i = 0;
      for (const { el } of items.values())
        el.animate({ opacity: [0, 1] }, { duration: 200, delay: Math.min(i++, 12) * 40, fill: 'backwards' });
      return;
    }
    const near = box.clientHeight * 1.1;
    const searched = old.filter !== filter;
    for (const [key, { el, top }] of items) {
      const prev = old.items.get(key);
      if (!prev) {
        el.animate(
          calm ? { opacity: [0, 1] } : { opacity: [0, 1], transform: ['translateY(-8px)', 'none'] },
          searched || calm ? fade : move,
        );
        continue;
      }
      if (searched) continue;
      if (calm) {
        // It changed groups. The rows around it simply take their new places.
        if (prev.el !== el) el.animate({ opacity: [0, 1] }, fade);
        continue;
      }
      const running = prev.el === el && el.getAnimations().find((a) => a.id === 'move');
      const from = prev.top - top + (running ? shift(el) : 0);
      running && running.cancel();
      if (Math.abs(from) < 1) continue;
      const run =
        Math.abs(from) > near
          ? el.animate({ opacity: [0, 1] }, fade)
          : el.animate({ transform: ['translateY(' + from + 'px)', 'none'] }, move);
      run.id = 'move';
    }
    if (searched || !ghosts.current) return;
    for (const [key, { el, top, height }] of old.items) {
      if (items.has(key) || el.isConnected || !el.dataset.rowId) continue;
      const ghost = el.cloneNode(true);
      for (const name of ['data-flip', 'data-row-id']) ghost.removeAttribute(name);
      ghost.style.cssText = 'position:absolute;inset-inline:var(--bleed);top:' + top + 'px;height:' + height + 'px';
      ghosts.current.append(ghost);
      ghost.animate(
        calm ? { opacity: [1, 0] } : { opacity: [1, 0], transform: ['none', 'scale(0.98)'] },
        { ...fade, fill: 'forwards' },
      ).onfinish = () => ghost.remove();
    }
  });
}
