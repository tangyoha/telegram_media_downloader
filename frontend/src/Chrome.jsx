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
  ArrowLeft,
  CheckCircle2,
  X,
  UserRound,
  Cable,
  Settings,
} from 'lucide-react';
import { Brand, IconButton } from './Controls';
import { kindLabels } from './jobs';
import { labelProxy } from './settingsModel';
import { pages } from './Settings';

export function useInputMode() {
  useEffect(() => {
    const root = document.documentElement;
    const keyboard = (e) => {
      if (!['Control', 'Meta', 'Shift', 'Alt'].includes(e.key)) root.dataset.keys = 'true';
    };
    const pointer = (e) => {
      if (root.dataset.keys && (e.type === 'pointerdown' || e.movementX || e.movementY))
        delete root.dataset.keys;
    };
    document.addEventListener('keydown', keyboard, true);
    document.addEventListener('pointerdown', pointer, true);
    document.addEventListener('pointermove', pointer, true);
    return () => {
      document.removeEventListener('keydown', keyboard, true);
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
  }, [route]);
  return (
    <nav ref={rail} aria-label="任务类型" className="task-tabs">
      <i className="sliding-ink" aria-hidden="true" />
      {Object.entries(icons).map(([id, Icon]) => (
        <button
          key={id}
          aria-label={kindLabels[id]}
          aria-current={route === id ? 'page' : undefined}
          onClick={() => go(id)}
        >
          <Icon size={16} strokeWidth={1.85} />
          <span>{kindLabels[id]}</span>
        </button>
      ))}
    </nav>
  );
}
function Account({ go, fromLogin, identity, logout }) {
  return (
    <Menu.Root modal={false}>
      <Menu.Trigger aria-label="账号菜单" className="profile-open">
        <span className="user-picture">
          {fromLogin ? (
            <UserRound size={16} />
          ) : (
            Array.from(identity?.name?.trim() || '')[0] || <UserRound size={16} />
          )}
        </span>
        <ChevronDown size={14} />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner className="account-float" sideOffset={8} align="end" collisionPadding={12}>
          <Menu.Popup className="account-menu">
            <div className="menu-name">
              <b>{fromLogin ? '尚未登录' : identity?.name || 'Telegram'}</b>
              <span>{fromLogin ? '等待连接 Telegram' : '已连接'}</span>
            </div>
            <Menu.Item onClick={() => go('settings/account')}>
              <UserRound size={16} />
              账号与通用
            </Menu.Item>
            <Menu.Item onClick={() => go('settings/proxy')}>
              <Cable size={16} />
              网络代理
            </Menu.Item>
            <Menu.Separator className="menu-rule" />
            <Menu.Item onClick={logout}>
              <LockKeyhole size={16} />
              锁定管理页
            </Menu.Item>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}
export function Mast({ go, route, settings, fromLogin, back, identity, logout }) {
  const prefs = route.startsWith('settings/');
  return (
    <header className={'masthead' + (prefs ? ' is-prefs' : '')}>
      <div className="mast-inner">
        <button
          className="brand-home"
          aria-label={prefs ? 'Telegram 下载器主页' : '回到全部任务'}
          onClick={prefs ? back : () => go('all')}
        >
          <Brand />
        </button>
        {prefs ? (
          <button className="back-link" onClick={back}>
            <ArrowLeft size={16} />
            {fromLogin ? '返回登录' : '返回任务'}
          </button>
        ) : (
          <TaskTabs {...{ route, go }} />
        )}
        <div className="mast-actions">
          {!prefs && (
            <>
              <button className="net-link" aria-label="网络代理" onClick={() => go('settings/proxy')}>
                <Cable size={14} aria-hidden="true" />
                {labelProxy(settings.proxy)}
                <span className="port">
                  {settings.proxy.scheme !== 'direct' ? ' · ' + settings.proxy.port : ''}
                </span>
              </button>
              <span className="mast-divider" />
              <Tip label="设置">
                <button
                  className="mast-settings"
                  aria-label="设置"
                  onClick={() => go('settings/account')}
                >
                  <Settings size={19} />
                </button>
              </Tip>
            </>
          )}
          <Account {...{ go, fromLogin, identity, logout }} />
        </div>
      </div>
    </header>
  );
}
export function PreferencesNav({ route, go }) {
  return (
    <aside className="pref-rail">
      <h2>设置</h2>
      <nav aria-label="设置菜单">
        {pages.map(([key, label, Icon]) => (
          <button
            key={key}
            onClick={() => go('settings/' + key)}
            aria-current={route === 'settings/' + key ? 'page' : undefined}
          >
            <Icon size={17} />
            {label}
          </button>
        ))}
      </nav>
    </aside>
  );
}
export function Feedback({ notice, notify, resume }) {
  const [hover, set] = useState(false);
  const text = notice?.text || notice;
  useEffect(() => {
    if (!notice) set(false);
  }, [notice]);
  useEffect(() => {
    if (!notice || hover) return;
    let remaining = notice?.jobId ? 5200 : 3000,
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
      <div
        className={'notice' + (notice ? ' shown' : '')}
        onPointerEnter={(e) => {
          if (e.pointerType === 'mouse') set(true);
        }}
        onPointerLeave={() => set(false)}
        onFocus={() => set(true)}
        onBlur={() => set(false)}
        inert={!notice}
      >
        <CheckCircle2 size={17} />
        <span role="status" aria-live="polite" aria-atomic="true">
          {text}
        </span>
        {resume && (
          <button
            className="recover"
            aria-label="继续刚才暂停的任务"
            onClick={() => {
              set(false);
              resume();
            }}
          >
            继续
          </button>
        )}
        <IconButton
          label="收起提示"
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
