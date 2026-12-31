import { useI18n } from './I18n';
import React, { useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  Check,
  ChevronDown,
  X,
  Search,
  Eye,
  EyeOff,
  ArrowLeft,
  CircleAlert,
  Settings as Cog,
  ShieldCheck,
  Globe2,
} from 'lucide-react';
import { edges, still, timing, vanish } from './motion';
import { BusyButton } from './Waiting';
const logo = '/assets/art/telegram-logo.svg';

export function Brand() {
  return (
    <span className="brand">
      <img alt="" src={logo} />
      <strong>
        Telegram <span>Media Downloader</span>
      </strong>
    </span>
  );
}
export function IconButton({ label, icon: Icon, className = '', size = 19, ...props }) {
  return (
    <button
      type="button"
      className={'icon-btn ' + className}
      aria-label={label}
      title={label}
      {...props}
    >
      <Icon size={size} />
    </button>
  );
}
export function TextField({ label, hint, error, after, className = '', ...rest }) {
  const id = useId();
  return (
    <div className={'field ' + className + (error ? ' invalid' : '')}>
      <label htmlFor={id}>{label}</label>
      <div className="field-in">
        <input
          id={id}
          autoComplete="off"
          spellCheck={false}
          aria-invalid={!!error}
          aria-describedby={error || hint ? id + '-message' : undefined}
          {...rest}
        />
        {after}
      </div>
      {(error || hint) && <small id={id + '-message'}>{error || hint}</small>}
    </div>
  );
}
export function Secret({ label, hint, value = '', stored = false, autoComplete = 'new-password', ...props }) {
  const { t } = useI18n();

  const [visible, set] = useState(false);
  useLayoutEffect(() => {
    if (!value || props.readOnly) set(false);
  }, [value, props.readOnly]);
  return (
    <TextField
      {...props}
      label={label}
      hint={hint}
      type={visible ? 'text' : 'password'}
      autoComplete={autoComplete}
      value={value}
      placeholder={stored ? t('common.savedSecret') : props.placeholder}
      after={
        value && !props.readOnly ? (
          <IconButton
            label={t(visible ? 'common.hide' : 'common.show', { label })}
            icon={visible ? EyeOff : Eye}
            onClick={() => set(!visible)}
          />
        ) : null
      }
    />
  );
}
export function Toggle({ label, description, value, onChange, disabled = false }) {
  return (
    <button
      type="button"
      className="switch-row"
      role="switch"
      aria-checked={value}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!value)}
    >
      <span className="row-copy">
        <strong>{label}</strong>
        {description && <small>{description}</small>}
      </span>
      <span className="switch" aria-hidden="true">
        <span />
      </span>
    </button>
  );
}
export function Tick({ label, value, onChange, disabled = false }) {
  return (
    <button
      className="tick"
      type="button"
      role="checkbox"
      aria-checked={value}
      disabled={disabled}
      onClick={() => onChange(!value)}
    >
      <i aria-hidden="true">{value && <Check strokeWidth={3} size={14} />}</i>
      {label}
    </button>
  );
}
export function ErrorLine({ children }) {
  return children ? (
    <p className="error-msg" role="alert">
      <CircleAlert size={17} />
      {children}
    </p>
  ) : null;
}

