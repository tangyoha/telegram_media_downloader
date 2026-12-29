import React, { useEffect, useMemo, useState } from 'react';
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
import { LanguageMenu } from './LanguageMenu';
import { useI18n, Message } from './I18n';

function countryOptions(locale) {
  const names = new Intl.DisplayNames([locale], { type: 'region' });
  const english = new Intl.DisplayNames(['en'], { type: 'region' });
  const compare = new Intl.Collator(locale).compare;
  return getCountries()
    .map((value) => ({
      value,
      label: names.of(value),
      hint: '+' + getCountryCallingCode(value),
      search: value + ' ' + english.of(value) + ' +' + getCountryCallingCode(value),
    }))
    .sort((a, b) => compare(a.label, b.label));
}
const logo = '/assets/art/telegram-logo.svg';
const channels = {
  app: 'delivery.app',
  sms: 'delivery.sms',
  call: 'delivery.call',
  missed_call: 'delivery.missed',
  email: 'delivery.email',
  fragment: 'delivery.fragment',
  word: 'delivery.word',
  phrase: 'delivery.phrase',
};

export function Unlock({ unlock, feedback, busy, available, retry, passwordMode, clearError }) {
  const { t } = useI18n();

  const settingPassword = passwordMode === 'setup';
  const reconnect = !available && !!feedback;
  const disabled = reconnect || (busy && available);
  const [password, set] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [attempted, mark] = useState(false);
  const short = settingPassword && (!password.trim() || Array.from(password).length < 8);
  const mismatch = settingPassword && password !== confirmation;
  function submit(e) {
    e.preventDefault();
    if (busy || !available || !password) return;
    mark(true);
    if (short || mismatch) {
      e.currentTarget.querySelectorAll('input')[short ? 0 : 1].focus();
      return;
    }
    unlock(password);
    if (!settingPassword) set('');
  }
  return (
    <div className="login-screen">
      <header className="login-head">
        <Brand />
        <LanguageMenu />
      </header>
      <main className={'auth auth-unlock' + (settingPassword ? ' auth-create-password' : '')}>
        <div className="lock-art">
          <img className="auth-art" src={logo} alt="" />
          <span>
            <LockKeyhole size={23} />
          </span>
        </div>
        <h1>{t(settingPassword ? 'setup.title' : 'unlock.title')}</h1>
        <p className="auth-summary">
          {t(settingPassword ? 'setup.help' : passwordMode === 'pending' ? 'setup.pending' : 'unlock.help')}
        </p>
        <form className="auth-fields" onSubmit={submit}>
          <Secret
            label={t(settingPassword ? 'setup.password' : 'unlock.password')}
            autoComplete={settingPassword ? 'new-password' : 'current-password'}
            required
            disabled={disabled}
            value={password}
            hint={settingPassword ? t('setup.length') : undefined}
            error={attempted && short ? t('validate.secret') : undefined}
            onChange={(e) => {
              clearError();
              set(e.target.value);
            }}
          />
          {settingPassword && (
            <Secret
              label={t('setup.confirm')}
              autoComplete="new-password"
              required
              disabled={disabled}
              value={confirmation}
              error={attempted && mismatch && !short ? t('setup.mismatch') : undefined}
              onChange={(e) => {
                clearError();
                setConfirmation(e.target.value);
              }}
            />
          )}
          <ErrorLine>{feedback}</ErrorLine>
          {!reconnect ? (
            <button
              className="btn primary auth-next"
              disabled={!available || busy || !password || (settingPassword && !confirmation)}
            >
              {settingPassword
                ? t(busy ? 'setup.busy' : 'setup.action')
                : t(busy ? 'unlock.busy' : 'unlock.action')}
            </button>
          ) : (
            <button className="btn primary auth-next" type="button" onClick={retry}>
              {t('unlock.retry')}
            </button>
          )}
        </form>
        {!settingPassword && (
          <details className="password-help">
            <summary>{t('unlock.forgot')}</summary>
            <div>
              <p>
                <Message
                  id="unlock.where"
                  values={{ file: <code>config.yaml</code>, key: <code>web_login_secret</code> }}
                />
              </p>
              <p>
                <Message id="unlock.windows" values={{ exe: <code>tdl.exe</code> }} />
              </p>
              <p>{t('unlock.private')}</p>
            </div>
          </details>
        )}
      </main>
    </div>
  );
}

