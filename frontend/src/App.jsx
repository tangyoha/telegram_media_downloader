import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  ArrowLeft,
  CheckCircle2,
  ChevronRight,
  ListChecks,
  Menu,
  Settings as Gear,
  UserRound,
  LogOut,
} from 'lucide-react';
import { Brand, Modal, Confirm, IconButton, NetworkIcon } from './Controls';
import { SettingsContent, pages } from './Settings';
import { ProxyDialog, cleanProxy } from './Proxy';
import Auth, { Unlock } from './Auth';
import { useQrLogin } from './useQrLogin';
import Tasks, { blankFilter } from './Tasks';
import { kinds } from './JobDialogs';
import { validate, hasDiff, labelProxy } from './settingsModel';
import { kindName } from './jobs';
import { api, describe } from './api';
import './ui.css';
import './shell.css';
import './auth.css';
import './tasks.css';
import './live.css';
const appRoot = document.getElementById('app');
const first = appRoot.dataset.start || 'login';
const parseRoute = () => {
  const [page, child] = location.hash.slice(1).split('/');
  if (page === 'login') return { page };
  if (page === 'settings') return { page, child: pages.some(([p]) => p === child) ? child : 'account' };
  if (page === 'tasks') return { page, child: Object.hasOwn(kindName, child) ? child : 'all' };
  if (first === 'login') return { page: first };
  return { page: first, child: first === 'settings' ? 'account' : 'all' };
};
const initial = parseRoute();
const path = (r) => '#' + r.page + (r.child ? '/' + r.child : '');
function SideNav({ settings, route, go, items, signed, account, logout, back, identity }) {
  const prefs = route.page === 'settings';
  return (
    <div className="sidebar-body">
      <Brand />
      <div className="side-scroll">
        {prefs ? (
          <>
            <button className="nav-item rail-back" onClick={back}>
              <ArrowLeft />
              {signed ? '返回任务' : '返回登录'}
            </button>
            <div className="side-rule" />
            <nav className="nav-list" aria-label="设置分区">
              {pages.map(([key, text, I]) => (
                <button
                  className="nav-item"
                  key={key}
                  aria-current={route.child === key ? 'page' : undefined}
                  onClick={() => go('settings', key)}
                >
                  <I />
                  {text}
                </button>
              ))}
            </nav>
          </>
        ) : (
          <>
            <nav className="nav-list" aria-label="任务类型">
              {[['all', '全部任务', ListChecks], ...kinds].map(([key, text, I]) => (
                <button
                  className="nav-item"
                  key={key}
                  aria-current={route.child === key ? 'page' : undefined}
                  onClick={() => go('tasks', key)}
                >
                  <I />
                  {text}
                  <span className="side-count">
                    {items.filter((j) => key === 'all' || j.kind === key).length}
                  </span>
                </button>
              ))}
            </nav>
            <div className="side-rule" />
            <button className="nav-item" onClick={() => go('settings', 'account')}>
              <Gear />
              设置
            </button>
          </>
        )}
      </div>
      <div className="side-bottom">
        {!prefs && (
          <button
            className="connection"
            onClick={() => go('settings', 'proxy')}
            aria-label="打开网络代理设置"
          >
            <NetworkIcon proxy={settings.proxy} size={18} />
            <span>
              {labelProxy(settings.proxy)}
              {settings.proxy.scheme !== 'direct' && ' · ' + settings.proxy.port}
            </span>
            <ChevronRight size={16} />
          </button>
        )}
        <div className="user-block">
          <button className="user-link" onClick={account}>
            <span className="avatar">
              <UserRound size={21} />
            </span>
            <span>
              {signed ? identity?.name : '尚未登录'}
              <small>{signed ? '已连接' : '待登录'}</small>
            </span>
          </button>
          <IconButton icon={LogOut} label="锁定管理页" onClick={logout} />
        </div>
      </div>
    </div>
  );
}

