import React, { useEffect, useRef, useState } from 'react';
import { ChevronRight, Settings, ShieldCheck, Globe2, Check, CircleAlert, RefreshCw } from 'lucide-react';
import { Combo, Modal, Toggle, TextField, Secret, ErrorLine, NetworkIcon } from './Controls';
import { isPort, goodHost } from './settingsModel';
import { useI18n } from './I18n';
import { api } from './api';
import { BusyButton, Spin, shake } from './Waiting';

export function cleanProxy(value) {
  const { scheme, hostname, port, auth } = value;
  const out = { scheme, hostname: hostname.trim(), port: port.trim(), auth: !!auth };
  if (scheme === 'direct') return { scheme, hostname: '', port: '', auth: false };
  if (auth && value.username) out.username = value.username;
  if (auth && scheme !== 'socks4' && value.password) out.password = value.password;
  return out;
}
export function ProxyForm({ value: p, change, attempted = false }) {
  const {
    t,
    settingsText: { addressSchemes },
  } = useI18n();

  const set = (k, v) => change({ ...p, [k]: v });
  const direct = p.scheme === 'direct';
  return (
    <div className="proxy-form">
      <Combo
        label={t('proxy.type')}
        value={p.scheme}
        onChange={(scheme) =>
          change({ ...p, scheme, password: '', username: '', auth: scheme === 'direct' ? false : p.auth })
        }
        options={addressSchemes.map((o) => ({ ...o, icon: o.value === 'direct' ? Globe2 : ShieldCheck }))}
      />
      {direct ? (
        <p className="muted-note">{t('proxy.remove')}</p>
      ) : (
        <>
          <div className="host-port">
            <TextField
              label={t('proxy.server')}
              placeholder={t('proxy.host')}
              value={p.hostname}
              onChange={(e) => set('hostname', e.target.value)}
              maxLength={254}
              error={attempted && !goodHost(p.hostname) ? t('proxy.badHost') : ''}
            />
            <TextField
              label={t('proxy.port')}
              placeholder="7897"
              inputMode="numeric"
              value={p.port}
              onChange={(e) => set('port', e.target.value)}
              maxLength={6}
              error={attempted && !isPort(p.port) ? t('proxy.validPort') : ''}
            />
          </div>
          <small className="note">{t('proxy.hostNote')}</small>
          <Toggle
            label={t('proxy.auth')}
            description={t('proxy.authHint')}
            value={p.auth}
            onChange={(v) => change(v ? { ...p, auth: true } : cleanProxy({ ...p, auth: false }))}
          />
          {p.auth && (
            <div className="pair">
              <TextField
                label={t('proxy.user')}
                value={p.username || ''}
                onChange={(e) => set('username', e.target.value)}
                placeholder={t('proxy.keep')}
              />
              {p.scheme !== 'socks4' && (
                <Secret
                  label={t('proxy.password')}
                  value={p.password || ''}
                  onChange={(e) => set('password', e.target.value)}
                  placeholder={t('proxy.keep')}
                />
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
// Checks the values in the form, saved or not. Editing them withdraws the last answer.
export function ProxyTest({ proxy }) {
  const {
    t,
    describe,
    settingsText: { proxyIssue },
  } = useI18n();
  const key = JSON.stringify(proxy);
  const [result, report] = useState(null); // { key, latency } or { key, error }
  const [running, run] = useState('');
  const [slow, setSlow] = useState(false);
  const line = useRef(null);
  const request = useRef(null);
  useEffect(() => () => request.current?.abort(), [key]);
  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(() => setSlow(true), 3000);
    return () => clearTimeout(timer);
  }, [running]);
  const busy = running === key;
  const shown = !busy && result?.key === key ? result : null;
  async function test() {
    const issue = proxyIssue(proxy);
    if (issue) {
      report({ key, issue });
      shake(line.current);
      return;
    }
    const controller = (request.current = new AbortController());
    setSlow(false);
    run(key);
    try {
      const { latency } = await api('proxy/test', { proxy: cleanProxy(proxy) }, controller.signal);
      if (!controller.signal.aborted) report({ key, latency });
    } catch (e) {
      if (!controller.signal.aborted) {
        report({ key, error: e.message });
        shake(line.current);
      }
    } finally {
      if (request.current === controller) run('');
    }
  }
  const failed = shown && (shown.error || shown.issue);
  const level = shown?.latency < 150 ? 4 : shown?.latency < 300 ? 3 : shown?.latency < 800 ? 2 : 1;
  return (
    <div className={'proxy-test' + (failed ? ' failed' : shown ? ' passed' : '')}>
      <div ref={line} className="proxy-answer" role="status">
        {shown && !failed ? (
          <span className="meter-four" aria-hidden="true">
            {[1, 2, 3, 4].map((n) => (
              <i key={n} className={n <= level ? 'used' : ''} />
            ))}
          </span>
        ) : (
          failed && <CircleAlert size={16} />
        )}
        <span>
          <b>
            {busy
              ? t(slow ? 'proxy.slow' : 'proxy.testing')
              : failed
                ? shown.issue || describe(shown.error)
                : shown
                  ? t('proxy.reached', { ms: Math.round(shown.latency) })
                  : t('proxy.test')}
          </b>
          <small>
            {shown && !failed
              ? t(level > 3 ? 'proxy.good' : level > 2 ? 'proxy.fair' : 'proxy.poor')
              : t('proxy.testHint')}
          </small>
        </span>
      </div>
      <button
        type="button"
        className="btn secondary small"
        aria-busy={busy || undefined}
        aria-disabled={busy || undefined}
        onClick={() => !busy && test()}
      >
        <Spin active={busy} icon={RefreshCw} size={15} />
        {t(failed && !shown.issue ? 'common.retry' : 'proxy.run')}
      </button>
    </div>
  );
}
export function ProxyDialog({ value, save, close, full, busy, error, conflict, clearError, reload, testable }) {
  const {
    t,
    settingsText: { proxyIssue },
  } = useI18n();

  const [p, set] = useState(value),
    [attempted, mark] = useState(false);
  function commit() {
    mark(true);
    if (!proxyIssue(p)) save({ ...p, hostname: p.hostname.trim() });
  }
  return (
    <Modal
      title={t('proxy.title')}
      onClose={close}
      kind="quick-proxy"
      actions={
        <>
          <button className="btn link to-full" onClick={() => full(p)}>
            <Settings size={16} />
            {t('proxy.all')}
            <ChevronRight size={15} />
          </button>
          <button className="btn plain" onClick={close}>
            {t('common.cancel')}
          </button>
          <BusyButton className="btn primary" icon={Check} busy={busy} onClick={commit}>
            {t('common.save')}
          </BusyButton>
        </>
      }
    >
      <ProxyForm
        value={p}
        change={(v) => {
          clearError();
          set(v);
        }}
        attempted={attempted}
      />
      {testable && <ProxyTest proxy={p} />}
      <ErrorLine>{error || (attempted && proxyIssue(p))}</ErrorLine>
      {conflict && (
        <button className="btn link small" disabled={busy} onClick={reload}>
          {t('common.reload')}
        </button>
      )}
      <small className="note subtle">{t('proxy.credentials')}</small>
    </Modal>
  );
}
export function ProxyLink({ proxy, onClick, disabled }) {
  const {
    t,
    settingsText: { labelProxy },
  } = useI18n();

  return (
    <button
      type="button"
      className="bare proxy-link"
      disabled={disabled}
      onClick={onClick}
      aria-label={t('proxy.status', { scheme: labelProxy(proxy) })}
    >
      <NetworkIcon proxy={proxy} size={18} />
      <span>{t('proxy.title')}</span>
      <span className="proxy-caption">{labelProxy(proxy)}</span>
    </button>
  );
}
