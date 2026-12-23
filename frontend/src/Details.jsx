import React, { useState, useEffect } from 'react';
import { X, Trash2, Square, ChevronDown, ArrowDown, Clock3, ChevronRight } from 'lucide-react';
import { IconButton, Confirm, ErrorLine } from './Controls';
import {
  actionFor,
  actions,
  title,
  sourceLabels,
  percent,
  pair,
  speed,
  bytes,
  remaining,
  deliveryLabel,
} from './jobs';
import { pendingVerification, when } from './jobs';
import { describe } from './api';
import { FileArt, Track, Status, actionIcon } from './Parts';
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
}) {
  const [confirm, ask] = useState(null);
  const file = j.kind === 'download',
    listen = j.kind === 'listen',
    pending = pendingVerification(j),
    active = j.state === 'active';
  const action = actionFor(j),
    Action = actionIcon[action];
  const remove = j.actions.includes('remove'),
    danger = remove ? '移除记录' : listen ? '停止监听' : '停止任务';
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
  const showProgress = file && j.total > 0 && (j.state !== 'waiting' || j.done > 0);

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
    <section className="details" aria-label="已选任务">
      <header>
        <h2 tabIndex={-1}>任务详情</h2>
        <IconButton label="关闭详情" icon={X} onClick={close} />
      </header>
      <div className="detail-scroll" data-base-ui-swipe-ignore="">
        <div className="detail-id">
          <FileArt job={j} />
          <div>
            <h3>{title(j)}</h3>
            <Status job={j} />
          </div>
        </div>
        {(j.error || (feedback && !confirm && !mobile)) && (
          <div className="detail-error">
            <ErrorLine>{(!confirm && !mobile && feedback) || describe(j.error)}</ErrorLine>
            {checkProxy && !feedback && (
              <button className="link-btn" onClick={proxy}>
                检查代理设置
                <ChevronRight size={15} />
              </button>
            )}
          </div>
        )}
        <div className="detail-meter">
          <div className="detail-numbers">
            <strong>{file ? pair(j) : '已转发 ' + j.done + ' 条'}</strong>
            {showProgress && <b>{percent(j)}</b>}
            {!file && j.skipped > 0 && <span>跳过 {j.skipped} 条</span>}
          </div>
          {showProgress && <Track job={j} />}
          {file && active && (
            <div className="meter-extra">
              <span>
                <ArrowDown size={15} />
                {speed(j.rate)}
              </span>
              {j.rate > 0 && j.total > j.done && (
                <span>
                  <Clock3 size={14} />
                  剩余 {remaining(j)}
                </span>
              )}
            </div>
          )}
          {file && j.state === 'waiting' && <p>等待下载器开始处理。</p>}
          {file && pending && <p>已保留任务记录。继续时会先核验磁盘上的分片，再显示进度。</p>}
          {file && held && !['done', 'stopped', 'failure'].includes(j.state) && (
            <p>下载队列已暂停，恢复队列后才会下载。</p>
          )}
          {!file && (
            <p>
              {listen && active && !j.error ? '等待新消息 · ' : ''}
              {j.last != null ? '上次活动 ' + when(j.last) : '尚无活动记录'}
            </p>
          )}
        </div>
        <dl className="keyvals">
          <Row k="任务来源">{sourceLabels[j.from]}</Row>
          <Row k="来源频道">{j.channel}</Row>
          {!listen && j.msg > 0 && (
            <Row k="消息 ID">
              #{j.msg}
              {j.end && j.msg !== j.end ? ' – #' + j.end : ''}
            </Row>
          )}
          {file ? (
            <Row k="已验证">{pending ? '待核验' : j.verified ? bytes(j.verified) : '—'}</Row>
          ) : (
            <>
              <Row k="目标频道">{j.dest}</Row>
              <Row k="投递方式">{deliveryLabel(j)}</Row>
              {listen && <Row k="最近检查">{j.cursor != null ? '#' + j.cursor : '等待新消息'}</Row>}
            </>
          )}
        </dl>
        <details className="diagnostic" open={j.state === 'failure' || undefined}>
          <summary>
            更多信息
            <ChevronDown size={16} />
          </summary>
          <dl className="keyvals">
            {file && (
              <Row k="已完成文件">
                {j.completed} / {j.files}
              </Row>
            )}
            <Row k="任务重试">{j.tries} 次</Row>
            <Row k="跳过 / 失败">
              {j.skipped} / {j.failed}
            </Row>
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
              ask({ id: j.id, version: j.version, action: destructive, label: danger });
            }}
          >
            {remove ? <Trash2 size={16} /> : <Square size={15} />}
            {danger}
          </button>
        ) : (
          <span className="owner-token">{sourceLabels[j.from]} 任务</span>
        )}
        {action ? (
          <button className="btn primary" disabled={!ready} onClick={() => change(j, action)}>
            <Action size={16} />
            {actions[action]}
          </button>
        ) : (
          <button className="btn plain" onClick={close}>
            关闭
          </button>
        )}
      </footer>
      {confirm && (
        <Confirm
          title={confirm.label + '？'}
          label={confirm.label}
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
            ? '仅从当前列表移除记录，已保存的文件会保留。'
            : listen
              ? '将移除这条监听规则。已经转发的消息会保留。'
              : '已完成的内容会保留，未开始的部分将取消。'}
          <ErrorLine>
            {!valid
              ? '任务状态已改变，请关闭后重新确认。'
              : feedback || (!ready && !busy && '正在等待任务同步。')}
          </ErrorLine>
        </Confirm>
      )}
    </section>
  );
  return content;
}
