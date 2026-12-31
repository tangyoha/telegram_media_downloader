import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Tooltip } from '@base-ui/react/tooltip';
import { Mast, Feedback, useInputMode } from './Chrome';
import { useScrollbars } from './scrollbars';
import { LockKeyhole } from 'lucide-react';
import { Confirm } from './Controls';
import { useTaskQueue } from './useTaskQueue';
import { pages } from './Settings';
import { SettingsDialog, phoneLayout } from './SettingsDialog';
import { ProxyDialog, cleanProxy } from './Proxy';
import Auth, { Unlock } from './Auth';
import { useQrLogin } from './useQrLogin';
import Tasks from './Tasks';
import { hasDiff } from './settingsModel';
import { taskKinds } from './jobs';
import { api } from './api';
import { LanguageProvider, useI18n } from './I18n';
import { dropGhosts, vanishes } from './motion';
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
import './prefs.css';
import './feel.css';
const appRoot = document.getElementById('app');
// The launch ticket is never a route, a query parameter or a stored password.
let launchTicket = location.hash.match(/^#setup\/([\w-]{43})$/)?.[1];
if (location.hash.startsWith('#setup/')) history.replaceState(null, '', location.pathname);
const first = appRoot.dataset.start || 'login';
const parseRoute = () => {
  const [page, child] = location.hash.slice(1).split('/');
  if (page === 'login') return { page };
  if (page === 'settings')
    return { page, child: pages.some(([p]) => p === child) ? child : 'account', list: !child };
  if (page === 'tasks') return { page, child: taskKinds.includes(child) ? child : 'all' };
  if (first === 'login') return { page: first };
  return { page: first, child: first === 'settings' ? 'account' : 'all' };
};
const initial = parseRoute();
const path = (r) => '#' + r.page + (r.child && !r.list ? '/' + r.child : '');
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
    [guard, setGuard] = useState(false),
    [phase, setPhase] = useState('idle'),
    [exit, exiting] = useState(false),
    [error, showError] = useState(''),
    [toast, say] = useState(''),
    [disconnected, offline] = useState(false);
  useInputMode();
  useScrollbars();
  const lastKind = useRef(initial.page === 'tasks' ? initial.child : 'all'),
    lastPage = useRef('account'),
    session = useRef(0),
    generation = useRef(0),
    working = useRef(false),
    latest = useRef(null);
  const settings = config?.settings,
    signed = state?.phase === 'connected',
    identity = state?.account,
    dirty = settings && hasDiff(draft, settings),
    feedback = describe(error),
    prefs = route.page === 'settings',
    kind = route.page === 'tasks' ? route.child : lastKind.current,
    noticeText = toast ? t(toast.key, { ...toast, kind: kindLabels[toast.kind] }) : '';
  latest.current = draft;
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
    enabled: signed && route.page !== 'login' && visible && !disconnected && !exit,
    guard: attempt,
    offline,
    notify,
    toast,
    route,
    navigate: (next) => applyNav(next),
  });
  function load(c) {
    setConfig(c);
    change(c.settings);
    ask(false);
    showError('');
    setPhase('idle');
  }
  function applyNav(next, push = true) {
    openQuick(false);
    showError('');
    if (next.page === 'tasks') lastKind.current = next.child;
    if (next.page === 'settings') lastPage.current = next.child;
    else {
      ask(false);
      setGuard(false);
      setPhase('idle');
    }
    if (location.hash !== path(next)) history[push ? 'pushState' : 'replaceState'](null, '', path(next));
    routeTo(next);
  }
  const parent = () => (signed ? { page: 'tasks', child: lastKind.current } : { page: 'login' });
  function lock() {
    generation.current++;
    session.current++;
    lastKind.current = 'all';
    setConfig(null);
    change(null);
    updateState(null);
    setFresh(false);
    queue.leave(true);
    exiting(false);
    offline(false);
    say('');
    applyNav({ page: 'login' }, false);
    setAvailable(false);
  }
  // A signed-out queue belongs to the previous sign-in, even when nobody locked the page.
  const wasSigned = useRef(false);
  useEffect(() => {
    if (wasSigned.current && !signed) queue.leave(true);
    wasSigned.current = signed;
  }, [signed]);
  const denied = (e) => ['csrf', 'unlock_required'].includes(e.message);
  function expired(e) {
    lock();
    void bootstrap(undefined, e.message);
  }
  // Queue writes run beside settings and sign-in writes. Each task guards itself, so
  // pausing one download never locks the rest of the page.
  async function attempt(fn) {
    const id = session.current;
    try {
      return await fn();
    } catch (e) {
      if (denied(e) && id === session.current) expired(e);
      throw e;
    }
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
      let delay = prefs && !signed ? 3500 : 1000;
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
          // The queue keeps moving behind the settings window.
          if (s.phase === 'connected' && route.page !== 'login') {
            const ticket = queue.ticket();
            const tasks = await api('tasks', undefined, controller.signal);
            if (!current() || document.hidden) return;
            queue.accept(tasks, ticket);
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
    // Opening settings or changing the task type keeps the current snapshot.
    if (route.page !== 'login' && queue.ready) timer = setTimeout(read, 1000);
    else read();
    return () => {
      live = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, [config, busy, route.page, visible, wake]);
  useEffect(() => {
    if (!config) return;
    if ((signed && route.page === 'login') || (!signed && route.page === 'tasks'))
      applyNav(parent(), false);
  }, [signed, route.page, !!config]);
  function discard() {
    change(settings);
    ask(false);
    showError('');
    setGuard(false);
    setPhase('idle');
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
  // Another tab may have saved since this page loaded. Never replace a draft in progress.
  const untouched = useRef(true);
  untouched.current = !dirty;
  const known = useRef();
  known.current = config?.revision;
  async function sync() {
    const id = session.current,
      revision = known.current;
    try {
      const latest = await attempt(() => api('settings'));
      // A save or a lock in the meantime makes this answer older than what is on screen.
      if (id !== session.current || revision !== known.current) return;
      if (untouched.current && !working.current) load(latest);
    } catch {
      // The cached settings stay editable. Saving still checks the revision.
    }
  }
  async function nav(next, push = true) {
    if (working.current) return;
    if (next.page !== 'settings' && prefs && dirty) {
      setGuard(true);
      return;
    }
    if (next.page === 'settings' && !prefs) {
      if (signed) {
        applyNav(next, push);
        void sync();
        return;
      }
      if (!push) history.replaceState(null, '', path(route));
      return configure(() => applyNav(next, push));
    }
    applyNav(next, push);
  }
  const go = (page, child) => nav({ page, child });
  // Return to the category that was open last. A phone starts from the list instead.
  const openSettings = (child) =>
    nav({ page: 'settings', child: child || lastPage.current, list: !child && phoneLayout() });
  const closeSettings = (force) => (force ? applyNav(parent(), false) : nav(parent(), false));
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
  function commit(patch, closing = false) {
    return perform(async () => {
      if (!Object.keys(patch).length) {
        discard();
        if (closing) applyNav(parent(), false);
        return;
      }
      const saved = await api('settings', { revision: config.revision, patch });
      // Typed while the save was running, so not part of it. It stays as an unsaved change.
      const newer = Object.entries(latest.current).filter(([key, value]) => hasDiff(value, draft[key]));
      const leaving = closing && !newer.length;
      load(saved);
      if (newer.length) change({ ...saved.settings, ...Object.fromEntries(newer) });
      setPhase('saved');
      if (!signed && ['proxy', 'appId', 'apiHash'].some((key) => key in patch)) qr.allow();
      notify({ key: saved.restart ? 'notice.restart' : 'notice.saved', quiet: prefs && !leaving });
      if (leaving) applyNav(parent(), false);
    });
  }
  async function save(close = false) {
    if (working.current) return false;
    if (validateTo()) {
      setGuard(false);
      return false;
    }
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
    setPhase('saving');
    const ok = await commit(patch, close);
    if (!ok) {
      setPhase('failed');
      setGuard(false);
    }
    return ok;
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
    const press = (e) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey || !settings || !state) return;
      if (e.key === ',' && !prefs && !document.querySelector('dialog[open],[role=dialog]')) {
        e.preventDefault();
        openSettings();
      } else if (e.key.toLowerCase() === 's' && prefs) {
        e.preventDefault();
        if (dirty && document.querySelectorAll('dialog[open]').length === 1) void save();
      }
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  });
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
  // Start at the heading of each new view. Closing the settings returns to the control before it.
  const view = config && route.page !== 'login' ? kind : null;
  const shownView = useRef(null);
  useEffect(() => {
    if (shownView.current === view) return;
    shownView.current = view;
    if (view && !prefs) document.querySelector('main h1')?.focus({ preventScroll: true });
  }, [view, prefs]);
  const locked = !settings || !state;
  useLayoutEffect(() => {
    if (locked) dropGhosts();
  }, [locked]);
  if (locked)
    return (
      <Unlock
        key={!available && feedback ? 'reconnect' : passwordMode}
        {...{ busy, available, feedback, passwordMode }}
        retry={() => bootstrap()}
        unlock={bootstrap}
        clearError={() => showError('')}
      />
    );
  const queueUp = signed && route.page !== 'login';
  return (
    <>
      {queueUp ? (
        <div className="workspace task-page">
          <Mast
            {...{ settings, identity, logout, openSettings }}
            route={kind}
            go={(target) => go('tasks', target)}
          />
          <Tasks
            kind={kind}
            covered={prefs}
            {...{ queue, settings, notify, noticeText: toast?.quiet ? '' : noticeText }}
            syncMessage={disconnected ? (queue.delayed ? t('notice.sync') : t('notice.reconnect')) : ''}
            goSettings={openSettings}
          />
        </div>
      ) : (
        <Auth
          {...{ state, logout, busy, qr }}
          feedback={prefs ? '' : feedback}
          fresh={visible && fresh && !disconnected}
          clearError={() => showError('')}
          proxy={settings.proxy}
          act={doLogin}
          openProxy={proxyOpen}
          settings={() => openSettings()}
        />
      )}
      {prefs && (
        <SettingsDialog
          {...{ identity, busy, feedback, signed, logout, dirty, phase, guard, setGuard, discard, save }}
          route={route}
          serverYaml={config.yaml}
          restart={config.restart}
          conflict={error === 'config_conflict'}
          reload={refresh}
          s={draft}
          saved={settings}
          engine={signed ? queue.engine : null}
          update={(patch) => {
            showError('');
            setPhase('idle');
            setGuard(false);
            change((d) => ({ ...d, ...patch }));
          }}
          pageChange={(child) => applyNav({ page: 'settings', child }, !!route.list)}
          showList={() => applyNav({ page: 'settings', child: route.child, list: true }, false)}
          close={closeSettings}
          issue={attempted ? validate(draft, settings) : null}
        />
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
            if (working.current) return;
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
      {exit && (
        <Confirm
          title={t('lock.title')}
          label={t('lock.action')}
          icon={LockKeyhole}
          busy={busy}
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
        <div className="network-notice" role="alert" ref={vanishes}>
          <span>{queue.delayed ? t('notice.sync') : t('notice.reconnect')}</span>
          <button type="button" onClick={() => setWake((n) => n + 1)}>
            {t('notice.retryNow')}
          </button>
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
