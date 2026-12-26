import { useEffect, useRef, useState } from 'react';
import { api } from './api';

const blank = { jobs: [], samples: [], paused: false };
const results = {
  pause: 'state.paused',
  resume: 'notice.resumed',
  retry: 'notice.retry',
  stop: 'notice.stop',
  remove: 'notice.removed',
  pause_downloads: 'notice.pausedAll',
  resume_downloads: 'notice.resumedAll',
};

// Every write invalidates the controls until the next authoritative snapshot.
// A committed POST must never be retried merely because its follow-up GET failed.
export function useTaskQueue({ enabled, perform, notify, offline, toast, route, navigate }) {
  const [engine, render] = useState(blank);
  const [fresh, setFresh] = useState(false);
  const [delayed, setDelayed] = useState(false);
  const [selection, select] = useState(null);
  const synced = useRef(null);
  const epoch = useRef(0);
  const pending = useRef(null);
  const ready = enabled && fresh;
  function stale() {
    synced.current = null;
    setFresh(false);
    notify('');
  }
  function leave(reset = false) {
    ++epoch.current;
    stale();
    select(null);
    setDelayed(false);
    pending.current = null;
    if (reset) render(blank);
  }
  function visibility() {
    ++epoch.current;
    stale();
  }
  function accept(snapshot, immediate = false) {
    if (document.hidden) return;
    setDelayed(false);
    render(snapshot);
    synced.current = snapshot;
    setFresh(true);
    const ack = pending.current;
    pending.current = null;
    if (!ack) return;
    const { action, id, quick, duplicate } = ack;
    const job = snapshot.jobs.find((j) => j.id === id);
    if (action === 'create' || action === 'retry') {
      if (!job) {
        select({ id: null });
        notify({ key: 'notice.gone' });
        return;
      }
      if (route.child !== 'all' && route.child !== job.kind) navigate({ page: 'tasks', child: job.kind });
      select({ id, open: duplicate || action === 'retry' || (job.kind === 'download' && !!job.range) });
    }
    if (
      quick &&
      immediate &&
      action === 'pause' &&
      job?.state === 'paused' &&
      job.actions.includes('resume')
    ) {
      notify({
        jobId: id,
        version: job.version,
        key: 'notice.paused',
        kind: job.kind,
        channel: job.channel,
      });
    } else if (duplicate) notify({ key: 'notice.duplicate' });
    else if (action === 'create') notify({ key: 'notice.created', kind: job.kind });
    else if (action === 'resume' && job?.kind === 'download' && snapshot.paused)
      notify({ key: 'notice.held' });
    else notify({ key: results[action] });
  }
  function dispatch(data, { create = false, quick = false } = {}) {
    if (!ready || document.hidden || synced.current !== engine) return false;
    const action = create ? 'create' : data.action;
    if (!create && !['pause_downloads', 'resume_downloads'].includes(action)) {
      const job = engine.jobs.find((j) => j.id === data.id);
      if (!job || job.version !== data.version || !job.actions.includes(action)) return false;
    }
    const issued = epoch.current;
    return perform(async () => {
      stale();
      let receipt;
      try {
        receipt = await api(create ? 'tasks' : 'tasks/control', data);
      } catch (e) {
        if (e.message === 'connection_lost') offline(true);
        throw e;
      }
      const id = receipt.id ?? data.id;
      pending.current = { action, id, quick, duplicate: create && engine.jobs.some((j) => j.id === id) };
      if (issued !== epoch.current || document.hidden) return;
      let next;
      try {
        next = await api('tasks');
      } catch (e) {
        if (['csrf', 'unlock_required'].includes(e.message)) throw e;
        if (issued === epoch.current) {
          offline(true);
          setDelayed(true);
        }
        return;
      }
      if (issued === epoch.current) accept(next, true);
    }, false);
  }
  useEffect(() => {
    if (toast?.jobId && !canResume(engine, toast)) notify('');
  }, [engine, toast, notify]);
  const resume =
    ready && canResume(engine, toast)
      ? () => dispatch({ action: 'resume', id: toast.jobId, version: toast.version })
      : null;
  return { engine, ready, delayed, selection, dispatch, accept, stale, leave, visibility, resume };
}

function canResume(snapshot, notice) {
  return (
    !!notice?.jobId &&
    snapshot.jobs.some(
      (j) =>
        j.id === notice.jobId &&
        j.version === notice.version &&
        j.state === 'paused' &&
        j.actions.includes('resume'),
    )
  );
}
