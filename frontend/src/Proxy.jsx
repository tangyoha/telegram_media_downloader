import React, { useState } from 'react';
import { ChevronRight, Settings, ShieldCheck, Globe2, Check } from 'lucide-react';
import { Combo, Modal, Toggle, TextField, Secret, ErrorLine, NetworkIcon } from './Controls';
import { isPort, goodHost } from './settingsModel';
import { useI18n } from './I18n';
import { BusyButton } from './Waiting';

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
export function ProxyDialog({ value, save, close, full, busy, error, conflict, clearError, reload }) {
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
          <button className="btn link to-full" disabled={busy} onClick={() => full(p)}>
            <Settings size={16} />
            {t('proxy.all')}
            <ChevronRight size={15} />
          </button>
          <button className="btn plain" disabled={busy} onClick={close}>
            {t('common.cancel')}
          </button>
          <BusyButton className="btn primary" icon={Check} busy={busy} onClick={commit}>
            {t('common.save')}
          </BusyButton>
        </>
      }
    >
      <fieldset className="proxy-fields" disabled={busy}>
        <ProxyForm
          value={p}
          change={(v) => {
            clearError();
            set(v);
          }}
          attempted={attempted}
        />
      </fieldset>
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
