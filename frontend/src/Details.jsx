import React, { useState, useEffect } from 'react';
import { X, Trash2, Square, ChevronDown, ArrowDown, Clock3, ChevronRight } from 'lucide-react';
import { IconButton, Confirm, ErrorLine } from './Controls';
import { actionFor, onlySkipped, pendingVerification } from './jobs';
import { useI18n } from './I18n';
import { FileArt, FileName, Track, Status, actionIcon } from './Parts';
import { DownloadResults } from './DownloadHistory';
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
  busy,
  clearError,
  onPrefill,
}) {
  const {
    t,
    describe,
    jobs: {
      actions,
      title,
      sourceLabels,
      percent,
      pair,
      speed,
      bytes,
      remaining,
      deliveryLabel,
      when,
      progressNote,
    },
  } = useI18n();

  const [confirm, ask] = useState(null);
  const file = j.kind === 'download',
    listen = j.kind === 'listen',
    pending = pendingVerification(j),
    note = progressNote(j),
    active = j.state === 'active';
  const action = actionFor(j),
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
  const showProgress = file && j.total > 0 && !onlySkipped(j) && (j.state !== 'waiting' || j.done > 0);
  const history = file && j.history && j.results;
  const metadata = (
    <>
      <Row k={t('tasks.source')}>{sourceLabels[j.from]}</Row>
      <Row k={t('details.source')}>{j.channel}</Row>
      {!listen && j.msg > 0 && (
        <Row k={t('details.message')}>
          #{j.msg}
          {j.end && j.msg !== j.end ? ' – #' + j.end : ''}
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
      <div className="detail-scroll" data-base-ui-swipe-ignore="" tabIndex={0}>
        <div className="detail-id">
          <FileArt job={j} />
          <div>
            <h3>{file && j.name ? <FileName name={title(j)} /> : title(j)}</h3>
            {history ? (
              <div className="rec-source">
                <Status job={j} />
                <span>{j.channel}</span>
              </div>
            ) : (
              <Status job={j} />
            )}
          </div>
        </div>
        {!history && j.pendingRetry > 0 && (
          <p className="rec-deferred">{t('records.pendingRetryNote', { n: j.pendingRetry })}</p>
        )}
        {(j.error || (feedback && !confirm && !mobile)) && (
          <div className="detail-error">
            <ErrorLine>{(!confirm && !mobile && feedback) || describe(j.error)}</ErrorLine>
            {checkProxy && !feedback && (
              <button className="link-btn" onClick={proxy}>
                {t('details.proxy')}
                <ChevronRight size={15} />
              </button>
            )}
          </div>
        )}
        {!(history && !j.total && j.state === 'done' && !note) && (
          <div className="detail-meter">
            <div className="detail-numbers">
              <strong>{file ? pair(j) : t('tasks.forwarded', { n: j.done })}</strong>
              {showProgress && <b>{percent(j)}</b>}
              {!file && j.skipped > 0 && <span>{t('tasks.skipped', { n: j.skipped })}</span>}
            </div>
            {showProgress && <Track job={j} />}
            {file && active && !note && (
              <div className="meter-extra">
                <span>
                  <ArrowDown size={15} />
                  {speed(j.rate)}
                </span>
                {j.rate > 0 && j.total > j.done && (
                  <span>
                    <Clock3 size={14} />
                    {t('eta.left', { time: remaining(j) })}
                  </span>
                )}
              </div>
            )}
            {file && j.state === 'waiting' && !note && <p>{t('details.wait')}</p>}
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
                {j.completed} / {j.files}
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
          <button className="btn primary" disabled={!ready} onClick={() => change(j, action)}>
            <Action size={16} />
            {actions[action]}
          </button>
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
          disabled={!ready || !valid}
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
            {!valid ? t('details.changed') : feedback || (!ready && !busy && t('details.sync'))}
          </ErrorLine>
        </Confirm>
      )}
    </section>
  );
  return content;
}
