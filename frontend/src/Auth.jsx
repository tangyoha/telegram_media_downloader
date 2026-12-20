import React, { useEffect, useState } from 'react';
import { QRCodeSVG } from 'qrcode.react';
import { getCountries, getCountryCallingCode } from 'libphonenumber-js/min';
import {
  ChevronRight,
  Smartphone,
  QrCode,
  Eye,
  EyeOff,
  LockKeyhole,
  LogOut,
  Settings,
  RefreshCw,
  LoaderCircle,
} from 'lucide-react';
import { Brand, TextField, Secret, Combo, IconButton, ErrorLine, ConfigLink } from './Controls';
import { ProxyLink } from './Proxy';
import { describe } from './api';

const names = new Intl.DisplayNames(['zh-CN'], { type: 'region' });
const intl = new Intl.DisplayNames(['en'], { type: 'region' });
const regions = getCountries()
  .map((value) => ({
    value,
    label: names.of(value),
    hint: '+' + getCountryCallingCode(value),
    search: value + ' ' + intl.of(value) + ' +' + getCountryCallingCode(value),
  }))
  .sort((a, b) => a.label.localeCompare(b.label, 'zh-CN'));
const logo = '/assets/art/telegram-logo.svg';
const channels = {
  app: '其他设备上的 Telegram',
  sms: '手机短信',
  call: '语音来电',
  missed_call: '未接来电',
  email: '电子邮箱',
  fragment: 'Fragment',
  word: '短信中的单词',
  phrase: '短信中的短语',
};

export function Unlock({ unlock, feedback, busy, available, retry }) {
  const [password, set] = useState('');
  return (
    <div className="login-screen">
      <header className="login-head">
        <Brand />
      </header>
      <main className="auth auth-unlock">
        <div className="lock-art">
          <img className="auth-art" src={logo} alt="" />
          <span>
            <LockKeyhole size={23} />
          </span>
        </div>
        <h1>解锁下载器</h1>
        <p className="auth-summary">使用此实例的 Web 管理密码。</p>
        <form
          className="auth-fields"
          onSubmit={(e) => {
            e.preventDefault();
            if (!busy && password) {
              unlock(password);
              set('');
            }
          }}
        >
          <Secret
            label="Web 管理密码"
            stored={false}
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => set(e.target.value)}
          />
          <ErrorLine>{feedback}</ErrorLine>
          {available ? (
            <button className="btn primary auth-next" disabled={busy || !password}>
              {busy ? '正在验证…' : '解锁'}
            </button>
          ) : (
            <button className="btn primary auth-next" type="button" onClick={retry}>
              重新连接
            </button>
          )}
        </form>
        <p className="offline">管理密码由服务器的 web_login_secret 设置。</p>
      </main>
    </div>
  );
}

function QrPanel({ state, fresh, qr, clock, wait, hint }) {
  const [slow, setSlow] = useState(false);
  // Use the server clock, and bound transit time by the request start.
  // Date.now() on the browser can be minutes ahead of Telegram.
  const [elapsed, expire] = useState(null);
  const codeKey = state.attempt + '/' + state.step;
  const deadline = (state.requested ?? state.received) + (state.expires - state.serverTime) - 0.15;
  const valid = fresh && state.phase === 'qr' && !!state.token && elapsed !== codeKey &&
    Number.isFinite(deadline) && deadline > Math.max(clock, performance.now() / 1000);
  useEffect(() => {
    if (!valid) return;
    const id = setTimeout(() => expire(codeKey), Math.max(0, deadline * 1000 - performance.now()));
    return () => clearTimeout(id);
  }, [codeKey, deadline, valid]);
  const loading = !fresh || qr.loading || !!state.attempt;
  useEffect(() => {
    setSlow(false);
    if (!fresh || valid || !loading) return;
    const timer = setTimeout(() => setSlow(true), 15000);
    return () => clearTimeout(timer);
  }, [valid, loading, fresh]);
  if (valid) return (
    <div className="qr-code" aria-label="Telegram 登录二维码" role="img">
      <QRCodeSVG title="Telegram 登录二维码" aria-label="Telegram 登录二维码"
        value={'tg://login?token=' + state.token}
        size={280} level="M" marginSize={4} fgColor="#101921" />
    </div>
  );
  return (
    <div className="qr-code pending">
      {loading ? (
        <div role="status" className="qr-message">
          <LoaderCircle className="qr-loader" aria-hidden="true" />
          {slow ? '等待时间较长，请检查代理或取消扫码后重试。' :
            !fresh ? '正在同步登录状态…' :
            state.phase === 'qr' ? '正在刷新二维码…' : '正在加载二维码…'}
        </div>
      ) : (
        <div className="qr-message">
          <QrCode aria-hidden="true" />
          {qr.waitingForEditor ? <span role="status">另一个页面正在修改设置</span> :
            qr.ended && !hint ? <span role="status">上次扫码已结束</span> : null}
          <button className="btn primary" disabled={!qr.canStart || wait > 0}
            onClick={() => qr.start(true)}>
            <RefreshCw size={18} />重新获取二维码
          </button>
        </div>
      )}
    </div>
  );
}

