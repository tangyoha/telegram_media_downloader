import React, { createContext, useContext, useEffect, useLayoutEffect, useMemo, useState } from 'react';
import en from './locales/en.json';
import zh from './locales/zh.json';
import ru from './locales/ru.json';
import uk from './locales/uk.json';
import { jobText } from './jobs';
import { settingsText } from './settingsModel';

const messages = { en, zh, ru, uk };
export const languages = [
  { code: 'zh', locale: 'zh-CN', label: '简体中文' },
  { code: 'en', locale: 'en', label: 'English' },
  { code: 'ru', locale: 'ru', label: 'Русский' },
  { code: 'uk', locale: 'uk', label: 'Українська' },
];
const storageKey = 'tmd.web.lang';
const Context = createContext(null);
export const useI18n = () => useContext(Context);

function browserLanguage() {
  const preferred = navigator.languages?.length ? navigator.languages : [navigator.language];
  for (const raw of preferred) {
    const tag = typeof raw === 'string' ? raw.toLowerCase().split(/[-_]/)[0] : '';
    const code = tag === 'ua' ? 'uk' : tag;
    if (Object.hasOwn(messages, code)) return code;
  }
  return 'en';
}

function readPreference() {
  try {
    const code = localStorage.getItem(storageKey);
    if (Object.hasOwn(messages, code)) return code;
  } catch {
    // Private browsing may disable storage entirely.
  }
  return 'auto';
}

// Different causes that mean the same to the user.
const sameError = {
  no_channel: 'peer_not_resolved',
  channel_invalid: 'peer_not_resolved',
  invalid_peer: 'peer_not_resolved',
  rpc_call_fail: 'rpc_server',
  sender_dropped: 'rpc_server',
  timeout: 'rpc_server',
};
const placeholder = /\{([a-zA-Z]\w*)\}/g;
function translations(language) {
  const locale = languages.find((item) => item.code === language).locale;
  const catalog = messages[language];
  function t(key, values) {
    const text = Object.hasOwn(catalog, key) ? catalog[key] : Object.hasOwn(en, key) ? en[key] : key;
    // Never parse a substituted filename, channel, or error as another message.
    return values
      ? text.replace(placeholder, (match, name) =>
          Object.hasOwn(values, name) ? String(values[name]) : match,
        )
      : text;
  }
  function describe(code) {
    if (!code) return '';
    if (code === 'album_incomplete') return t('error.album_incomplete_no_ids');
    if (typeof code !== 'string' || !/^[a-z_0-9]{1,48}$/.test(code)) return t('error.generic');
    const key = 'error.' + (sameError[code] || code);
    return Object.hasOwn(en, key) ? t(key) : t('error.unknown', { code });
  }
  function describeJob(job) {
    const missing = job.missingAlbumIds;
    if (job.error === 'album_incomplete' && Array.isArray(missing) && missing.length)
      return t('error.album_incomplete', { ids: missing.map((id) => '#' + id).join(', ') });
    return describe(job.error);
  }
  return { language, locale, t, describe, describeJob, jobs: jobText(t, locale), settingsText: settingsText(t) };
}

export function LanguageProvider({ children }) {
  const [preference, setPreference] = useState(readPreference);
  const [automatic, setAutomatic] = useState(browserLanguage);
  const code = preference === 'auto' ? automatic : preference;
  const value = useMemo(() => translations(code), [code]);

  useLayoutEffect(() => {
    document.documentElement.lang = value.locale;
  }, [value]);
  useEffect(() => {
    const detect = () => setAutomatic(browserLanguage());
    // Ignore QR leases and other applications on the same origin.
    const sync = (e) => {
      if (e.key === storageKey || e.key === null) setPreference(readPreference());
    };
    window.addEventListener('languagechange', detect);
    window.addEventListener('storage', sync);
    return () => {
      window.removeEventListener('languagechange', detect);
      window.removeEventListener('storage', sync);
    };
  }, []);

  function choose(next) {
    if (next !== 'auto' && !Object.hasOwn(messages, next)) return;
    setPreference(next);
    try {
      if (next === 'auto') localStorage.removeItem(storageKey);
      else localStorage.setItem(storageKey, next);
    } catch {
      // The selection still works in this tab.
    }
  }
  return <Context.Provider value={{ ...value, preference, choose }}>{children}</Context.Provider>;
}

// Named slots let translators move emphasized text without embedding markup.
export function Message({ id, values }) {
  const { t } = useI18n();
  return t(id)
    .split(placeholder)
    .map((part, i) =>
      i % 2 ? (
        <React.Fragment key={i}>{Object.hasOwn(values, part) ? values[part] : null}</React.Fragment>
      ) : (
        part
      ),
    );
}
