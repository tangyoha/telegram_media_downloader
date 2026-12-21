import React, { useState, useRef } from 'react';
import { Download, Forward, Radio, Play, Pause, RotateCw, Trash2, ArrowRight, Square } from 'lucide-react';
import { Combo, Modal, Confirm, TextField, ErrorLine } from './Controls';
import { kindName, sourceName, statusText, size, pc, elapsed, when, titleOf, pendingVerification } from './jobs';
import { peerOK } from './settingsModel';
import { describe } from './api';

export const kinds = [
  ['download', '下载', Download],
  ['forward', '转发', Forward],
  ['listen', '监听转发', Radio],
];
const newId = () => crypto.randomUUID();
const isId = (value) => /^[1-9]\d{0,9}$/.test(value) && Number(value) <= 2147483647;
export function NewTask({ initial, close, create, settings, busy, feedback, clearError }) {
  const [kind, pick] = useState(initial === 'all' ? 'download' : initial),
    [link, set] = useState(''),
    [dest, target] = useState(''),
    [fromId, from] = useState(''),
    [toId, end] = useState(''),
    [mode, method] = useState(settings.mode || 'copy'),
    [tried, mark] = useState(false),
    [confirm, ask] = useState(false);
  const last = useRef(null);
  const d = kind === 'download',
    live = kind === 'listen',
    value = link.trim(),
    peer = dest.trim();
  const parsed =
    d &&
    /^https:\/\/(?:www\.)?(?:t\.me|telegram\.me)\/(?:c\/[0-9]+|[A-Za-z0-9_]+)(?:\/[1-9]\d{0,9})?\/([1-9]\d{0,9})(?:\?(?:single(?:=1)?|thread=[1-9]\d{0,9})(?:&single)?)?$/.exec(
      value,
    );
  const mid = parsed?.[1] || fromId.trim(),
    high = toId.trim() || mid;
  const issue =
    !parsed && !peerOK(value)
      ? d
        ? '请输入单条消息链接或有效的频道。'
        : '请输入有效的来源频道。'
      : !live && !isId(mid)
        ? '请填写有效的消息 ID。'
        : kind === 'forward' && (!isId(high) || +high < +mid)
          ? '结束消息 ID 应不小于起始 ID。'
          : !d && !peerOK(peer)
            ? '请填写有效的目标频道。'
            : !d && value.toLowerCase() === peer.toLowerCase()
              ? '来源和目标不能相同。'
              : '';
  const send = () => {
    if (busy || issue) return;
    ask(false);
    const body = parsed
      ? { kind, link: value }
      : {
          kind,
          peer: value,
          ...(live ? {} : { msg: +mid }),
          ...(kind === 'forward' ? { end: +high } : {}),
          ...(d ? {} : { dest: peer, mode, confirm: true }),
        };
    const fingerprint = JSON.stringify(body);
    if (last.current?.fingerprint !== fingerprint) last.current = { key: newId(), fingerprint };
    create({ ...body, key: last.current.key });
  };
  function submit() {
    mark(true);
    if (!issue) {
      if (d) send();
      else ask(true);
    }
  }
  return (
    <Modal
      title="新建任务"
      onClose={close}
      actions={
        <>
          <button className="btn plain" onClick={close} disabled={busy}>
            取消
          </button>
          <button className="btn primary" disabled={busy} onClick={submit}>
            {d ? '创建任务' : '核对转发'}
          </button>
        </>
      }
    >
      <div className="form-stack" onChange={clearError}>
        <Combo
          label="任务类型"
          value={kind}
          options={kinds.map(([value, label, icon]) => ({ value, label, icon }))}
          onChange={(v) => {
            pick(v);
            mark(false);
            clearError();
          }}
        />
        <TextField
          label={d ? '消息链接或频道' : live ? '监听频道' : '来源频道'}
          placeholder={d ? 'https://t.me/channel/123' : '频道用户名或 ID'}
          value={link}
          onChange={(e) => set(e.target.value)}
        />
        {!live && !parsed && (
          <div className={d ? '' : 'pair'}>
            <TextField
              label={d ? '消息 ID' : '起始消息 ID'}
              inputMode="numeric"
              placeholder="正整数"
              value={fromId}
              onChange={(e) => from(e.target.value)}
            />
            {!d && (
              <TextField
                label="结束消息 ID"
                inputMode="numeric"
                placeholder="默认仅一条"
                value={toId}
                onChange={(e) => end(e.target.value)}
              />
            )}
          </div>
        )}
        {!d && (
          <>
            <TextField
              label="目标频道"
              placeholder="频道用户名或 ID"
              value={dest}
              onChange={(e) => target(e.target.value)}
            />
            <Combo
              label="转发方式"
              options={[
                { value: 'copy', label: '复制消息' },
                { value: 'forward', label: '原样转发' },
              ]}
              value={mode}
              onChange={method}
            />
          </>
        )}
        <small className="note">
          {d
            ? '按当前下载设置保存到下载器所在设备。'
            : live
              ? '从此刻起转发新消息，重启后继续监听。'
              : '按消息 ID 范围转发，包含起始 ID 和结束 ID。'}
        </small>
        <ErrorLine>{feedback || (tried && issue)}</ErrorLine>
      </div>
      {confirm && (
        <Confirm
          title={live ? '开启监听转发？' : '确认转发？'}
          close={() => ask(false)}
          label={live ? '开启监听' : '确认转发'}
          confirm={send}
        >
          将从 <b>{value}</b> {mode === 'copy' ? '复制' : '转发'}
          {live ? '之后发布的新消息' : '消息 #' + mid + (high !== mid ? ' 至 #' + high : '')} 到 <b>{peer}</b>
          。目标会收到实际消息。
        </Confirm>
      )}
    </Modal>
  );
}

