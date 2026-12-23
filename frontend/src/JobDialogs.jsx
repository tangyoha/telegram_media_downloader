import { useI18n, Message } from './I18n';
import React, { useState, useRef } from 'react';
import { Download, Forward, Radio } from 'lucide-react';
import { Combo, Modal, Confirm, TextField, ErrorLine } from './Controls';
import { peerOK } from './settingsModel';

const kinds = [
  ['download', 'kind.newDownload', Download],
  ['forward', 'kind.newForward', Forward],
  ['listen', 'kind.newListen', Radio],
];
// LAN HTTP lacks randomUUID(). The server accepts an opaque idempotency key.
const newId = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) => n.toString(16).padStart(2, '0')).join('');
const isId = (value) => /^[1-9]\d{0,9}$/.test(value) && Number(value) <= 2147483647;
export function NewTask({ initial, close, create, settings, busy, feedback, clearError, submitting }) {
  const { t } = useI18n();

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
        ? t('create.linkError')
        : t('create.sourceError')
      : !live && !isId(mid)
        ? t('create.messageError')
        : kind === 'forward' && (!isId(high) || +high < +mid)
          ? t('create.rangeError')
          : !d && !peerOK(peer)
            ? t('create.destError')
            : !d && value.toLowerCase() === peer.toLowerCase()
              ? t('create.loop')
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
      title={t('tasks.new')}
      onClose={close}
      actions={
        <>
          <button className="btn plain" onClick={close} disabled={submitting}>
            {t('common.cancel')}
          </button>
          <button className="btn primary" disabled={busy} onClick={submit}>
            {d ? t('create.submit') : t('create.review')}
          </button>
        </>
      }
    >
      <div className="form-stack" onChange={clearError}>
        <Combo
          label={t('nav.tasks')}
          value={kind}
          options={kinds.map(([value, label, icon]) => ({ value, label: t(label), icon }))}
          onChange={(v) => {
            pick(v);
            mark(false);
            clearError();
          }}
        />
        <TextField
          label={d ? t('create.link') : live ? t('create.watch') : t('details.source')}
          placeholder={d ? 'https://t.me/channel/123' : t('create.peer')}
          value={link}
          onChange={(e) => set(e.target.value)}
        />
        {!live && !parsed && (
          <div className={d ? '' : 'pair'}>
            <TextField
              label={d ? t('details.message') : t('create.from')}
              inputMode="numeric"
              placeholder={t('create.integer')}
              value={fromId}
              onChange={(e) => from(e.target.value)}
            />
            {!d && (
              <TextField
                label={t('create.to')}
                inputMode="numeric"
                placeholder={t('create.single')}
                value={toId}
                onChange={(e) => end(e.target.value)}
              />
            )}
          </div>
        )}
        {!d && (
          <>
            <TextField
              label={t('details.target')}
              placeholder={t('create.peer')}
              value={dest}
              onChange={(e) => target(e.target.value)}
            />
            <Combo
              label={t('create.method')}
              options={[
                { value: 'copy', label: t('mode.copy') },
                { value: 'forward', label: t('mode.forward') },
              ]}
              value={mode}
              onChange={method}
            />
          </>
        )}
        <small className="note">
          {d ? t('create.downloadHint') : live ? t('create.listenHint') : t('create.forwardHint')}
        </small>
        <ErrorLine>{feedback || (tried && issue)}</ErrorLine>
      </div>
      {confirm && (
        <Confirm
          title={live ? t('create.askListen') : t('create.askForward')}
          close={() => ask(false)}
          label={live ? t('create.listen') : t('create.forward')}
          confirm={send}
          disabled={busy}
        >
          <Message
            id={
              live
                ? mode === 'copy'
                  ? 'create.liveCopy'
                  : 'create.liveForward'
                : mode === 'copy'
                  ? 'create.rangeCopy'
                  : 'create.rangeForward'
            }
            values={{
              source: (
                <bdi>
                  <b>{value}</b>
                </bdi>
              ),
              dest: (
                <bdi>
                  <b>{peer}</b>
                </bdi>
              ),
              range: '#' + mid + (high !== mid ? ' – #' + high : ''),
            }}
          />{' '}
          {t('create.real')}
          <ErrorLine>{feedback}</ErrorLine>
        </Confirm>
      )}
    </Modal>
  );
}
