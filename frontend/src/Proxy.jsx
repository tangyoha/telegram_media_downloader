import React, { useState } from 'react';
import { ChevronRight, Settings, ShieldCheck, Globe2 } from 'lucide-react';
import { Combo, Modal, Toggle, TextField, Secret, ErrorLine, NetworkIcon } from './Controls';
import { addressSchemes, proxyIssue, labelProxy, isPort, goodHost } from './settingsModel';

export function cleanProxy(value) {
  const { scheme, hostname, port, auth } = value;
  const out = { scheme, hostname: hostname.trim(), port: port.trim(), auth: !!auth };
  if (scheme === 'direct') return { scheme, hostname: '', port: '', auth: false };
  if (auth && value.username) out.username = value.username;
  if (auth && scheme !== 'socks4' && value.password) out.password = value.password;
  return out;
}
export function ProxyForm({ value: p, change, attempted = false }) {
  const set = (k, v) => change({ ...p, [k]: v });
  const direct = p.scheme === 'direct';
  return (
    <div className="proxy-form">
      <Combo
        label="代理类型"
        value={p.scheme}
        onChange={(scheme) =>
          change({ ...p, scheme, password: '', username: '', auth: scheme === 'direct' ? false : p.auth })
        }
        options={addressSchemes.map((o) => ({ ...o, icon: o.value === 'direct' ? Globe2 : ShieldCheck }))}
      />
      {direct ? (
        <p className="muted-note">下载器将直接连接 Telegram。保存后将移除代理配置。</p>
      ) : (
        <>
          <div className="host-port">
            <TextField
              label="服务器地址"
              placeholder="IP 或主机名"
              value={p.hostname}
              onChange={(e) => set('hostname', e.target.value)}
              maxLength={254}
              error={attempted && !goodHost(p.hostname) ? '地址格式有误' : ''}
            />
            <TextField
              label="端口"
              placeholder="7897"
              inputMode="numeric"
              value={p.port}
              onChange={(e) => set('port', e.target.value)}
              maxLength={6}
              error={attempted && !isPort(p.port) ? '1 至 65535' : ''}
            />
          </div>
          <small className="note">地址以下载器所在设备为准。容器内的 127.0.0.1 指向容器自身。</small>
          <Toggle
            label="使用身份验证"
            description="按代理要求填写凭证"
            value={p.auth}
            onChange={(v) => change(v ? { ...p, auth: true } : cleanProxy({ ...p, auth: false }))}
          />
          {p.auth && (
            <div className="pair">
              <TextField
                label="代理用户名"
                value={p.username || ''}
                onChange={(e) => set('username', e.target.value)}
                placeholder="已保存可留空"
              />
              {p.scheme !== 'socks4' && (
                <Secret
                  label="代理密码"
                  value={p.password || ''}
                  onChange={(e) => set('password', e.target.value)}
                  placeholder="已保存可留空"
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
  const [p, set] = useState(value),
    [attempted, mark] = useState(false);
  function commit() {
    mark(true);
    if (!proxyIssue(p)) save({ ...p, hostname: p.hostname.trim() });
  }
  return (
    <Modal
      title="代理设置"
      onClose={close}
      kind="quick-proxy"
      actions={
        <>
          <button className="btn link to-full" onClick={() => full(p)}>
            <Settings size={16} />
            全部设置
            <ChevronRight size={15} />
          </button>
          <button className="btn plain" onClick={close}>
            取消
          </button>
          <button className="btn primary" disabled={busy} onClick={commit}>
            保存
          </button>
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
      <ErrorLine>{error || (attempted && proxyIssue(p))}</ErrorLine>
      {conflict && (
        <button className="btn link small" disabled={busy} onClick={reload}>
          放弃编辑并重新载入
        </button>
      )}
      <small className="note subtle">更新代理服务器时请重新填写凭证。SOCKS4 仅支持用户名。</small>
    </Modal>
  );
}
export function ProxyLink({ proxy, onClick, disabled }) {
  return (
    <button
      type="button"
      className="bare proxy-link"
      disabled={disabled}
      onClick={onClick}
      aria-label={'代理设置，' + labelProxy(proxy)}
    >
      <NetworkIcon proxy={proxy} size={18} />
      <span>代理设置</span>
      <span className="proxy-caption">{labelProxy(proxy)}</span>
    </button>
  );
}
