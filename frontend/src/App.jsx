import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Tooltip } from '@base-ui/react/tooltip';
import { Mast, PreferencesNav, Feedback, useInputMode } from './Chrome';
import { Confirm } from './Controls';
import { useTaskQueue } from './useTaskQueue';
import { SettingsContent, pages } from './Settings';
import { ProxyDialog, cleanProxy } from './Proxy';
import Auth, { Unlock } from './Auth';
import { useQrLogin } from './useQrLogin';
import Tasks from './Tasks';
import { hasDiff } from './settingsModel';
import { taskKinds } from './jobs';
import { api } from './api';
import { LanguageProvider, useI18n } from './I18n';
import './ui.css';
import './settings-base.css';
import './theme.css';
import './auth.css';
import './details.css';
import './studio.css';
import './tasks.css';
import './mobile.css';
import './interactions.css';
import './live.css';
import './language.css';
const appRoot = document.getElementById('app');
// The launch ticket is never a route, a query parameter or a stored password.
let launchTicket = location.hash.match(/^#setup\/([\w-]{43})$/)?.[1];
if (location.hash.startsWith('#setup/')) history.replaceState(null, '', location.pathname);
const first = appRoot.dataset.start || 'login';
const parseRoute = () => {
  const [page, child] = location.hash.slice(1).split('/');
  if (page === 'login') return { page };
  if (page === 'settings') return { page, child: pages.some(([p]) => p === child) ? child : 'account' };
  if (page === 'tasks') return { page, child: taskKinds.includes(child) ? child : 'all' };
  if (first === 'login') return { page: first };
  return { page: first, child: first === 'settings' ? 'account' : 'all' };
};
const initial = parseRoute();
const path = (r) => '#' + r.page + (r.child ? '/' + r.child : '');
function App() {
  const {
    t,
    describe,
    jobs: { kindLabels },
    settingsText: { validate },
  } = useI18n();

  const [route, routeTo] = useState(initial),
    [state, updateState] = useState(null),
    [config, setConfig] = useState(null),
    [draft, change] = useState(null),
    [attempted, ask] = useState(false),
    [available, setAvailable] = useState(false),
    [passwordMode, setPasswordMode] = useState(launchTicket ? 'setup' : 'unlock'),
    [busy, setBusy] = useState(false),
    [quick, openQuick] = useState(false),
    [wake, setWake] = useState(0),
    [visible, setVisible] = useState(() => !document.hidden),
    [fresh, setFresh] = useState(false),
    [leave, leaving] = useState(null),
    [exit, exiting] = useState(false),
    [error, showError] = useState(''),
    [toast, say] = useState(''),
    [disconnected, offline] = useState(false);
  useInputMode();
  const lastKind = useRef('all'),
    generation = useRef(0),
    working = useRef(false);
  const settings = config?.settings,
    signed = state?.phase === 'connected',
    identity = state?.account,
    dirty = settings && hasDiff(draft, settings),
    feedback = describe(error),
    noticeText = toast ? t(toast.key, { kind: kindLabels[toast.kind], channel: toast.channel }) : '';
  const qr = useQrLogin({
    state,
    busy,
    hasError: !!error,
    perform,
    updateState,
    enabled:
      !!settings?.appId &&
      settings.hasApiHash &&
      route.page === 'login' &&
      visible &&
      fresh &&
      !disconnected &&
      !exit &&
      !quick,
    editing: !!config && !signed && (quick || route.page === 'settings'),
  });
  const notify = say;
  const queue = useTaskQueue({
    enabled: signed && route.page === 'tasks' && visible && !busy && !disconnected && !exit,
    perform,
    offline,
    notify,
    toast,
    route,
    navigate: (next) => applyNav(next, true, true),
  });
  function load(c) {
    setConfig(c);
    change(c.settings);
    ask(false);
    showError('');
  }
  function applyNav(next, push = true, fromReceipt = false) {
    openQuick(false);
    showError('');
    if (!fromReceipt && route.page === 'tasks' && path(next) !== path(route))
      queue.leave(next.page !== 'tasks');
    if (next.page === 'tasks') lastKind.current = next.child;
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
    queue.leave(true);
    exiting(false);
    leaving(null);
    offline(false);
    say('');
    applyNav({ page: 'login' }, false);
    setAvailable(false);
  }
  const denied = (e) => ['csrf', 'unlock_required'].includes(e.message);
  function expired(e) {
    lock();
    void bootstrap(undefined, e.message);
  }
  async function perform(fn, clearOffline = true) {
    if (working.current) return false;
    working.current = true;
    const generationId = ++generation.current;
    let expiredError;
    setBusy(true);
    showError('');
    try {
      await fn();
      if (generationId !== generation.current) return false;
      if (clearOffline) offline(false);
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
      let info;
      try {
        if (password === undefined) {
          info = await api('session');
          if (launchTicket && !info.authenticated && !info.setup)
            info = await api('setup', { ticket: launchTicket });
          launchTicket = undefined;
        } else {
          info = await api(passwordMode === 'setup' ? 'setup' : 'unlock', { password });
        }
      } catch (e) {
        if (e.message === 'setup_expired') {
          launchTicket = undefined;
          setPasswordMode('unlock');
          setAvailable(true);
        }
        throw e;
      }
      if (!info.authenticated) {
        setPasswordMode(info.setup ? 'setup' : info.setupPending ? 'pending' : 'unlock');
        setAvailable(true);
        if (notice) showError(notice);
        return;
      }
      setAvailable(false);
      const [s, c] = await Promise.all([api('state'), api('settings')]);
      setPasswordMode('unlock');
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
      queue.visibility();
      setWake((n) => n + 1);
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
            if (!current() || document.hidden) return;
            queue.accept(tasks);
          }
          offline(false);
        }
      } catch (e) {
        if (!current()) return;
        if (denied(e)) {
          expired(e);
          return;
        }
        queue.stale();
        offline(true);
      }
      if (current()) timer = setTimeout(read, delay);
    }
    // A successful write has just refreshed this whole queue, even if its
    // receipt navigated to another type. Resume normal polling one tick later.
    if (route.page === 'tasks' && queue.ready) timer = setTimeout(read, 1000);
    else read();
    return () => {
      live = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, [config, busy, route.page, route.child, visible, wake]);
  useEffect(() => {
    if (!config) return;
    if ((signed && route.page === 'login') || (!signed && route.page === 'tasks'))
      applyNav(parent(), false);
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
    return perform(() => (signed ? open() : qr.beginEdit(open)));
  }
  const refresh = () => perform(async () => load(await api('settings')));
  const proxyOpen = () => configure(() => openQuick(true));
  async function nav(next, push = true) {
    if (working.current) return;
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
    if (working.current) return;
    showError('');
    notify('');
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
      notify({ key: saved.restart ? 'notice.restart' : 'notice.saved' });
    });
  }
  async function save() {
    if (validateTo()) return false;
    const edited = { ...draft };
    for (const key of ['remote', 'save'])
      if (edited[key] !== settings[key]) edited[key] = edited[key].trim();
    if (hasDiff(edited.proxy, settings.proxy)) edited.proxy = cleanProxy(edited.proxy);
    const patch = Object.fromEntries(
      Object.entries(edited).filter(
        ([k, v]) =>
          !['limits', 'prefetchLimit', 'connectionLimit', 'autoSchedule'].includes(k) &&
          hasDiff(settings[k], v) &&
          (!['apiHash', 'botToken', 'webSecret'].includes(k) || v),
      ),
    );
    return commit(patch);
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
    const page = !config
      ? 'nav.console'
      : route.page === 'login'
        ? 'nav.signIn'
        : route.page === 'tasks'
          ? 'nav.progress'
          : 'nav.settings';
    document.title = t(page) + ' · Telegram Media Downloader';
  }, [route.page, !!config, t]);
  useEffect(() => {
    window.scrollTo(0, 0);
    if (route.page !== 'login') document.querySelector('main h1')?.focus({ preventScroll: true });
  }, [route.page, route.child, !!config]);
  if (!settings || !state)
    return (
      <Unlock
        key={!available && feedback ? 'reconnect' : passwordMode}
        {...{ busy, available, feedback, passwordMode }}
        retry={() => bootstrap()}
        unlock={bootstrap}
        clearError={() => showError('')}
      />
    );
  const prefs = route.page === 'settings';
  const navProps = {
    route: prefs ? 'settings/' + route.child : route.child,
    go: (target) =>
      target.startsWith('settings/') ? go('settings', target.split('/')[1]) : go('tasks', target),
    settings,
    back,
    fromLogin: !signed,
    identity,
    logout,
  };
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
        <div className={'workspace' + (prefs ? ' settings-page' : ' task-page')}>
          <Mast {...navProps} />
          {prefs && <PreferencesNav {...navProps} />}
          {prefs ? (
            <main className="settings-space" id="main">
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
            </main>
          ) : (
            <Tasks
              key={route.child}
              kind={route.child}
              engine={queue.engine}
              ready={queue.ready}
              selection={queue.selection}
              dispatch={queue.dispatch}
              {...{ settings, busy, notify, noticeText }}
              feedback={exit ? '' : feedback}
              syncMessage={disconnected ? (queue.delayed ? t('notice.sync') : t('notice.reconnect')) : ''}
              clearError={() => showError('')}
              goSettings={(k) => go('settings', k)}
            />
          )}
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
          title={t('leave.title')}
          close={() => leaving(null)}
          label={t('leave.save')}
          extra={
            <button
              className="btn plain"
              onClick={() => {
                discard();
                leaving(null);
                applyNav(leave);
              }}
            >
              {t('common.discard')}
            </button>
          }
          confirm={async () => {
            leaving(null);
            if (await save()) applyNav(leave);
          }}
        >
          {t('leave.help')}
        </Confirm>
      )}
      {exit && (
        <Confirm
          title={t('lock.title')}
          label={t('lock.action')}
          disabled={busy}
          close={() => {
            if (working.current) return;
            exiting(false);
            showError('');
          }}
          confirm={logoutDone}
        >
          {t('lock.help')} {dirty && t('lock.unsaved')}
          {feedback && <span className="form-error">{feedback}</span>}
        </Confirm>
      )}
      {disconnected && (
        <div className="network-notice" role="alert">
          {queue.delayed ? t('notice.sync') : t('notice.reconnect')}
        </div>
      )}
      <Feedback notice={toast} text={noticeText} notify={notify} resume={queue.resume} />
    </>
  );
}
createRoot(appRoot).render(
  <Tooltip.Provider delay={430} closeDelay={0} timeout={300}>
    <LanguageProvider>
      <App />
    </LanguageProvider>
  </Tooltip.Provider>,
);