export function jobAction(j) {
  if (j.actions.includes('retry')) return { label: '重试', action: 'retry', icon: RotateCw };
  if (j.actions.includes('resume')) return { label: '继续', action: 'resume', icon: Play };
  if (j.actions.includes('pause')) return { label: '暂停', action: 'pause', icon: Pause };
  return null;
}
function Row({ label, children }) {
  return (
    <div className="detail-line">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}
export function Details({ job: j, close, control, busy, feedback }) {
  const [confirm, ask] = useState('');
  const cmd = jobAction(j),
    d = j.kind === 'download',
    live = j.kind === 'listen',
    pending = pendingVerification(j),
    remove = confirm === 'remove';
  return (
    <Modal
      title="任务详情"
      kind="details"
      onClose={close}
      actions={
        <>
          {['stop', 'remove'].map(
            (key) =>
              j.actions.includes(key) && (
                <button disabled={busy} className="btn remove-btn" key={key} onClick={() => ask(key)}>
                  {key === 'stop' ? (
                    <>
                      <Square size={16} />
                      停止
                    </>
                  ) : (
                    <>
                      <Trash2 size={17} />
                      移除
                    </>
                  )}
                </button>
              ),
          )}
          <button className="btn plain" onClick={close}>
            关闭
          </button>
          {cmd && (
            <button className="btn primary" disabled={busy} onClick={() => control(cmd.action, j)}>
              <cmd.icon size={16} />
              {cmd.label}
            </button>
          )}
        </>
      }
    >
      <div className="detail-name">
        {d ? (
          titleOf(j)
        ) : (
          <>
            {j.channel}
            <ArrowRight size={18} />
            {j.dest}
          </>
        )}
      </div>
      <div className="detail-progress">
        <div>
          <span>{statusText(j)}</span>
          <b>{d ? (j.total ? pc(j).toFixed(1) + '%' : '') : '已转发 ' + j.done + ' 条'}</b>
        </div>
        {d && j.total > 0 && (
          <progress
            className={'bar ' + j.state + ' ' + j.kind}
            max={j.total}
            value={j.done}
            aria-label="下载进度"
          />
        )}
      </div>
      <ErrorLine>{feedback || describe(j.error)}</ErrorLine>
      <dl className="detail-list">
        <Row label="任务类型">{kindName[j.kind]}</Row>
        <Row label="任务来源">{sourceName[j.from]}</Row>
        <Row label="来源频道">{j.channel}</Row>
        {j.msg > 0 && !live && (
          <Row label="消息 ID">
            #{j.msg}
            {j.end && j.end !== j.msg ? ' – #' + j.end : ''}
          </Row>
        )}
        {d ? (
          <>
            <Row label="文件总量">{j.total ? size(j.total) : '—'}</Row>
            <Row label="已下载">{pending ? '继续后核验' : size(j.done)}</Row>
            <Row label="已验证">{pending ? '待核验' : size(j.verified)}</Row>
            <Row label="下载速度">{j.state === 'active' ? j.rate.toFixed(2) + ' MiB/s' : '—'}</Row>
            {j.state === 'active' && <Row label="预计剩余">{elapsed(j)}</Row>}
            <Row label="已完成文件">
              {j.completed} / {j.files}
            </Row>
            <Row label="任务重试">{j.tries} 次</Row>
          </>
        ) : (
          <>
            <Row label="目标频道">{j.dest || '—'}</Row>
            <Row label="投递方式">
              {j.mode === 'copy' ? '复制消息' : j.mode === 'forward' ? '原样转发'
                : j.from === 'config' ? '重新上传' : '按配置转发'}
            </Row>
            {live && <Row label="最近检查到的消息">{j.cursor == null ? '—' : '#' + j.cursor}</Row>}
            <Row label="最近活动">{j.last == null ? '—' : when(j.last)}</Row>
          </>
        )}
        <Row label="跳过 / 失败">
          {j.skipped} / {j.failed}
        </Row>
      </dl>
      {confirm && (
        <Confirm
          title={remove ? '移除任务？' : '停止任务？'}
          danger
          label={remove ? '移除' : '停止'}
          close={() => ask('')}
          confirm={async () => {
            ask('');
            if (await control(confirm, j)) close();
          }}
        >
          {remove
            ? '仅从列表移除，已保存的文件将保留。'
            : live
              ? '将删除这条监听规则，已发出的消息会保留。'
              : '已完成的操作会保留，未开始的操作将取消。'}
        </Confirm>
      )}
    </Modal>
  );
}