// A single listbox for phone prefixes, settings and job filters. Mount in the
// nearest top-layer dialog so a long menu can extend beyond its scroll body.
export function Combo({
  label,
  value,
  options,
  onChange,
  searchable = false,
  compact = false,
  summary,
  placeholder = '',
  disabled = false,
  icon: Icon,
}) {
  const { t } = useI18n();

  const optionsAll = options.map((v) => (typeof v === 'string' ? { value: v, label: v } : v));
  const [open, show] = useState(false),
    [idx, setIdx] = useState(0),
    [query, setQuery] = useState('');
  const anchor = useRef(null),
    menu = useRef(null),
    find = useRef(null),
    id = useId();
  const chosen = optionsAll.find((o) => o.value === value);
  const list = optionsAll.filter((o) =>
    (o.label + ' ' + o.value + ' ' + (o.hint || '') + ' ' + (o.search || ''))
      .toLowerCase()
      .includes(query.trim().toLowerCase()),
  );
  const [geometry, place] = useState({ visibility: 'hidden' });
  function close(focus = true) {
    vanish(menu.current);
    show(false);
    setQuery('');
    if (focus) anchor.current?.focus({ preventScroll: true });
  }
  function start() {
    setIdx(Math.max(0, optionsAll.indexOf(chosen)));
    setQuery('');
    show(true);
  }
  function pick(o) {
    if (o) {
      onChange(o.value);
      close();
    }
  }
  function keys(e) {
    if (!open) {
      if (['ArrowUp', 'ArrowDown', 'Enter', ' '].includes(e.key)) {
        e.preventDefault();
        start();
      }
      return;
    }
    const n = list.length;
    if (e.key === 'Tab') {
      close(false);
      return;
    }
    if (e.key === 'Escape') {
      e.stopPropagation();
      e.preventDefault();
      close();
      return;
    }
    if (e.key === 'Enter' || (!searchable && e.key === ' ')) {
      e.preventDefault();
      pick(list[idx]);
      return;
    }
    const actions = { ArrowDown: (idx + 1) % n, ArrowUp: (idx - 1 + n) % n, Home: 0, End: n - 1 };
    if (n && Object.hasOwn(actions, e.key)) {
      e.preventDefault();
      setIdx(actions[e.key]);
    }
  }
  useLayoutEffect(() => {
    if (!open) return;
    function fits() {
      const r = anchor.current?.getBoundingClientRect();
      if (!r) return;
      const width = document.documentElement.clientWidth;
      const w = Math.min(width - 24, Math.max(r.width, compact && !summary ? 168 : 218)),
        down = window.innerHeight - r.bottom - 16,
        up = r.top - 16;
      const above =
        down < Math.min(280, optionsAll.length * 44 + 18 + (searchable ? 52 : 0)) && up > down;
      const maxHeight = Math.min(320, Math.max(106, above ? up : down));
      place({
        left: Math.min(Math.max(12, r.left), width - 12 - w),
        transformOrigin:
          Math.max(0, r.left + r.width / 2 - Math.min(Math.max(12, r.left), width - 12 - w)) +
          'px ' +
          (above ? 'bottom' : 'top'),
        width: w,
        maxHeight,
        ...(above ? { bottom: window.innerHeight - r.top + 6 } : { top: r.bottom + 6 }),
      });
    }
    fits();
    const outside = (e) => {
      if (!menu.current?.contains(e.target) && !anchor.current?.contains(e.target)) close(false);
    };
    const scroll = (e) => {
      if (!menu.current?.contains(e.target)) fits();
    };
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('focusin', outside, true);
    window.addEventListener('resize', fits);
    window.addEventListener('scroll', scroll, true);
    if (searchable) find.current?.focus({ preventScroll: true });
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('focusin', outside, true);
      window.removeEventListener('resize', fits);
      window.removeEventListener('scroll', scroll, true);
    };
  }, [open]);
  useLayoutEffect(() => {
    if (open) menu.current?.querySelector('[data-current="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [open, idx, query, geometry]);
  const active = open && list[idx] ? id + '-' + idx : undefined;
  const inner = (o) => (
    <>
      {o.icon && <o.icon size={17} />}
      <span>{o.label}</span>
      {o.hint && <span className="choice-extra">{o.hint}</span>}
    </>
  );
  return (
    <div className={'combo ' + (compact ? 'mini' : 'field')}>
      {!compact && (
        <span className="field-label" id={id + '-label'}>
          {label}
        </span>
      )}
      <button
        type="button"
        aria-label={label}
        title={summary ? label : undefined}
        ref={anchor}
        disabled={disabled}
        className="combo-open"
        role="combobox"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-haspopup="listbox"
        aria-activedescendant={!searchable ? active : undefined}
        onKeyDown={keys}
        onClick={() => (open ? close() : start())}
      >
        {Icon && <Icon size={17} />}
        {summary ? <span>{summary}</span> : chosen ? inner(chosen) : <span>{placeholder}</span>}
        {!summary && <ChevronDown size={17} className="combo-arrow" />}
      </button>
      {open &&
        createPortal(
          <div
            className="choices"
            role="region"
            aria-label={t('common.options', { label })}
            ref={menu}
            style={geometry}
          >
            {searchable && (
              <div className="choice-search">
                <Search size={17} />
                <input
                  ref={find}
                  aria-label={t('common.search', { label })}
                  type="text"
                  placeholder={t('common.searchRegion')}
                  role="combobox"
                  aria-expanded="true"
                  aria-autocomplete="list"
                  aria-controls={id}
                  aria-activedescendant={active}
                  value={query}
                  onChange={(e) => {
                    setIdx(0);
                    setQuery(e.target.value);
                  }}
                  onKeyDown={keys}
                />
              </div>
            )}
            <div id={id} role="listbox" aria-label={label} className="choice-list" ref={edges}>
              {list.map((o, i) => (
                <div
                  key={o.value}
                  id={id + '-' + i}
                  role="option"
                  lang={o.lang}
                  aria-selected={o.value === value}
                  data-current={i === idx}
                  className="choice"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => pick(o)}
                >
                  {inner(o)}
                  <Check size={17} className="choice-check" />
                </div>
              ))}
            </div>
            {!list.length && <p className="no-results">{t('common.noMatches')}</p>}
          </div>,
          anchor.current?.closest('dialog') || document.body,
        )}
    </div>
  );
}
// The page state changes at once. A picture of the window fades out on its own.
export function fadeOut(el) {
  if (document.documentElement.dataset.keys) return;
  const box = el.getBoundingClientRect();
  // A sheet that was dragged away has already left.
  if (!box.width || box.top >= innerHeight) return;
  const dim = getComputedStyle(el, '::backdrop');
  // What is already fading inside the window goes with it.
  for (const gone of el.querySelectorAll('.leaving, .leaving-shade')) gone.remove();
  const sheet = getComputedStyle(el).getPropertyValue('--leave').trim();
  const ghost = document.createElement('div');
  ghost.className = el.className + ' leaving';
  ghost.inert = true;
  ghost.ariaHidden = 'true';
  for (const child of el.childNodes) ghost.append(child.cloneNode(true));
  for (const item of ghost.querySelectorAll('[id]')) item.removeAttribute('id');
  const scrolled = [...el.querySelectorAll('*')].map((n) => n.scrollTop);
  ghost.style.cssText =
    'inset:auto;margin:0;left:' + box.left + 'px;top:' + box.top + 'px;width:' + box.width + 'px;height:' + box.height + 'px';
  const shade = document.createElement('div');
  shade.className = 'leaving-shade';
  shade.style.background = dim.backgroundColor;
  shade.style.opacity = dim.opacity;
  // A nested window fades above its parent, which stays in the browser's top layer.
  const below = [...document.querySelectorAll('dialog[open]')].filter((d) => d !== el).pop();
  (below || document.body).append(shade, ghost);
  ghost.querySelectorAll('*').forEach((n, i) => scrolled[i] && (n.scrollTop = scrolled[i]));
  const calm = still();
  const time = { ...timing(sheet && !calm ? '--move-duration' : '--fade-duration', '--drawer'), fill: 'forwards' };
  shade.animate({ opacity: 0 }, time);
  ghost.animate(
    calm
      ? { opacity: [1, 0] }
      : sheet
        ? { transform: ['none', sheet] }
        : { opacity: [1, 0], transform: ['none', 'translateY(4px) scale(0.985)'] },
    time,
  ).onfinish = () => {
    shade.remove();
    ghost.remove();
  };
}
export function Modal({ title, children, onClose, actions, kind = '', back = false }) {
  const { t } = useI18n();

  const ref = useRef(),
    label = useId();
  useLayoutEffect(() => {
    const el = ref.current,
      was = document.activeElement;
    el.showModal();
    const initial = el.querySelector('[data-initial]') || el.querySelector('h2');
    initial?.focus({ preventScroll: true });
    return () => {
      fadeOut(el);
      el.close();
      if (was?.isConnected) was.focus({ preventScroll: true });
    };
  }, []);
  return createPortal(
    <dialog
      ref={ref}
      aria-labelledby={label}
      className={'modal ' + kind}
      onKeyDown={(e) => {
        // Handle the key itself. Browsers may ignore a second cancelled close request.
        if (e.key !== 'Escape' || e.defaultPrevented || !e.currentTarget.contains(e.target)) return;
        e.preventDefault();
        onClose();
      }}
      onCancel={(e) => {
        e.stopPropagation();
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          const r = e.currentTarget.getBoundingClientRect();
          if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
            onClose();
        }
      }}
    >
      <div className="modal-wrap">
        <div className="modal-title">
          {back && <IconButton icon={ArrowLeft} label={t('common.back')} onClick={onClose} />}
          <h2 tabIndex="-1" id={label}>
            {title}
          </h2>
          {!back && <IconButton icon={X} label={t('common.close')} onClick={onClose} />}
        </div>
        <div className="modal-content" ref={edges}>
          {children}
        </div>
        {actions && <div className="modal-foot">{actions}</div>}
      </div>
    </dialog>,
    document.body,
  );
}
export function Confirm({
  title,
  children,
  close,
  confirm,
  label,
  danger = false,
  extra,
  disabled = false,
  busy = false,
  icon = Check,
}) {
  const { t } = useI18n();

  return (
    <Modal
      title={title}
      kind="confirm"
      onClose={close}
      actions={
        <>
          <button type="button" className="btn plain" onClick={close} disabled={busy}>
            {t('common.cancel')}
          </button>
          {extra}
          <BusyButton
            className={'btn ' + (danger ? 'danger' : 'primary')}
            icon={icon}
            onClick={confirm}
            busy={busy}
            disabled={disabled}
          >
            {label ?? t('common.confirm')}
          </BusyButton>
        </>
      }
    >
      <div className="confirm-text">{children}</div>
    </Modal>
  );
}
export function NetworkIcon({ proxy, ...rest }) {
  return proxy.scheme === 'direct' ? <Globe2 {...rest} /> : <ShieldCheck {...rest} />;
}
export function ConfigLink({ onClick, disabled }) {
  const { t } = useI18n();

  return (
    <button className="bare" disabled={disabled} onClick={onClick} aria-label={t('nav.settings')}>
      <Cog size={19} />
      <span>{t('nav.settings')}</span>
    </button>
  );
}