function QrPanel({ state, fresh, qr, clock, wait, hint }) {
  const { t } = useI18n();

  const [slow, setSlow] = useState(false);
  // Use the server clock, and bound transit time by the request start.
  // Date.now() on the browser can be minutes ahead of Telegram.
  const [elapsed, expire] = useState(null);
  const codeKey = state.attempt + '/' + state.step;
  const deadline = (state.requested ?? state.received) + (state.expires - state.serverTime) - 0.15;
  const valid =
    fresh &&
    state.phase === 'qr' &&
    !!state.token &&
    elapsed !== codeKey &&
    Number.isFinite(deadline) &&
    deadline > Math.max(clock, performance.now() / 1000);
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
  if (valid)
    return (
      <div className="qr-code" aria-label={t('qr.label')} role="img">
        <QRCodeSVG
          title={t('qr.label')}
          aria-label={t('qr.label')}
          value={'tg://login?token=' + state.token}
          size={280}
          level="M"
          marginSize={4}
          fgColor="#101921"
        />
      </div>
    );
  return (
    <div className="qr-code pending">
      {loading ? (
        <div role="status" className="qr-message">
          <LoaderCircle className="qr-loader" aria-hidden="true" />
          {slow
            ? t('qr.slow')
            : !fresh
              ? t('qr.sync')
              : state.phase === 'qr'
                ? t('qr.refresh')
                : t('qr.loading')}
        </div>
      ) : (
        <div className="qr-message">
          <QrCode aria-hidden="true" />
          {qr.waitingForEditor ? (
            <span role="status">{t('qr.editor')}</span>
          ) : qr.ended && !hint ? (
            <span role="status">{t('qr.ended')}</span>
          ) : null}
          <button
            className="btn primary"
            disabled={!qr.canStart || wait > 0}
            onClick={() => qr.start(true)}
          >
            <RefreshCw size={18} />
            {t('qr.new')}
          </button>
        </div>
      )}
    </div>
  );
}

