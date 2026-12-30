import React, { useLayoutEffect, useRef, useState, useEffect } from 'react';
import { Menu } from '@base-ui/react/menu';
import { Tooltip } from '@base-ui/react/tooltip';
import {
  Layers3,
  ArrowDownToLine,
  Radio,
  Forward,
  LockKeyhole,
  ChevronDown,
  CheckCircle2,
  CircleAlert,
  X,
  UserRound,
  Cable,
  Settings,
} from 'lucide-react';
import { Brand, IconButton } from './Controls';
import { LanguageMenu } from './LanguageMenu';
import { useI18n } from './I18n';

export function useInputMode() {
  useEffect(() => {
    const root = document.documentElement;
    const keyboard = (e) => {
      if (!['Control', 'Meta', 'Shift', 'Alt'].includes(e.key)) root.dataset.keys = 'true';
    };
    // Browsers show the focus ring after any key press, even Shift on a button that was clicked.
    // Only Tab says the keyboard is moving the focus. Its keyup also covers arriving from outside.
    const tab = (e) => {
      if (e.key === 'Tab') root.dataset.tabbing = 'true';
    };
    const pointer = (e) => {
      if (e.type === 'pointerdown') delete root.dataset.tabbing;
      if (root.dataset.keys && (e.type === 'pointerdown' || e.movementX || e.movementY))
        delete root.dataset.keys;
    };
    document.addEventListener('keydown', keyboard, true);
    document.addEventListener('keydown', tab, true);
    document.addEventListener('keyup', tab, true);
    document.addEventListener('pointerdown', pointer, true);
    document.addEventListener('pointermove', pointer, true);
    return () => {
      document.removeEventListener('keydown', keyboard, true);
      document.removeEventListener('keydown', tab, true);
      document.removeEventListener('keyup', tab, true);
      document.removeEventListener('pointerdown', pointer, true);
      document.removeEventListener('pointermove', pointer, true);
    };
  }, []);
}
export function Tip({ label, children }) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger render={children} />
      <Tooltip.Portal>
        <Tooltip.Positioner className="tip-float" sideOffset={6}>
          <Tooltip.Popup className="tip-box">{label}</Tooltip.Popup>
        </Tooltip.Positioner>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
