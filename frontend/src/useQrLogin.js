import { useEffect, useRef, useState } from 'react';
import { api } from './api';

// Only a pause bit and a short-lived editor lease are shared. Authorization
// material, profile identifiers and login state stay out of browser storage.
const PAUSE = 'tmd.qr.paused';
const EDIT = 'tmd.qr.editing.';
const EDIT_TTL = 12000;
function read(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function write(key, value) {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch {
    // Private browsing can disable storage. The in-memory guard still applies.
  }
}

// Each open editor owns just its own ephemeral marker. Do not let closing
// the most recently opened editor clear an older tab's reservation.
function editorDeadline(prune = false) {
  let until = 0;
  const now = Date.now();
  try {
    for (let i = localStorage.length - 1; i >= 0; --i) {
      const key = localStorage.key(i);
      if (!key?.startsWith(EDIT)) continue;
      const value = Number(read(key));
      if (value > now && value <= now + EDIT_TTL) until = Math.max(until, value);
      else if (prune) write(key, null);
    }
  } catch {
    // Storage may be disabled. The server still enforces a single attempt.
  }
  return until;
}

async function withLoginLock(fn) {
  const signal = AbortSignal.timeout(7500);
  if (!navigator.locks) return fn(signal);
  // Hold this across the state read AND the POST. The server also checks
  // ownership and exclusivity, including for clients without Web Locks.
  try {
    return await navigator.locks.request('tmd.qr.start', { signal }, () => fn(signal));
  } catch (e) {
    if (e.name === 'TimeoutError' || e.name === 'AbortError') throw new Error('service_busy');
    throw e;
  }
}

export function useQrLogin({ state, enabled, editing, busy, hasError, perform, updateState }) {
  const [mode, setMode] = useState('qr');
  const [paused, setPaused] = useState(() => !!read(PAUSE));
  const [armed, arm] = useState(true);
  const [opening, setOpening] = useState(false);
  const [ended, setEnded] = useState(false);
  const [editUntil, setEditUntil] = useState(editorDeadline);
  const channel = useRef(null);
  const previous = useRef(null);
  const lease = useRef(null);
  const resumeScan = useRef(false);
  const blocked = useRef(paused);

  function setHold(value) {
    blocked.current = value;
    setPaused(value);
    write(PAUSE, value ? '1' : null);
    channel.current?.postMessage(value);
  }
  function allow() {
    setHold(false);
    setEnded(false);
    arm(true);
  }
  function pause() {
    setHold(true);
    arm(false);
    setEnded(false);
  }
  function reset() {
    setMode('qr');
    allow();
  }

  useEffect(() => {
    function sync(value) {
      blocked.current = value;
      setPaused(value);
      if (value) arm(false);
    }
    function storage(e) {
      if (e.key === PAUSE) sync(!!read(PAUSE));
      if (e.key?.startsWith(EDIT)) setEditUntil(editorDeadline());
    }
    let bus;
    try {
      bus = new BroadcastChannel(PAUSE);
      bus.onmessage = ({ data }) => {
        if (typeof data === 'boolean') sync(data);
      };
      channel.current = bus;
    } catch {
      // Storage events and the server's single-attempt check still work.
    }
    window.addEventListener('storage', storage);
    return () => {
      window.removeEventListener('storage', storage);
      bus?.close();
      channel.current = null;
    };
  }, []);

  // The lease is independent of explicit cancellation. It expires if a tab
  // disappears while editing, and never clears a cancellation by another tab.
  function reserveEditor() {
    if (!lease.current) {
      editorDeadline(true);
      // This suffix only distinguishes concurrent editor windows, never users.
      lease.current = EDIT + Math.random().toString(36).slice(2);
    }
    write(lease.current, String(Date.now() + EDIT_TTL));
  }
  function releaseEditor() {
    if (lease.current) write(lease.current, null);
    lease.current = null;
    setEditUntil(editorDeadline());
  }
  // Serialize the transition with QR startup. Keep the reservation until
  // React actually leaves the editor, including while loading the settings.
  async function beginEdit(open) {
    try {
      await withLoginLock(async (signal) => {
        reserveEditor();
        let latest = await api('state', undefined, signal);
        updateState(latest);
        if (['busy', 'checking', 'saving', 'preparing', 'cancelling'].includes(latest.phase))
          throw new Error('login_busy');
        resumeScan.current = false;
        if (latest.attempt) {
          // A password or phone challenge needs explicit cancellation.
          if (!['qr', 'starting'].includes(latest.phase)) throw new Error('stale_attempt');
          const { attempt, step, phase } = latest;
          try {
            latest = await api('login', { action: 'cancel', attempt, step, qrOnly: true }, signal);
          } catch (error) {
            if (error.message === 'stale_attempt') updateState(await api('state', undefined, signal));
            throw error;
          }
          previous.current = null;
          updateState(latest);
          resumeScan.current = phase === 'qr' || phase === 'starting';
        }
        await open(signal);
        if (latest.phase === 'connected') releaseEditor();
      });
    } catch (error) {
      resumeScan.current = false;
      releaseEditor();
      throw error;
    }
  }
  useEffect(() => {
    if (!editing) return;
    reserveEditor();
    const timer = setInterval(reserveEditor, 4000);
    return () => {
      clearInterval(timer);
      releaseEditor();
      if (resumeScan.current && !blocked.current) {
        arm(true);
        setEnded(false);
      }
      resumeScan.current = false;
    };
  }, [editing]);
  useEffect(() => {
    if (!editUntil) return;
    const id = setTimeout(() => setEditUntil(0), Math.max(0, Math.min(EDIT_TTL, editUntil - Date.now())));
    return () => clearTimeout(id);
  }, [editUntil]);

  const phase = state?.phase;
  useEffect(() => {
    if (phase === 'cancelling') return;
    const old = previous.current;
    previous.current = state?.attempt || null;
    if (phase === 'connected') {
      if (blocked.current || read(PAUSE)) setHold(false);
      return;
    }
    if (state?.attempt || state?.error || state?.retryAfter || phase === 'busy') {
      arm(false);
      setEnded(false);
    } else if (old && phase === 'required' && !lease.current && !blocked.current) {
      // Including the server's abandoned-attempt timeout. A visibility
      // change or another poll must not silently start over.
      setEnded(true);
      arm(false);
    }
  }, [phase, state?.attempt, state?.error, state?.retryAfter]);

  const waitingForEditor = editUntil > Date.now() && editUntil <= Date.now() + EDIT_TTL;
  const canStart = enabled && !editing && !waitingForEditor && !busy &&
    phase === 'required' && !state.attempt && !state.retryAfter;
  const automatic = canStart && mode === 'qr' && !paused && armed && !hasError && !state.error;

  async function start(manual = false) {
    if (!canStart || document.hidden) return;
    arm(false);
    setEnded(false);
    setOpening(true);
    try {
      await perform(() => withLoginLock(async (signal) => {
        const latest = await api('state', undefined, signal);
        if (document.hidden) {
          if (!manual) arm(true);
          return;
        }
        updateState(latest);
        if (latest.phase !== 'required' || latest.attempt || latest.retryAfter) return;
        if (!manual && (latest.error || blocked.current || read(PAUSE))) return;
        const until = editorDeadline();
        if (until) {
          setEditUntil(until);
          if (!manual) arm(true);
          return;
        }
        if (manual) setHold(false);
        try {
          updateState(await api('login', { action: 'start', method: 'qr' }, signal));
        } catch (e) {
          if (e.message !== 'login_unavailable') throw e;
          updateState(await api('state', undefined, signal));
        }
      }));
    } finally {
      setOpening(false);
    }
  }
  useEffect(() => {
    if (automatic) void start();
  }, [automatic]);
  return { mode, setMode, canStart, loading: opening || automatic, ended, pause, allow,
    reset, start, waitingForEditor, beginEdit };
}
