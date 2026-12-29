import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from './api';

const blank = { jobs: [], samples: [], paused: false };
const auth = ['csrf', 'unlock_required'];
const swap = (actions, from, to) => actions.map((a) => (a === from ? to : a));

// A task that did not change keeps its object, so its row can skip the redraw.
const same = (a, b) => !!a && a.issue === b.issue && JSON.stringify(a) === JSON.stringify(b);

// What the task will look like once the server agrees. A resumed download joins
// the queue; only the scheduler decides when it becomes active.
function predict(j, want) {
  if (want === 'pause')
    return j.actions.includes('pause')
      ? { ...j, state: 'paused', rate: 0, actions: swap(j.actions, 'pause', 'resume') }
      : j;
  return j.actions.includes('resume')
    ? { ...j, state: j.kind === 'download' ? 'waiting' : 'active', actions: swap(j.actions, 'resume', 'pause') }
    : j;
}

// Pause and resume are cheap to undo, so they show at once and roll back on failure.
// Creating, retrying, stopping and removing wait for the server. A committed POST must
// never be repeated merely because its follow-up GET failed.
export function useTaskQueue({ enabled, guard, notify, offline, toast, route, navigate }) {
  const [engine, render] = useState(blank);
  const [loaded, setLoaded] = useState(false);
  const [fresh, setFresh] = useState(false);
  const [delayed, setDelayed] = useState(false);
  const [creating, setCreating] = useState(false);
  const [problem, setProblem] = useState('');
  const [selection, select] = useState(null);
  const [events, report] = useState(null);
  const [tick, redraw] = useState(0);
  const bump = () => redraw((n) => n + 1);

  const epoch = useRef(0);
  const issuedTickets = useRef(0);
  const accepted = useRef(0);
  const current = useRef(engine);
  const live = useRef(false);
  const arrival = useRef(null);
  const moved = useRef(new Map()); // old id -> { id, after }: the id that took over
  const gone = useRef(new Set()); // ids that took over but never reached the queue
  const intents = useRef(new Map()); // id -> { want, sent, version, after }
  const waits = useRef(new Map()); // id -> action awaiting confirmation
  const issues = useRef(new Map()); // id or 'queue' -> { action, error }
  const holds = useRef(new Map()); // id -> { group, timer } keeps a row in place for a moment
  const asked = useRef(new Map()); // id -> passes a channel had finished when the user asked for another
  const landed = useRef(new Set());
  const speeds = useRef(new Map());
  const all = useRef(null);
  const shown = useRef(new Map()); // id -> the object its row was drawn from
  const ready = enabled && fresh;
  current.current = engine;
  live.current = ready;

  const view = useMemo(() => {
    const jobs = engine.jobs.map((job) => {
      const intent = intents.current.get(job.id);
      const j = intent ? predict(job, intent.want) : job;
      const next = {
        ...j,
        group: holds.current.get(job.id)?.group ?? j.state,
        waitingFor: waits.current.get(job.id),
        issue: issues.current.get(job.id),
        landed: landed.current.has(job.id),
        steady: speeds.current.get(job.id),
        ...(all.current?.want && j.kind === 'download' && { rate: 0 }),
      };
      const last = shown.current.get(job.id);
      return same(last, next) ? last : next;
    });
    shown.current = new Map(jobs.map((j) => [j.id, j]));
    return { ...engine, jobs, paused: all.current?.want ?? engine.paused, issue: issues.current.get('queue') };
  }, [engine, tick]);

  const ticket = () => ++issuedTickets.current;
  function release(id) {
    const hold = holds.current.get(id);
    if (!hold) return;
    clearTimeout(hold.timer);
    holds.current.delete(id);
    landed.current.delete(id);
    bump();
  }
  // Do not pull a row away from under the pointer that just acted on it.
  function settle(id, ms, patience = 8) {
    const hold = holds.current.get(id);
    if (!hold) return;
    clearTimeout(hold.timer);
    hold.timer = setTimeout(() => {
      const busy = document.querySelector('[data-row-id="' + CSS.escape(id) + '"] .quick:hover');
      if (busy && patience) settle(id, 300, patience - 1);
      else release(id);
    }, ms);
  }
  const keepPlace = (id, group) => {
    if (!holds.current.has(id)) holds.current.set(id, { group });
  };

  function stale() {
    setFresh(false);
  }
  function leave(reset = false) {
    ++epoch.current;
    stale();
    setDelayed(false);
    select(null);
    setProblem('');
    setCreating(false);
    report(null);
    arrival.current = null;
    for (const { timer } of holds.current.values()) clearTimeout(timer);
    for (const map of [intents, waits, issues, holds, asked, landed, speeds, moved, gone]) map.current.clear();
    all.current = null;
    if (reset) {
      render(blank);
      setLoaded(false);
    }
    bump();
  }
  function visibility() {
    stale();
  }
  function accept(snapshot, number) {
    if (document.hidden || number < accepted.current) return;
    accepted.current = number;
    const before = new Map(current.current.jobs.map((j) => [j.id, j]));
    const finished = [];
    for (const job of snapshot.jobs) {
      const old = before.get(job.id);
      if (job.state === 'active' && job.rate > 0) {
        const known = speeds.current.get(job.id);
        speeds.current.set(job.id, known ? known + (job.rate - known) * 0.25 : job.rate);
      } else speeds.current.delete(job.id);
      // A lost answer does not mean a lost action. Drop the complaint once the server shows it applied.
      const issue = issues.current.get(job.id);
      if (issue && (!job.actions.includes(issue.action) || (old && old.state !== job.state)))
        issues.current.delete(job.id);
      // Files that arrive speak for themselves. An empty answer needs words.
      if (asked.current.has(job.id) && (job.error || job.checks > asked.current.get(job.id))) {
        asked.current.delete(job.id);
        if (!job.found && !job.error) notify({ key: 'notice.noNew' });
      }
      // Skip the ceremony for anything that happened while the page was away.
      if (!live.current || !old || old.state === job.state) continue;
      if (old.state === 'active' && (job.state === 'done' || job.state === 'failure')) {
        keepPlace(job.id, 'active');
        landed.current.add(job.id);
        settle(job.id, job.state === 'done' ? 1500 : 900);
        if (job.kind === 'download') finished.push({ id: job.id, state: job.state });
      }
    }
    for (const id of before.keys())
      if (!snapshot.jobs.some((j) => j.id === id)) {
        clearTimeout(holds.current.get(id)?.timer);
        for (const map of [intents, issues, speeds, holds, asked, landed]) map.current.delete(id);
      }
    if (issues.current.get('queue')?.action === (snapshot.paused ? 'pause_downloads' : 'resume_downloads'))
      issues.current.delete('queue');
    // Only a snapshot requested after the confirmation can settle an intent.
    for (const [id, intent] of [...intents.current]) {
      if (!intent.after || number <= intent.after) continue;
      const job = snapshot.jobs.find((j) => j.id === id);
      if (intent.want !== intent.sent && job?.actions.includes(intent.want)) {
        // The user changed their mind while the first request was on its way.
        intent.version = job.version;
        void send(id);
      } else finish(id);
    }
    setDelayed(false);
    render(snapshot);
    current.current = snapshot;
    setLoaded(true);
    setFresh(true);
    if (finished.length) report({ items: finished });
    // The server may answer with another id: a retry is a new task, and a resumed download can
    // join one that already covers it. Follow it as soon as the queue lists it.
    for (const [from, { id, after }] of moved.current) {
      const listed = snapshot.jobs.some((j) => j.id === id);
      if (!listed && number <= after) continue;
      moved.current.delete(from);
      select({ id: listed ? id : null, replaces: from });
      if (listed) continue;
      gone.current.add(id);
      notify({ key: 'notice.gone' });
    }
    // A poll that left before the task was created cannot know it yet.
    const next = arrival.current;
    if (!next || number <= next.after) return;
    arrival.current = null;
    const job = snapshot.jobs.find((j) => j.id === next.id);
    if (!job) {
      notify({ key: 'notice.gone' });
      return;
    }
    if (route.page === 'tasks' && route.child !== 'all' && route.child !== job.kind)
      navigate({ page: 'tasks', child: job.kind });
    // Scanning and filtering report more than a row can hold, so those open their results at once.
    const results = job.kind === 'download' && (job.range === 'channel' || !!job.filter);
    select({ id: job.id, open: next.duplicate || results, created: !next.duplicate });
    notify(
      next.duplicate ? { key: 'notice.duplicate' } : { key: 'notice.created', kind: job.kind, quiet: true },
    );
  }
  // When only the confirmation got through, the next poll brings the result.
  async function pull() {
    const number = ticket();
    const issued = epoch.current;
    try {
      const next = await api('tasks');
      if (issued === epoch.current) accept(next, number);
    } catch (e) {
      if (auth.includes(e.message)) throw e;
      if (issued === epoch.current) {
        offline(true);
        setDelayed(true);
      }
    }
  }
  const track = (receipt, id) => {
    if (receipt.id && receipt.id !== id) moved.current.set(id, { id: receipt.id, after: issuedTickets.current });
  };
  function fault(e, issued, id, action) {
    if (issued !== epoch.current || auth.includes(e.message)) return;
    if (e.message === 'connection_lost') offline(true);
    issues.current.set(id, { action, error: e.message });
    bump();
  }

  function finish(id) {
    intents.current.delete(id);
    settle(id, 650);
    bump();
  }
  async function send(id) {
    const intent = intents.current.get(id);
    const issued = epoch.current;
    const action = (intent.sent = intent.want);
    intent.after = 0;
    let receipt;
    try {
      receipt = await guard(() => api('tasks/control', { action, id, version: intent.version }));
    } catch (e) {
      if (intents.current.get(id) !== intent) return;
      intents.current.delete(id);
      release(id);
      if (intent.want === action) fault(e, issued, id, action);
      else if (e.message === 'connection_lost') offline(true);
      bump();
      return;
    }
    // From here on the server has applied it, so nothing below may undo or repeat it.
    intent.after = issuedTickets.current;
    if (issued !== epoch.current) return;
    track(receipt, id);
    await guard(pull).catch(() => {});
  }
  function toggle(j, action, { announce } = {}) {
    if (!live.current) return false;
    const job = current.current.jobs.find((item) => item.id === j.id);
    if (!job || waits.current.has(j.id)) return false;
    issues.current.delete(j.id);
    const running = intents.current.get(j.id);
    if (running) {
      running.want = action;
      bump();
      return true;
    }
    if (!job.actions.includes(action)) return false;
    keepPlace(j.id, job.state);
    clearTimeout(holds.current.get(j.id).timer);
    intents.current.set(j.id, { want: action, version: job.version });
    bump();
    if (action === 'pause')
      notify({ jobId: j.id, key: 'notice.paused', kind: j.kind, channel: j.channel, quiet: !announce });
    else if (j.kind === 'download' && view.paused) notify({ key: 'notice.held' });
    else notify({ key: 'notice.resumed', quiet: true });
    void send(j.id);
    return true;
  }

  async function confirmed(j, action) {
    const job = current.current.jobs.find((item) => item.id === j.id);
    if (!live.current || waits.current.has(j.id) || !job) return false;
    if (job.version !== j.version || !job.actions.includes(action)) return false;
    const issued = epoch.current;
    waits.current.set(j.id, action);
    issues.current.delete(j.id);
    bump();
    try {
      const receipt = await guard(() => api('tasks/control', { action, id: j.id, version: j.version }));
      if (issued !== epoch.current) return false;
      track(receipt, j.id);
      if (action === 'check') {
        asked.current.set(j.id, j.checks);
        notify({ key: 'notice.check', quiet: true });
      }
      await guard(pull);
      if (!gone.current.delete(receipt.id) && action !== 'check')
        notify({ key: { stop: 'notice.stop', remove: 'notice.removed', retry: 'notice.retry' }[action], quiet: true });
      return true;
    } catch (e) {
      fault(e, issued, j.id, action);
      return false;
    } finally {
      waits.current.delete(j.id);
      bump();
    }
  }
  function change(j, action, options) {
    return action === 'pause' || action === 'resume' ? toggle(j, action, options) : confirmed(j, action);
  }

  async function create(body) {
    if (!live.current || creating) return false;
    const issued = epoch.current;
    // Polling continues meanwhile and may list the new task before its receipt arrives.
    const known = new Set(current.current.jobs.map((j) => j.id));
    setCreating(true);
    setProblem('');
    try {
      const receipt = await guard(() => api('tasks', body));
      if (issued !== epoch.current) return false;
      arrival.current = { id: receipt.id, duplicate: known.has(receipt.id), after: issuedTickets.current };
      await guard(pull);
      return true;
    } catch (e) {
      if (issued === epoch.current && !auth.includes(e.message)) {
        if (e.message === 'connection_lost') offline(true);
        setProblem(e.message);
      }
      return false;
    } finally {
      if (issued === epoch.current) setCreating(false);
    }
  }
  async function pauseAll(want) {
    if (!live.current) return;
    issues.current.delete('queue');
    if (all.current) {
      all.current.want = want;
      bump();
      return;
    }
    const issued = epoch.current;
    all.current = { want };
    let action;
    try {
      let sent;
      do {
        sent = all.current.want;
        action = sent ? 'pause_downloads' : 'resume_downloads';
        bump();
        await guard(() => api('tasks/control', { action }));
        await guard(pull);
      } while (issued === epoch.current && all.current.want !== sent);
      notify({ key: action === 'pause_downloads' ? 'notice.pausedAll' : 'notice.resumedAll', quiet: true });
    } catch (e) {
      if (issued !== epoch.current) return;
      if (all.current.want === (action === 'pause_downloads')) fault(e, issued, 'queue', action);
      else if (e.message === 'connection_lost') offline(true);
    } finally {
      if (issued === epoch.current) {
        all.current = null;
        bump();
      }
    }
  }
  function dismiss(id) {
    if (issues.current.delete(id)) bump();
  }

  const undo = view.jobs.find((j) => j.id === toast?.jobId);
  const canUndo = ready && !toast?.quiet && undo?.state === 'paused' && undo.actions.includes('resume');
  useEffect(() => {
    if (toast?.jobId && toast.key === 'notice.paused' && !toast.quiet && !canUndo) notify('');
  }, [canUndo, toast, notify]);
  useEffect(() => () => holds.current.forEach(({ timer }) => clearTimeout(timer)), []);
  return {
    engine: view,
    loaded,
    ready,
    delayed,
    creating,
    problem,
    clearProblem: () => setProblem(''),
    selection,
    events,
    change,
    create,
    toggleAll: () => pauseAll(!(all.current?.want ?? current.current.paused)),
    // Repeat what failed. The queue may have changed since, so a toggle could do the opposite.
    retryAll: () => pauseAll(issues.current.get('queue')?.action === 'pause_downloads'),
    waitingFor: (id) => waits.current.get(id),
    dismiss,
    ticket,
    accept,
    refresh: () => guard(pull),
    stale,
    leave,
    visibility,
    resume: canUndo ? () => toggle(undo, 'resume') : null,
  };
}