const icons = { all: Layers3, download: ArrowDownToLine, forward: Forward, listen: Radio };
function TaskTabs({ route, go }) {
  const {
    t,
    jobs: { kindLabels },
  } = useI18n();

  const rail = useRef();
  useLayoutEffect(() => {
    const mark = () => {
      const list = rail.current,
        active = list?.querySelector('[aria-current]');
      if (!active) return;
      const line = list.firstElementChild;
      line.style.transform = 'translateX(' + active.offsetLeft + 'px)';
      line.style.width = active.offsetWidth + 'px';
      list.dataset.positioned = 'true';
    };
    mark();
    const ro = new ResizeObserver(mark);
    ro.observe(rail.current);
    return () => ro.disconnect();
  }, [route, kindLabels]);
  return (
    <nav ref={rail} aria-label={t('nav.tasks')} className="task-tabs">
      <i className="sliding-ink" aria-hidden="true" />
      {Object.entries(icons).map(([id, Icon]) => (
        <button
          key={id}
          aria-label={kindLabels[id]}
          aria-current={route === id ? 'page' : undefined}
          onClick={() => go(id)}
        >
          <Icon size={16} strokeWidth={1.85} />
          <span className="tab-name">{kindLabels[id]}</span>
          <span className="tab-short">{t('tab.' + id)}</span>
        </button>
      ))}
    </nav>
  );
}
function Account({ openSettings, identity, logout }) {
  const { t } = useI18n();

  return (
    <Menu.Root modal={false}>
      <Menu.Trigger aria-label={t('nav.account')} className="profile-open">
        <span className="user-picture">
          {Array.from(identity?.name?.trim() || '')[0] || <UserRound size={16} />}
        </span>
        <ChevronDown size={14} />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner className="account-float" sideOffset={8} align="end" collisionPadding={12}>
          <Menu.Popup className="account-menu">
            <div className="menu-name">
              <b>{identity?.name || 'Telegram'}</b>
              <span>{t('nav.connected')}</span>
            </div>
            <Menu.Item onClick={() => openSettings('account')}>
              <UserRound size={16} />
              {t('page.account')}
            </Menu.Item>
            <Menu.Item onClick={() => openSettings('proxy')}>
              <Cable size={16} />
              {t('page.proxy')}
            </Menu.Item>
            <Menu.Separator className="menu-rule" />
            <Menu.Item onClick={logout}>
              <LockKeyhole size={16} />
              {t('nav.lock')}
            </Menu.Item>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}
export function Mast({ go, route, settings, identity, logout, openSettings }) {
  const {
    t,
    settingsText: { labelProxy },
  } = useI18n();

  return (
    <header className="masthead">
      <div className="mast-inner">
        <button className="brand-home" aria-label={t('nav.all')} onClick={() => go('all')}>
          <Brand />
        </button>
        <TaskTabs {...{ route, go }} />
        <div className="mast-actions">
          <LanguageMenu />
          <button className="net-link" aria-label={t('page.proxy')} onClick={() => openSettings('proxy')}>
            <Cable size={14} aria-hidden="true" />
            {labelProxy(settings.proxy)}
            <span className="port">
              {settings.proxy.scheme !== 'direct' ? ' · ' + settings.proxy.port : ''}
            </span>
          </button>
          <span className="mast-divider" />
          <Tip label={t('nav.settings')}>
            <button className="mast-settings" aria-label={t('nav.settings')} onClick={() => openSettings()}>
              <Settings size={19} />
            </button>
          </Tip>
          <Account {...{ openSettings, identity, logout }} />
        </div>
      </div>
    </header>
  );
}
export function Feedback({ notice, text, notify, resume }) {
  const { t } = useI18n();

  const [hover, set] = useState(false);
  // The change is already visible where it happened. Tell screen readers only.
  const shown = notice && !notice.quiet;
  // Hold the wording while the notice slides away.
  const [last, keep] = useState('');
  if (shown && text !== last) keep(text);
  useEffect(() => {
    if (!notice) set(false);
  }, [notice]);
  useEffect(() => {
    if (!notice || hover) return;
    let remaining = notice.jobId ? 5200 : 3000,
      clock,
      start;
    function onTab() {
      clearTimeout(clock);
      if (document.hidden) {
        if (start) remaining -= performance.now() - start;
        start = null;
        return;
      }
      start = performance.now();
      clock = setTimeout(() => notify(''), Math.max(300, remaining));
    }
    onTab();
    document.addEventListener('visibilitychange', onTab);
    return () => {
      clearTimeout(clock);
      document.removeEventListener('visibilitychange', onTab);
    };
  }, [notice, hover, notify]);
  return (
    <div className="notice-wrap">
      <span className="screen-only" role="status" aria-live="polite" aria-atomic="true">
        {text}
      </span>
      <div
        className={'notice' + (shown ? ' shown' : '') + (notice?.alert ? ' alert' : '')}
        onPointerEnter={(e) => {
          if (e.pointerType === 'mouse') set(true);
        }}
        onPointerLeave={() => set(false)}
        onFocus={() => set(true)}
        onBlur={() => set(false)}
        inert={!shown}
      >
        {notice?.alert ? <CircleAlert size={17} /> : <CheckCircle2 size={17} />}
        <span>{last}</span>
        {shown && resume && (
          <button
            className="recover"
            aria-label={t('nav.resume')}
            onClick={() => {
              set(false);
              resume();
            }}
          >
            {t('common.resume')}
          </button>
        )}
        {notice?.view && (
          <button
            className="recover"
            onClick={() => {
              set(false);
              notice.view();
              notify('');
            }}
          >
            {t('notice.view')}
          </button>
        )}
        <IconButton
          label={t('nav.hide')}
          icon={X}
          size={15}
          onClick={() => {
            set(false);
            notify('');
          }}
        />
      </div>
    </div>
  );
}
