import { useCallback } from 'react';

export const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

// Animations run from script use the same durations and curves as the styles. See tokens.css.
export function timing(duration, curve) {
  const styles = getComputedStyle(document.documentElement);
  const time = styles.getPropertyValue(duration).trim();
  return {
    duration: parseFloat(time) * (time.endsWith('ms') ? 1 : 1000),
    easing: styles.getPropertyValue(curve).trim(),
  };
}

// React removes an element at once. A copy that nobody can reach fades out in its place.
export function vanish(el) {
  if (!el || document.documentElement.dataset.keys) return;
  const ghost = el.cloneNode(true);
  ghost.classList.add('leaving');
  ghost.inert = true;
  ghost.ariaHidden = 'true';
  for (const item of ghost.querySelectorAll('[id]')) item.removeAttribute('id');
  const scrolled = [...el.querySelectorAll('*')].map((n) => n.scrollTop);
  el.after(ghost);
  ghost.querySelectorAll('*').forEach((n, i) => scrolled[i] && (n.scrollTop = scrolled[i]));
  ghost.animate(still() ? { opacity: [1, 0] } : { opacity: [1, 0], scale: [1, 0.97] }, {
    ...timing('--feedback-duration', '--out'),
    fill: 'forwards',
  }).onfinish = () => ghost.remove();
}

// Locking the page must not leave a picture of the settings behind, not even while it fades.
export function dropGhosts() {
  for (const ghost of document.querySelectorAll('.leaving, .leaving-shade')) ghost.remove();
}

// As a ref, for a notice that React removes without asking it first.
export const vanishes = (el) => () => vanish(el);

// Content that goes on past an edge fades out there, now that the scrollbar stays out of sight.
// interactions.css draws the fade.
export function edges(box) {
  const read = () => {
    box.toggleAttribute('data-above', box.scrollTop > 1);
    box.toggleAttribute('data-below', box.scrollHeight - box.clientHeight - box.scrollTop > 1);
  };
  // Sticky content stops at the padding, but the fade belongs at the very edge.
  const reach = () => {
    const { paddingTop, paddingBottom } = getComputedStyle(box);
    box.style.setProperty('--above', '-' + paddingTop);
    box.style.setProperty('--below', '-' + paddingBottom);
  };
  // Rows on their way to a new place still stretch the list. Look again once they have settled.
  let later;
  const sizes = new ResizeObserver(() => {
    reach();
    read();
    clearTimeout(later);
    later = setTimeout(read, 400);
  });
  const watch = () => {
    sizes.disconnect();
    for (const el of [box, ...box.children]) sizes.observe(el);
  };
  const parts = new MutationObserver(watch);
  parts.observe(box, { childList: true });
  box.addEventListener('scroll', read, { passive: true });
  box.toggleAttribute('data-edges', true);
  watch();
  return () => {
    clearTimeout(later);
    sizes.disconnect();
    parts.disconnect();
    box.removeEventListener('scroll', read);
  };
}
// The same for a scroll area that its component also needs a ref to.
export const useEdges = (ref) =>
  useCallback((box) => {
    ref.current = box;
    const stop = edges(box);
    return () => {
      ref.current = null;
      stop();
    };
  }, []);