export default function Auth({ state, proxy, openProxy, settings, act, logout, busy, feedback, clearError, fresh, qr }) {
  const { mode, setMode } = qr;
  const [country, region] = useState('CN'),
    [phone, number] = useState(''),
    [value, input] = useState(''),
    [eyes, show] = useState(false),
    [clock, tick] = useState(() => performance.now() / 1000);
  const now = (state.serverTime || 0) + Math.max(0, clock - state.received);
  const kind = state.phase;
  const step = kind === 'required' || (kind === 'starting' && mode === 'qr') ? mode : kind;
  const dial = '+' + getCountryCallingCode(country);
  const phoneValue = phone.trim().replace(/[()\s-]/g, '');
  const full = phoneValue.startsWith('+') ? phoneValue : dial + phoneValue;
  const accepted = /^\+[1-9]\d{4,14}$/.test(full);
  const alive = state.attempt;
  const wait = Math.max(state.retryAfter || 0, step === 'phone' ? state.phoneAfter || 0 : 0);
  const left = state.resendAt ? Math.max(0, Math.ceil(state.resendAt - now)) : null;
  const hint = feedback || describe(state.error);
  useEffect(() => {
    const id = setInterval(() => tick(performance.now() / 1000), 500);
    return () => clearInterval(id);
  }, []);
  useEffect(() => {
    input('');
    show(false);
  }, [state.attempt, state.step]);
  const submit = (e) => {
    e.preventDefault();
    if (busy) return;
    if (step === 'phone' && accepted && !wait) {
      number('');
      act({ action: 'start', method: 'phone', phone: full });
    }
    if ((step === 'code' || step === 'password') && value) {
      act({ action: step, value: step === 'code' ? value.trim() : value });
      input('');
    }
  };
  async function switchMode(next, resume = false) {
    if (busy) return;
    clearError();
    if (!resume) qr.pause();
    input('');
    number('');
    if (alive && !(await act({ action: 'cancel' }))) return;
    setMode(next);
    if (resume) await qr.start(true);
  }
  return (
    <div className="login-screen">
      <header className="login-head">
        <Brand />
        <nav aria-label="登录选项">
          <ProxyLink disabled={busy} proxy={proxy} onClick={openProxy} />
          <span className="vr" />
          <ConfigLink disabled={busy} onClick={settings} />
          <IconButton disabled={busy} icon={LogOut} label="锁定管理页" onClick={logout} />
        </nav>
      </header>
      <main className={'auth auth-' + step}>
        {step === 'setup' && (
          <>
            <img className="auth-art" alt="" src={logo} />
            <h1>连接 Telegram</h1>
            <p className="auth-summary">
              先在账号设置里填写 Telegram 应用的 API ID 和 API Hash，再扫码或用手机号登录。
            </p>
            <button className="btn primary auth-next" onClick={settings}>
              <Settings size={19} />
              设置应用凭证
            </button>
          </>
        )}
        {step === 'qr' && (
          <>
            <QrPanel {...{ state, fresh, qr, clock, wait, hint }} />
            <h1>通过二维码登录 Telegram</h1>
            <ol className="steps">
              <li>
                <span>
                  在手机上打开 <strong>Telegram</strong>
                </span>
              </li>
              <li>
                <span>
                  进入 <b>设置</b>
                  <ChevronRight />
                  <b>设备</b>
                  <ChevronRight />
                  <b>连接桌面设备</b>
                </span>
              </li>
              <li>
                <span>扫描二维码，确认授权此下载器</span>
              </li>
            </ol>
            <button className="auth-switch" disabled={busy} onClick={() => switchMode('phone')}>
              <Smartphone size={19} />
              使用手机号登录
            </button>
            {alive && (
              <button
                className="btn plain small cancel-scan"
                disabled={busy}
                onClick={() => switchMode('qr')}
              >
                取消扫码
              </button>
            )}
          </>
        )}
        {step === 'phone' && (
          <>
            <img src={logo} className="auth-art" alt="" />
            <h1>登录 Telegram</h1>
            <p className="auth-summary">请选择国家或地区，再输入手机号。</p>
            <form className="auth-fields" onSubmit={submit}>
              <Combo label="国家或地区" searchable options={regions} value={country} onChange={region} />
              <TextField
                label="手机号码"
                autoComplete="tel"
                inputMode="tel"
                value={phone}
                maxLength={25}
                placeholder="手机号码"
                after={!phone.trim().startsWith('+') && <span className="dial">{dial}</span>}
                onChange={(e) => {
                  clearError();
                  number(e.target.value);
                }}
              />
              <button className="btn primary auth-next" disabled={!accepted || busy || wait > 0}>
                发送验证码
              </button>
            </form>
            <button className="auth-switch" onClick={() => switchMode('qr', true)} disabled={busy}>
              <QrCode size={19} />
              使用二维码登录
            </button>
          </>
        )}
        {step === 'code' && (
          <>
            <img className="auth-art" src="/assets/art/monkey.svg" alt="" />
            <h1>输入验证码</h1>
            <p className="auth-summary">
              请查看{channels[state.channel] || 'Telegram'}，输入{state.length ? state.length + ' 位' : ''}
              验证码。
            </p>
            <form className="auth-fields" onSubmit={submit}>
              <TextField
                key={state.step}
                autoFocus
                label="验证码"
                autoComplete="one-time-code"
                inputMode={['word', 'phrase', 'email'].includes(state.channel) ? 'text' : 'numeric'}
                maxLength={state.length || 128}
                value={value}
                onChange={(e) => {
                  clearError();
                  input(e.target.value);
                }}
              />
              <button className="btn primary auth-next" disabled={busy || !value.trim()}>
                下一步
              </button>
            </form>
            {left !== null && (
              <button
                className="auth-switch"
                disabled={busy || left > 0}
                onClick={() => act({ action: 'resend' })}
              >
                {left ? left + ' 秒后可重发' : '重新发送验证码'}
              </button>
            )}
            <button className="auth-switch" onClick={() => switchMode('phone')} disabled={busy}>
              更换手机号
            </button>
          </>
        )}
        {step === 'password' && (
          <>
            <img className="auth-art" src={eyes ? '/assets/art/peek.svg' : '/assets/art/cover.svg'} alt="" />
            <h1>两步验证</h1>
            <p className="auth-summary">此账号已开启两步验证，请输入 Telegram 云密码。</p>
            <form className="auth-fields" onSubmit={submit}>
              <TextField
                autoFocus
                key={state.step}
                type={eyes ? 'text' : 'password'}
                label="两步验证密码"
                autoComplete="off"
                value={value}
                maxLength={1024}
                onChange={(e) => {
                  clearError();
                  input(e.target.value);
                }}
                after={
                  <IconButton
                    icon={eyes ? EyeOff : Eye}
                    label={eyes ? '隐藏密码' : '显示密码'}
                    onClick={() => show(!eyes)}
                  />
                }
              />
              <button className="btn primary auth-next" disabled={busy || !value}>
                登录
              </button>
            </form>
            <button className="auth-switch" disabled={busy} onClick={() => switchMode(mode)}>
              取消登录
            </button>
          </>
        )}
        {step === 'unavailable' && (
          <>
            <img className="auth-art" src={logo} alt="" />
            <h1>连接暂时不可用</h1>
            <button
              className="btn primary auth-next"
              disabled={busy}
              onClick={() => act({ action: 'retry' })}
            >
              <RefreshCw size={19} />
              重试连接
            </button>
            <button className="auth-switch" onClick={openProxy}>
              调整网络代理
            </button>
          </>
        )}
        {!['phone', 'password', 'code', 'qr', 'unavailable', 'setup'].includes(step) && (
          <>
            <img className="auth-art" src={logo} alt="" />
            <h1 role="status">
              {{
                busy: '另一位管理员正在登录',
                starting: '正在请求登录…',
                saving: '正在保存授权…',
                preparing: '正在加载任务…',
                cancelling: '正在取消…',
              }[step] || '正在连接…'}
            </h1>
            {alive && step !== 'saving' && (
              <button className="auth-switch" disabled={busy} onClick={() => switchMode(mode)}>
                取消登录
              </button>
            )}
          </>
        )}
        <ErrorLine>{hint}</ErrorLine>
        {wait > 0 && <p className="offline">{wait} 秒后可重试</p>}
        <p className="offline">登录后，下载器会在服务器上加密保存 Telegram 会话。</p>
      </main>
    </div>
  );
}
