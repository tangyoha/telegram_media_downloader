import React, { useState, useRef } from 'react';
import { Download, Forward, Radio } from 'lucide-react';
import { Combo, Modal, Confirm, TextField, ErrorLine } from './Controls';
import { peerOK } from './settingsModel';

export const kinds = [
  ['download', '下载', Download],
  ['forward', '转发', Forward],
  ['listen', '监听转发', Radio],
];
// LAN HTTP lacks randomUUID(). The server accepts an opaque idempotency key.
const newId = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) => n.toString(16).padStart(2, '0')).join('');
const isId = (value) => /^[1-9]\d{0,9}$/.test(value) && Number(value) <= 2147483647;
export function NewTask({ initial, close, create, settings, busy, feedback, clearError, submitting }) {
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
          <button className="btn plain" onClick={close} disabled={submitting}>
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
          disabled={busy}
        >
          将从 <b>{value}</b> {mode === 'copy' ? '复制' : '转发'}
          {live ? '之后发布的新消息' : '消息 #' + mid + (high !== mid ? ' 至 #' + high : '')} 到{' '}
          <b>{peer}</b>
          。目标会收到实际消息。
          <ErrorLine>{feedback}</ErrorLine>
        </Confirm>
      )}
    </Modal>
  );
}