export default function Auth({
  state,
  proxy,
  openProxy,
  settings,
  act,
  logout,
  busy,
  feedback,
  clearError,
  fresh,
  qr,
}) {
  const { t, describe, locale } = useI18n();

  const regions = useMemo(() => countryOptions(locale), [locale]);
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
        <nav aria-label={t('login.options')}>
          <LanguageMenu />
          <ProxyLink disabled={busy} proxy={proxy} onClick={openProxy} />
          <span className="vr" />
          <ConfigLink disabled={busy} onClick={settings} />
          <IconButton disabled={busy} icon={LogOut} label={t('nav.lock')} onClick={logout} />
        </nav>
      </header>
      <main className={'auth auth-' + step}>
        {step === 'setup' && (
          <>
            <img className="auth-art" alt="" src={logo} />
            <h1>{t('login.setup')}</h1>
            <p className="auth-summary">{t('login.setupHint')}</p>
            <button className="btn primary auth-next" onClick={settings}>
              <Settings size={19} />
              {t('login.credentials')}
            </button>
          </>
        )}
        {step === 'qr' && (
          <>
            <QrPanel {...{ state, fresh, qr, clock, wait, hint }} />
            <h1>{t('login.qrTitle')}</h1>
            <ol className="steps">
              <li>
                <span>
                  <Message id="login.open" values={{ app: <strong>Telegram</strong> }} />
                </span>
              </li>
              <li>
                <span>
                  <Message
                    id="login.go"
                    values={{
                      path: (
                        <>
                          <b>{t('nav.settings')}</b>
                          <ChevronRight />
                          <b>{t('login.devices')}</b>
                          <ChevronRight />
                          <b>{t('login.linkDevice')}</b>
                        </>
                      ),
                    }}
                  />
                </span>
              </li>
              <li>
                <span>{t('login.scan')}</span>
              </li>
            </ol>
            <button className="auth-switch" disabled={busy} onClick={() => switchMode('phone')}>
              <Smartphone size={19} />
              {t('login.usePhone')}
            </button>
            {alive && (
              <button
                className="btn plain small cancel-scan"
                disabled={busy}
                onClick={() => switchMode('qr')}
              >
                {t('login.cancelQr')}
              </button>
            )}
          </>
        )}
        {step === 'phone' && (
          <>
            <img src={logo} className="auth-art" alt="" />
            <h1>{t('login.title')}</h1>
            <p className="auth-summary">{t('login.countryHelp')}</p>
            <form className="auth-fields" onSubmit={submit}>
              <Combo
                label={t('login.country')}
                searchable
                options={regions}
                value={country}
                onChange={region}
              />
              <TextField
                label={t('login.phone')}
                autoComplete="tel"
                inputMode="tel"
                value={phone}
                maxLength={25}
                placeholder={t('login.phone')}
                after={!phone.trim().startsWith('+') && <span className="dial">{dial}</span>}
                onChange={(e) => {
                  clearError();
                  number(e.target.value);
                }}
              />
              <button className="btn primary auth-next" disabled={!accepted || busy || wait > 0}>
                {t('login.send')}
              </button>
            </form>
            <button className="auth-switch" onClick={() => switchMode('qr', true)} disabled={busy}>
              <QrCode size={19} />
              {t('login.useQr')}
            </button>
          </>
        )}
        {step === 'code' && (
          <>
            <img className="auth-art" src="/assets/art/monkey.svg" alt="" />
            <h1>{t('login.enterCode')}</h1>
            <p className="auth-summary">
              {t(state.length ? 'login.codeLength' : 'login.codeSource', {
                channel: Object.hasOwn(channels, state.channel) ? t(channels[state.channel]) : 'Telegram',
                n: state.length,
              })}
            </p>
            <form className="auth-fields" onSubmit={submit}>
              <TextField
                key={state.step}
                autoFocus
                label={t('login.code')}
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
                {t('login.next')}
              </button>
            </form>
            {left !== null && (
              <button
                className="auth-switch"
                disabled={busy || left > 0}
                onClick={() => act({ action: 'resend' })}
              >
                {left ? t('login.resendIn', { n: left }) : t('login.resend')}
              </button>
            )}
            <button className="auth-switch" onClick={() => switchMode('phone')} disabled={busy}>
              {t('login.changePhone')}
            </button>
          </>
        )}
        {step === 'password' && (
          <>
            <img
              className="auth-art"
              src={eyes ? '/assets/art/peek.svg' : '/assets/art/cover.svg'}
              alt=""
            />
            <h1>{t('login.twoStep')}</h1>
            <p className="auth-summary">{t('login.twoStepHint')}</p>
            <form className="auth-fields" onSubmit={submit}>
              <TextField
                autoFocus
                key={state.step}
                type={eyes ? 'text' : 'password'}
                label={t('login.password')}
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
                    label={eyes ? t('login.hide') : t('login.show')}
                    onClick={() => show(!eyes)}
                  />
                }
              />
              <button className="btn primary auth-next" disabled={busy || !value}>
                {t('nav.signIn')}
              </button>
            </form>
            <button className="auth-switch" disabled={busy} onClick={() => switchMode(mode)}>
              {t('login.cancel')}
            </button>
          </>
        )}
        {step === 'unavailable' && (
          <>
            <img className="auth-art" src={logo} alt="" />
            <h1>{t('login.unavailable')}</h1>
            <button
              className="btn primary auth-next"
              disabled={busy}
              onClick={() => act({ action: 'retry' })}
            >
              <RefreshCw size={19} />
              {t('login.connectAgain')}
            </button>
            <button className="auth-switch" onClick={openProxy}>
              {t('login.adjustProxy')}
            </button>
          </>
        )}
        {!['phone', 'password', 'code', 'qr', 'unavailable', 'setup'].includes(step) && (
          <>
            <img className="auth-art" src={logo} alt="" />
            <h1 role="status">
              {{
                busy: t('login.busy'),
                starting: t('login.starting'),
                saving: t('login.saving'),
                preparing: t('login.preparing'),
                cancelling: t('login.cancelling'),
              }[step] || t('login.connecting')}
            </h1>
            {alive && step !== 'saving' && (
              <button className="auth-switch" disabled={busy} onClick={() => switchMode(mode)}>
                {t('login.cancel')}
              </button>
            )}
          </>
        )}
        <ErrorLine>{hint}</ErrorLine>
        {wait > 0 && <p className="offline">{t('login.retryIn', { n: wait })}</p>}
        <p className="offline">{t('login.storage')}</p>
      </main>
    </div>
  );
}
