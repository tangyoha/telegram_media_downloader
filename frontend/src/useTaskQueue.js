import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { kindName } from './jobs';

const blank = { jobs: [], samples: [], paused: false };
const results = {
  pause: '已暂停',
  resume: '已继续',
  retry: '已安排重试',
  stop: '停止请求已提交',
  remove: '记录已移除',
  pause_downloads: '已暂停下载队列',
  resume_downloads: '已恢复下载队列',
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
        notify('操作已确认，但此任务已不在队列中');
        return;
      }
      if (route.child !== 'all' && route.child !== job.kind) navigate({ page: 'tasks', child: job.kind });
      select({ id, open: duplicate || action === 'retry' });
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
        text: '已暂停' + kindName[job.kind] + ' · ' + job.channel,
      });
    } else if (duplicate) notify('这条任务已在队列中');
    else if (action === 'create') notify(kindName[job.kind] + '任务已加入队列');
    else if (action === 'resume' && job?.kind === 'download' && snapshot.paused)
      notify('任务已恢复，下载队列仍暂停');
    else notify(results[action]);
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