function App() {
  const [route, routeTo] = useState(initial),
    [state, updateState] = useState(null),
    [config, setConfig] = useState(null),
    [draft, change] = useState(null),
    [attempted, ask] = useState(false),
    [available, setAvailable] = useState(false),
    [jobs, setJobs] = useState({ items: [], samples: [], paused: false }),
    [filter, setFilter] = useState(blankFilter),
    [busy, setBusy] = useState(false),
    [mobile, expand] = useState(false),
    [quick, openQuick] = useState(false),
    [visible, setVisible] = useState(() => !document.hidden),
    [fresh, setFresh] = useState(false),
    [leave, leaving] = useState(null),
    [exit, exiting] = useState(false),
    [error, showError] = useState(''),
    [toast, say] = useState(''),
    [disconnected, offline] = useState(false);
  const timeout = useRef(),
    lastKind = useRef('all'),
    generation = useRef(0),
    working = useRef(false);
  const settings = config?.settings,
    signed = state?.phase === 'connected',
    identity = state?.account,
    dirty = settings && hasDiff(draft, settings),
    feedback = describe(error);
  const qr = useQrLogin({
    state, busy, feedback, perform, updateState,
    enabled: !!settings?.appId && settings.hasApiHash && route.page === 'login' &&
      visible && fresh && !disconnected && !exit && !quick,
    editing: !!config && !signed && (quick || route.page === 'settings'),
  });
  const notify = (msg) => {
    say(msg);
    clearTimeout(timeout.current);
    timeout.current = setTimeout(() => say(''), 3000);
  };
  function load(c) {
    setConfig(c);
    change(c.settings);
    ask(false);
    showError('');
  }
  function applyNav(next, push = true) {
    expand(false);
    openQuick(false);
    showError('');
    if (next.page === 'tasks') {
      lastKind.current = next.child;
      if (route.child !== next.child) setFilter(blankFilter);
    }
    if (next.page !== 'settings') ask(false);
    if (location.hash !== path(next)) history[push ? 'pushState' : 'replaceState'](null, '', path(next));
    routeTo(next);
  }
  const parent = () => (signed ? { page: 'tasks', child: lastKind.current } : { page: 'login' });
  function lock() {
    generation.current++;
    lastKind.current = 'all';
    setConfig(null);
    change(null);
    updateState(null);
    setFresh(false);
    setJobs({ items: [], samples: [], paused: false });
    setFilter(blankFilter);
    exiting(false);
    leaving(null);
    offline(false);
    clearTimeout(timeout.current);
    say('');
    applyNav({ page: 'login' }, false);
    setAvailable(false);
  }
  const denied = (e) => ['csrf', 'unlock_required'].includes(e.message);
  function expired(e) {
    lock();
    void bootstrap(undefined, e.message);
  }
  async function perform(fn) {
    if (working.current) return false;
    working.current = true;
    const generationId = ++generation.current;
    let expiredError;
    setBusy(true);
    showError('');
    try {
      await fn();
      if (generationId !== generation.current) return false;
      offline(false);
      return true;
    } catch (e) {
      if (denied(e)) expiredError = e;
      else if (generationId === generation.current) showError(e.message);
      return false;
    } finally {
      working.current = false;
      setBusy(false);
      if (expiredError) expired(expiredError);
    }
  }
  async function bootstrap(password, notice) {
    await perform(async () => {
      const info = await api(
        password === undefined ? 'session' : 'unlock',
        password === undefined ? undefined : { password },
      );
      if (!info.authenticated) {
        setAvailable(true);
        if (notice) showError(notice);
        return;
      }
      setAvailable(false);
      const [s, c] = await Promise.all([api('state'), api('settings')]);
      setAvailable(true);
      if (password !== undefined) qr.reset();
      updateState(s);
      setFresh(!document.hidden);
      load(c);
    });
  }
  useEffect(() => {
    bootstrap();
  }, []);
  useEffect(() => {
    function visibility() {
      // Never render a pre-suspend QR while the tab rechecks the server.
      setFresh(false);
      setVisible(!document.hidden);
    }
    document.addEventListener('visibilitychange', visibility);
    return () => document.removeEventListener('visibilitychange', visibility);
  }, []);
  useEffect(() => {
    if (!config || busy || !visible) return;
    let live = true,
      timer;
    const controller = new AbortController();
    const snapshot = generation.current;
    const current = () => live && snapshot === generation.current;
    async function read() {
      if (!current()) return;
      let delay = route.page === 'settings' ? 3500 : 1000;
      try {
        if (!document.hidden) {
          const s = await api('state', undefined, controller.signal);
          if (!current()) return;
          if (document.hidden) return;
          updateState(s);
          setFresh(true);
          // Only poll the local coordinator more often while the first or
          // next code is imminent. Rust alone contacts Telegram for renewal.
          const left = s.expires - s.serverTime;
          if (s.phase === 'starting' || (s.phase === 'qr' && left < 1 && left > -3)) delay = 250;
          if (s.phase === 'connected' && route.page === 'tasks') {
            const tasks = await api('tasks', undefined, controller.signal);
            if (!current()) return;
            setJobs({ ...tasks, items: tasks.jobs });
          }
          offline(false);
        }
      } catch (e) {
        if (!current()) return;
        if (denied(e)) {
          expired(e);
          return;
        }
        offline(true);
      }
      if (current()) timer = setTimeout(read, delay);
    }
    read();
    return () => {
      live = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, [config, busy, route.page, visible]);
  useEffect(() => {
    if (!config) return;
    if ((signed && route.page === 'login') || (!signed && route.page === 'tasks')) applyNav(parent(), false);
  }, [signed, route.page, !!config]);
  function discard() {
    change(settings);
    ask(false);
    showError('');
  }
  function doLogin(packet) {
    return perform(async () => {
      const proof = state.attempt ? { attempt: state.attempt, step: state.step } : {};
      updateState(await api('login', { ...packet, ...proof }));
    });
  }
  function configure(show) {
    async function open(signal) {
      load(await api('settings', undefined, signal));
      show();
    }
    return perform(() => signed ? open() : qr.beginEdit(open));
  }
  const refresh = () => perform(async () => load(await api('settings')));
  const proxyOpen = () => configure(() => openQuick(true));
  async function nav(next, push = true) {
    if (working.current) return;
    expand(false);
    if (next.page !== 'settings' && route.page === 'settings' && dirty) {
      leaving(next);
      return;
    }
    if (next.page === 'settings' && route.page !== 'settings') {
      if (!push) history.replaceState(null, '', path(route));
      return configure(() => applyNav(next, push));
    }
    applyNav(next, push);
  }
  const go = (page, child) => nav({ page, child });
  const back = () => nav(parent());
  const logout = () => {
    expand(false);
    exiting(true);
  };
  const logoutDone = () =>
    perform(async () => {
      await api('logout', {});
      lock();
      setAvailable(true);
    });
  function validateTo() {
    showError('');
    const issue = validate(draft, settings);
    ask(!!issue);
    if (issue && issue[0] !== route.child) applyNav({ page: 'settings', child: issue[0] });
    return issue;
  }
  function commit(patch) {
    return perform(async () => {
      if (!Object.keys(patch).length) {
        discard();
        return;
      }
      const saved = await api('settings', { revision: config.revision, patch });
      load(saved);
      if (!signed && ['proxy', 'appId', 'apiHash'].some((key) => key in patch)) qr.allow();
      notify(saved.restart ? '已保存，请重启下载器以应用更改' : '设置已保存');
    });
  }
  async function save() {
    if (validateTo()) return false;
    const edited = { ...draft };
    for (const key of ['remote', 'save']) if (edited[key] !== settings[key]) edited[key] = edited[key].trim();
    if (hasDiff(edited.proxy, settings.proxy)) edited.proxy = cleanProxy(edited.proxy);
    const patch = Object.fromEntries(
      Object.entries(edited).filter(
        ([k, v]) => hasDiff(settings[k], v) && (!['apiHash', 'botToken', 'webSecret'].includes(k) || v),
      ),
    );
    return commit(patch);
  }
  async function dispatch(data, create = false) {
    return perform(async () => {
      await api(create ? 'tasks' : 'tasks/control', data);
      showError('');
    });
  }
  useEffect(() => {
    const pop = () => {
      if (!config || !state || working.current) {
        history.replaceState(null, '', path(route));
        return;
      }
      const next = parseRoute();
      if (
        (next.page === 'tasks' && !signed) ||
        (dirty && route.page === 'settings' && next.page !== 'settings')
      )
        history.replaceState(null, '', path(route));
      if (next.page === 'tasks' && !signed) return;
      nav(next, false);
    };
    const before = (event) => {
      if (dirty) {
        event.preventDefault();
        event.returnValue = '';
      }
    };
    window.addEventListener('popstate', pop);
    window.addEventListener('beforeunload', before);
    return () => {
      window.removeEventListener('popstate', pop);
      window.removeEventListener('beforeunload', before);
    };
  }, [route, dirty, signed, !!config, !!state, state?.attempt, state?.step]);
  useEffect(() => {
    if (state && route.page === 'login' && !quick && !exit) showError('');
  }, [state?.phase, state?.attempt, state?.step, state?.error]);
  useEffect(() => {
    document.title =
      (!config ? '管理页' : route.page === 'login' ? '登录' : route.page === 'tasks' ? '任务进度' : '设置') +
      ' · Telegram Media Downloader';
    window.scrollTo(0, 0);
    if (route.page !== 'login') document.querySelector('main h1')?.focus({ preventScroll: true });
  }, [route.page, route.child, !!config]);
  if (!settings || !state)
    return <Unlock {...{ busy, available, feedback }} retry={() => bootstrap()} unlock={bootstrap} />;
  const sidebar = (
    <SideNav
      {...{ settings, route, go, signed, logout, back, identity }}
      items={jobs.items}
      account={() => go('settings', 'account')}
    />
  );
  return (
    <>
      {route.page === 'login' || (route.page === 'tasks' && !signed) ? (
        <Auth
          {...{ state, logout, busy, feedback, qr }}
          fresh={visible && fresh && !disconnected}
          clearError={() => showError('')}
          proxy={settings.proxy}
          act={doLogin}
          openProxy={proxyOpen}
          settings={() => go('settings', 'account')}
        />
      ) : (
        <div className={'workspace ' + route.page + '-space'}>
          <aside className="sidebar">{sidebar}</aside>
          <header className="mobile-header">
            <IconButton icon={Menu} label="打开导航" onClick={() => expand(true)} />
            <Brand />
            {route.page === 'tasks' ? (
              <IconButton label="设置" icon={Gear} onClick={() => go('settings', 'account')} />
            ) : (
              <IconButton label={signed ? '返回任务' : '返回登录'} icon={ArrowLeft} onClick={back} />
            )}
          </header>
          {mobile && (
            <Modal
              title={route.page === 'tasks' ? '任务导航' : '设置分区'}
              kind="drawer"
              onClose={() => expand(false)}
            >
              {sidebar}
            </Modal>
          )}
          <main className="workspace-main">
            {route.page === 'tasks' ? (
              <>
                <div className="mobile-kinds">
                  {[['all', '全部'], ...kinds].map(([k, t]) => (
                    <button key={k} aria-pressed={k === route.child} onClick={() => go('tasks', k)}>
                      {t}
                    </button>
                  ))}
                </div>
                <Tasks
                  kind={route.child}
                  state={jobs}
                  dispatch={dispatch}
                  settings={settings}
                  filter={filter}
                  patch={(patch) => setFilter((prev) => ({ ...prev, ...patch }))}
                  changeKind={(k) => go('tasks', k)}
                  notify={notify}
                  busy={busy}
                  feedback={feedback}
                  clearError={() => showError('')}
                />
              </>
            ) : (
              <>
                <SettingsContent
                  identity={identity}
                  serverYaml={config.yaml}
                  restart={config.restart}
                  busy={busy}
                  feedback={feedback}
                  reload={refresh}
                  page={route.child}
                  s={draft}
                  update={(patch) => {
                    showError('');
                    change((d) => ({ ...d, ...patch }));
                  }}
                  signed={signed}
                  login={back}
                  logout={logout}
                  dirty={dirty}
                  save={save}
                  cancel={discard}
                  pageChange={(k) => go('settings', k)}
                  issue={attempted ? validate(draft, settings) : null}
                />
              </>
            )}
          </main>
        </div>
      )}

      {quick && (
        <ProxyDialog
          key={config.revision}
          value={settings.proxy}
          reload={refresh}
          conflict={error === 'config_conflict'}
          clearError={() => showError('')}
          busy={busy}
          error={feedback}
          close={() => {
            openQuick(false);
            showError('');
          }}
          save={async (p) => {
            const proxy = cleanProxy(p);
            if (!hasDiff(settings.proxy, proxy) || (await commit({ proxy }))) openQuick(false);
          }}
          full={(p) => {
            change({ ...settings, proxy: p });
            applyNav({ page: 'settings', child: 'proxy' });
          }}
        />
      )}
      {leave && (
        <Confirm
          title="保存本次更改？"
          close={() => leaving(null)}
          label="保存并离开"
          extra={
            <button
              className="btn plain"
              onClick={() => {
                discard();
                leaving(null);
                applyNav(leave);
              }}
            >
              放弃更改
            </button>
          }
          confirm={async () => {
            leaving(null);
            if (await save()) applyNav(leave);
          }}
        >
          设置中还有未保存的更改。保存后会更新 config.yaml。
        </Confirm>
      )}
      {exit && (
        <Confirm
          title="锁定管理页？"
          label="锁定"
          close={() => {
            exiting(false);
            showError('');
          }}
          confirm={logoutDone}
        >
          当前浏览器将需要重新解锁。{dirty ? '未保存的设置将丢失。' : ''}后台下载和已经保存的 Telegram
          登录不受影响。
          {feedback && <span className="form-error">{feedback}</span>}
        </Confirm>
      )}
      {disconnected && (
        <div className="network-notice" role="alert">
          暂时无法连接下载器，正在重试…
        </div>
      )}
      <div className={'toast' + (toast ? ' show' : '')} role="status" aria-live="polite">
        {toast && (
          <>
            <CheckCircle2 size={17} />
            {toast}
          </>
        )}
      </div>
    </>
  );
}
createRoot(appRoot).render(<App />);
