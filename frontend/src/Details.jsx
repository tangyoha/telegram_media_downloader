import React, { useState, useEffect } from 'react';
import { X, Trash2, Square, ChevronDown, ArrowDown, Clock3, ChevronRight, RotateCw } from 'lucide-react';
import { IconButton, Confirm, ErrorLine } from './Controls';
import { actionFor, idle, isScan, noData, onlySkipped, openTotal, pendingVerification, savedFiles, watching } from './jobs';
import { useI18n } from './I18n';
import { FileArt, FileName, Track, Status, actionIcon } from './Parts';
import { DownloadResults, PendingRetry } from './DownloadHistory';
import { edges } from './motion';
import { BusyButton } from './Waiting';
function Row({ k, children }) {
  return (
    <div>
      <dt>{k}</dt>
      <dd>{children}</dd>
    </div>
  );
}
export default function Details({
  job: j,
  change,
  held,
  close,
  mobile,
  proxy,
  ready,
  feedback,
  clearError,
  onPrefill,
}) {
  const {
    t,
    describe,
    describeJob,
    jobs: {
      actions,
      title,
      sourceLabels,
      percent,
      pair,
      pace,
      bytes,
      remaining,
      deliveryLabel,
      when,
      progressNote,
    },
  } = useI18n();

  const [confirm, ask] = useState(null);
  // A failed action explains itself here and offers the same action again.
  const again = j.issue?.action;
  const problem = j.issue ? describe(j.issue.error) : feedback;
  const busy = !!j.waitingFor;
  const file = j.kind === 'download',
    listen = j.kind === 'listen',
    pending = pendingVerification(j),
    note = progressNote(j),
    active = j.state === 'active',
    scan = isScan(j),
    open = openTotal(j),
    watch = watching(j),
    still = active && idle(j, held);
  const action = again === 'pause' || again === 'resume' ? again : actionFor(j),
    Action = actionIcon[action];
  const remove = j.actions.includes('remove');
  const actionLabel = (action) =>
    action === 'remove' ? t('details.remove') : listen ? t('details.stopListener') : t('details.stop');
  const destructive = remove ? 'remove' : j.actions.includes('stop') ? 'stop' : null;
  const valid =
    confirm && confirm.id === j.id && confirm.action === destructive && confirm.version === j.version;
  const checkProxy = [
    'connection_lost',
    'network',
    'transport',
    'rpc_timeout',
    'proxy_auth',
    'proxy_unreachable',
    'invalid_proxy',
    'proxy_credentials_required',
  ].includes(j.error);
  const showProgress = file && !open && j.total > 0 && !onlySkipped(j) && (j.state !== 'waiting' || j.done > 0);
  const history = file && j.history && j.results;
  // The results below already count a finished task whose size is unknown.
  const counted = !(history && !j.total && j.state === 'done' && !note);
  const metadata = (
    <>
      <Row k={t('tasks.source')}>{sourceLabels[j.from]}</Row>
      <Row k={t('details.source')}>{j.channel}</Row>
      {!listen && j.msg > 0 && (
        <Row k={t('details.message')}>
          #{j.msg}
          {j.end && j.msg !== j.end ? ' – #' + j.end : scan && !j.end ? ' – …' : ''}
        </Row>
      )}
      {file ? (
        <Row k={t('details.verified')}>
          {pending || note ? t('tasks.unverified') : j.verified ? bytes(j.verified) : '—'}
        </Row>
      ) : (
        <>
          <Row k={t('details.target')}>{j.dest}</Row>
          <Row k={t('details.delivery')}>{deliveryLabel(j)}</Row>
          {listen && (
            <Row k={t('details.checked')}>{j.cursor != null ? '#' + j.cursor : t('listener.ready')}</Row>
          )}
        </>
      )}
    </>
  );

  useEffect(() => {
    if (!mobile) {
      const key = (e) => {
        if (
          !e.defaultPrevented &&
          e.key === 'Escape' &&
          !document.querySelector('dialog[open],.choices,[role=menu]')
        )
          close();
      };
      window.addEventListener('keydown', key);
      return () => window.removeEventListener('keydown', key);
    }
  }, [mobile, close]);
  const content = (
    <section className="details" aria-label={t('details.selected')}>
      <header>
        <h2 tabIndex={-1}>{t(history ? 'records.title' : 'details.title')}</h2>
        <IconButton label={t('details.close')} icon={X} onClick={close} />
      </header>
      <div className="detail-scroll" ref={edges} data-base-ui-swipe-ignore="" tabIndex={0}>
        <div className="detail-id">
          <FileArt job={j} />
          <div>
            <h3>{file && !scan && j.name ? <FileName name={title(j)} /> : title(j)}</h3>
            {history ? (
              <div className="rec-source">
                <Status job={j} />
                <span>{scan ? t('tasks.channel') : j.channel}</span>
              </div>
            ) : (
              <Status job={j} />
            )}
          </div>
        </div>
        {!history && <PendingRetry job={j} />}
        {(j.error || (problem && !confirm)) && (
          <div className="detail-error">
            <ErrorLine>{(!confirm && problem) || describeJob(j)}</ErrorLine>
            {checkProxy && !problem && (
              <button className="link-btn" onClick={proxy}>
                {t('details.proxy')}
                <ChevronRight size={15} />
              </button>
            )}
          </div>
        )}
        {(counted || j.checked != null) && (
          <div className="detail-meter">
            {counted && (
              <div className="detail-numbers">
                <strong>{file ? pair(j) : t('tasks.forwarded', { n: j.done })}</strong>
                {showProgress && <b>{percent(j)}</b>}
                {!file && j.skipped > 0 && <span>{t('tasks.skipped', { n: j.skipped })}</span>}
              </div>
            )}
            {showProgress && <Track job={still ? { ...j, state: 'paused' } : j} open={noData(j) && !note && !still} />}
            {file && active && !showProgress && !still && <Track job={j} open />}
            {open && active && j.name && <p className="scan-file" title={j.name}>{j.name}</p>}
            {counted && file && !open && j.files > 1 && (
              <p>{t('tasks.files', { done: j.completed, total: j.files })}</p>
            )}
            {file && active && !note && (
              <div className="meter-extra">
                <span>
                  <ArrowDown size={15} />
                  {pace(j, held)}
                </span>
                {!open && j.rate > 0 && j.total > j.done && (
                  <span>
                    <Clock3 size={14} />
                    {t('eta.left', { time: remaining(j) })}
                  </span>
                )}
              </div>
            )}
            {open && active && <p>{t('details.openTotal')}</p>}
            {file && j.state === 'waiting' && !note && !watch && <p>{t('details.wait')}</p>}
            {(watch || j.state === 'done') && j.checked != null && (
              <p>{t(j.found ? 'details.found' : 'details.noNew', { time: when(j.checked), n: j.found })}</p>
            )}
            {watch && (
              <button className="link-btn" disabled={!ready || busy} onClick={() => change(j, 'check')}>
                {actions.check}
              </button>
            )}
            {file && pending && <p>{t('details.verify')}</p>}
            {note && <p>{note}</p>}
            {file && held && !['done', 'stopped', 'failure'].includes(j.state) && <p>{t('tasks.held')}</p>}
            {!file && (
              <p>
                {listen && active && !j.error ? t('listener.ready') + ' · ' : ''}
                {j.last != null ? t('details.last', { time: when(j.last) }) : t('details.idle')}
              </p>
            )}
          </div>
        )}
        {history ? (
          <DownloadResults key={j.history} job={j} onPrefill={onPrefill} />
        ) : (
          <dl className="keyvals">{metadata}</dl>
        )}
        <details className="diagnostic" open={j.state === 'failure' || undefined}>
          <summary>
            {t('details.more')}
            <ChevronDown size={16} />
          </summary>
          <dl className="keyvals">
            {history && metadata}
            {file && (
              <Row k={t('details.files')}>
                {scan ? savedFiles(j) : j.completed + ' / ' + j.files}
              </Row>
            )}
            <Row k={t('details.retries')}>{t('details.retryCount', { n: j.tries })}</Row>
            {!history && (
              <Row k={t('details.skipped')}>
                {j.skipped} / {j.failed}
              </Row>
            )}
          </dl>
        </details>
      </div>
      <footer className="detail-actions" data-base-ui-swipe-ignore="">
        {destructive ? (
          <button
            className="btn destructive"
            disabled={!ready}
            onClick={() => {
              clearError();
              ask({ id: j.id, version: j.version, action: destructive });
            }}
          >
            {remove ? <Trash2 size={16} /> : <Square size={15} />}
            {actionLabel(destructive)}
          </button>
        ) : (
          <span className="owner-token">{t('details.owner', { source: sourceLabels[j.from] })}</span>
        )}
        {action ? (
          <BusyButton
            className="btn primary"
            icon={again === action ? RotateCw : Action}
            busy={j.waitingFor === action}
            disabled={!ready}
            onClick={() => change(j, action)}
          >
            {again === action ? t('common.retry') : actions[action]}
          </BusyButton>
        ) : (
          <button className="btn plain" onClick={close}>
            {t('common.close')}
          </button>
        )}
      </footer>
      {confirm && (
        <Confirm
          title={
            confirm.action === 'remove'
              ? t('details.confirmRemove')
              : listen
                ? t('details.confirmStopListener')
                : t('details.confirmStop')
          }
          label={actionLabel(confirm.action)}
          danger
          icon={confirm.action === 'remove' ? Trash2 : Square}
          busy={busy}
          disabled={!busy && (!ready || !valid)}
          close={() => {
            if (!busy) {
              ask(null);
              clearError();
            }
          }}
          confirm={async () => {
            if (valid && (await change(confirm, confirm.action))) {
              ask(null);
              close();
            }
          }}
        >
          {confirm.action === 'remove'
            ? t('details.keepFiles')
            : listen
              ? t('details.keepSent')
              : t('details.keepDone')}
          <ErrorLine>
            {busy ? null : !valid ? t('details.changed') : problem || (!ready && t('details.sync'))}
          </ErrorLine>
        </Confirm>
      )}
    </section>
  );
  return content;
}
