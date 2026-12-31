import React, { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ArrowDown, ArrowLeft, Check, ChevronRight, CircleAlert, FileCode2, RotateCw, X } from 'lucide-react';
import { ErrorLine, IconButton, Modal, fadeOut } from './Controls';
import { SettingsBody, pages } from './Settings';
import { hasDiff } from './settingsModel';
import { useI18n } from './I18n';
import { useMedia } from './Parts';
import { still, timing, useEdges } from './motion';
import { useSheetDrag } from './sheetDrag';
import { BusyButton, shake } from './Waiting';

const PHONE = '(max-width: 670px)';
export const phoneLayout = () => matchMedia(PHONE).matches;

const fields = {
  account: ['lang', 'appId', 'apiHash', 'bind'],
  proxy: ['proxy'],
  channels: ['chats', 'interval'],
  download: ['save', 'txt', 'msgTime', 'types', 'formats'],
  naming: ['dir', 'topicMode', 'date', 'name', 'sep'],
  bot: ['bot', 'botToken', 'allow', 'botFilter', 'botFinal', 'mode'],
  cloud: ['drive', 'adapter', 'remote', 'zip', 'clean'],
  web: ['web', 'host', 'webPort', 'webSecret'],
};

// Settings sit over the queue, which keeps running and keeps its place. The footer never
// moves: the same spot saves, retries, asks about a draft and finally closes the window.
export function SettingsDialog({
  route,
  s,
  saved,
  update,
  engine,
  signed,
  identity,
  logout,
  dirty,
  phase,
  busy,
  issue,
  feedback,
  conflict,
  guard,
  setGuard,
  save,
  discard,
  reload,
  close,
  pageChange,
  showList,
  serverYaml,
  restart,
}) {
  const {
    t,
    jobs: { speed },
    settingsText: { labelProxy, mediaNames },
  } = useI18n();
  const page = route.child;
  const phone = useMedia(PHONE);
  const list = phone && route.list;
  const [yaml, showYaml] = useState(false);
  const [ticked, tick] = useState(false);
  const dialog = useRef(null),
    foot = useRef(null),
    scroll = useRef(null),
    primary = useRef(null),
    heading = useRef(null),
    label = useId();

  const changed = Object.fromEntries(
    pages.map(([key]) => [key, fields[key].filter((k) => hasDiff(s[k], saved[k])).length]),
  );
  const count = Object.values(changed).reduce((a, b) => a + b, 0);
  const saving = phase === 'saving';
  const failed = phase === 'failed' && !!feedback;
  const asking = guard && dirty && !saving;

  useLayoutEffect(() => {
    const el = dialog.current,
      was = document.activeElement;
    el.showModal();
    heading.current?.focus({ preventScroll: true });
    // The two levels slide only once the window itself has arrived.
    const settled = setTimeout(() => el.toggleAttribute('data-settled', true), 400);
    return () => {
      clearTimeout(settled);
      fadeOut(el);
      el.close();
      if (was?.isConnected) was.focus({ preventScroll: true });
    };
  }, []);
  // A press that only closes an open menu must not reach the window behind it.
  const menu = useRef(false);
  useEffect(() => {
    const note = () => (menu.current = !!document.querySelector('.choices:not(.leaving)'));
    window.addEventListener('pointerdown', note, true);
    return () => window.removeEventListener('pointerdown', note, true);
  }, []);
  // Leave with one gesture when nothing is at stake. Otherwise ask in place.
  const pressed = useRef(false);
  const outside = (e) => {
    if (e.target !== e.currentTarget) return false;
    const r = e.currentTarget.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  function leave() {
    if (saving) return;
    if (asking) {
      shake(foot.current);
      return;
    }
    if (dirty) editing.current = document.activeElement;
    close();
  }
  // Return to the field that was being edited, not to the top of the window.
  const editing = useRef(null);
  function stay() {
    setGuard(false);
    const el = editing.current;
    (el?.isConnected && dialog.current.contains(el) ? el : heading.current)?.focus({ preventScroll: true });
  }
  // Escape first withdraws the question, then closes the window.
  const escape = () => (asking ? stay() : leave());
  useEffect(() => {
    if (asking) primary.current?.querySelector('.primary')?.focus({ preventScroll: true });
  }, [asking]);
  useEffect(() => {
    if (failed || issue) shake(foot.current);
  }, [failed, issue?.[1]]);
  useEffect(() => {
    // A new attempt withdraws the last confirmation, even when it starts before the tick has faded.
    tick(phase === 'saved');
    if (phase !== 'saved') return;
    const timer = setTimeout(() => tick(false), 2600);
    return () => clearTimeout(timer);
  }, [phase]);

  const area = useEdges(scroll);

  // A category enters from the side it occupies in the list.
  const order = pages.findIndex(([key]) => key === page);
  const from = useRef(order);
  useLayoutEffect(() => {
    scroll.current?.scrollTo({ top: 0, behavior: 'instant' });
    const step = phone ? 0 : Math.sign(order - from.current) * 10;
    from.current = order;
    const calm = still();
    if (step)
      scroll.current.firstElementChild?.animate(
        calm ? { opacity: [0, 1] } : { opacity: [0, 1], transform: ['translateY(' + step + 'px)', 'none'] },
        timing(calm ? '--fade-duration' : '--move-duration', '--out'),
      );
  }, [page]);
  // On a phone the pressed row leaves with its level, so the new title takes the focus.
  useLayoutEffect(() => {
    if (phone && !dialog.current.contains(document.activeElement)) heading.current?.focus({ preventScroll: true });
  }, [list, page]);
  const running = engine?.jobs.filter((j) => j.kind === 'download' && j.state === 'active') || [];
  const rate = running.reduce((n, j) => n + j.rate, 0);
  const brief = {
    account: signed ? identity?.name : t('account.offline'),
    proxy: labelProxy(s.proxy) + (s.proxy.scheme === 'direct' ? '' : ' · ' + s.proxy.port),
    channels: s.chats.length || t('prefs.off'),
    download: s.types.length + ' / ' + Object.keys(mediaNames).length,
    naming: s.name.length ? s.save : '',
    bot: t(s.bot ? 'prefs.on' : 'prefs.off'),
    cloud: t(s.drive ? 'prefs.on' : 'prefs.off'),
    web: s.web ? s.host + ':' + s.webPort : t('prefs.off'),
  };

  // Phones: the handle and title bar carry the sheet. A draft or a running save keeps it open.
  const swipe = useSheetDrag(dialog, { on: phone, stays: dirty || saving || asking, leave });

  const title = t(list ? 'nav.settings' : pages[order][1]);
  const message = asking ? (
    <strong className="prefs-ask">{t('leave.title')}</strong>
  ) : failed ? (
    <ErrorLine>{feedback}</ErrorLine>
  ) : issue ? (
    <ErrorLine>{issue[1]}</ErrorLine>
  ) : ticked && !dirty ? (
    <span className="prefs-saved">
      <Check size={16} strokeWidth={2.6} />
      {t('prefs.saved')}
    </span>
  ) : (
    <span className="note">{dirty ? t('prefs.changes', { n: count }) : t('settings.synced')}</span>
  );
  return createPortal(
    <dialog
      ref={dialog}
      className="modal prefs"
      aria-labelledby={label}
      data-level={list ? 'list' : 'page'}
      onKeyDown={(e) => {
        // Handle the key itself. Browsers may ignore a second cancelled close request.
        if (e.key !== 'Escape' || e.defaultPrevented || !e.currentTarget.contains(e.target)) return;
        e.preventDefault();
        escape();
      }}
      onCancel={(e) => {
        if (e.target !== e.currentTarget) return;
        e.preventDefault();
        escape();
      }}
      onMouseDown={(e) => {
        // A press beside the window never takes the focus out of it.
        if (e.target === e.currentTarget) e.preventDefault();
      }}
      // Close on a full click that began outside too. A press that only closes a menu does not count.
      onPointerDown={(e) => (pressed.current = outside(e) && !menu.current)}
      onClick={(e) => {
        if (pressed.current && outside(e)) leave();
        pressed.current = false;
      }}
    >
      <div className="prefs-wrap">
        {phone && (
          <div className="prefs-grip" aria-hidden="true" {...swipe}>
            <i />
          </div>
        )}
        {(!phone || list) && (
          <aside className="prefs-rail">
            {!phone && <h2 className="prefs-name">{t('nav.settings')}</h2>}
            <nav aria-label={t('nav.menu')}>
              {pages.map(([key, name, Icon]) => (
                <button
                  key={key}
                  type="button"
                  aria-current={!phone && key === page ? 'page' : undefined}
                  onClick={() => key === page && !phone ? null : pageChange(key)}
                >
                  <Icon size={17} />
                  <span>{t(name)}</span>
                  {phone && <small>{brief[key]}</small>}
                  {issue?.[0] === key ? (
                    <CircleAlert size={15} className="prefs-bad" />
                  ) : (
                    changed[key] > 0 && <i className="prefs-dot" title={t('settings.dirty')} />
                  )}
                  {phone && <ChevronRight size={16} />}
                </button>
              ))}
            </nav>
            {engine && (
              <p className="prefs-live">
                <ArrowDown size={14} />
                {running.length
                  ? t('prefs.live', { n: running.length, speed: speed(rate) })
                  : t('prefs.idle')}
              </p>
            )}
          </aside>
        )}
        <section className="prefs-main" aria-labelledby={label}>
          <header className="prefs-head" {...swipe}>
            {phone && !list && <IconButton icon={ArrowLeft} label={t('common.back')} onClick={showList} />}
            <h1 ref={heading} tabIndex="-1" id={label}>
              {title}
            </h1>
            {!list && (
              <button
                type="button"
                className="bare prefs-yaml"
                aria-label={t('settings.yaml')}
                title={t('settings.yaml')}
                onClick={() => showYaml(true)}
              >
                <FileCode2 size={17} />
                <span>YAML</span>
              </button>
            )}
            <IconButton icon={X} label={t('common.close')} onClick={leave} />
          </header>
          <div className="prefs-scroll settings-space" ref={area} hidden={list} tabIndex={-1}>
            <div className="settings-main" key={page}>
              {restart && (
                <p className="change-notice" role="status">
                  {t('settings.restart')}
                </p>
              )}
              <div className="section-stack">
                <SettingsBody
                  {...{ page, s, update, signed, logout, identity }}
                  login={leave}
                  hasError={!!issue}
                />
              </div>
            </div>
          </div>
          {(!list || dirty || asking || ticked) && (
            <footer
              ref={foot}
              className={'prefs-foot' + (asking ? ' asking' : '') + (failed || issue ? ' failed' : '')}
            >
              <div className="prefs-note" role="status">
                {message}
              </div>
              <div className="actions" ref={primary}>
                {asking ? (
                  <>
                    <button type="button" className="btn plain" onClick={stay}>
                      {t('prefs.stay')}
                    </button>
                    <button
                      type="button"
                      className="btn plain abandon"
                      onClick={() => {
                        discard();
                        close(true);
                      }}
                    >
                      {t('prefs.dropClose')}
                    </button>
                    <BusyButton className="btn primary" icon={Check} busy={saving} onClick={() => save(true)}>
                      {t('prefs.saveClose')}
                    </BusyButton>
                  </>
                ) : dirty ? (
                  <>
                    <button type="button" className="btn plain" disabled={busy} onClick={conflict ? reload : discard}>
                      {t(conflict ? 'common.reload' : 'common.discard')}
                    </button>
                    {!conflict && (
                      <BusyButton
                        className="btn primary"
                        icon={failed ? RotateCw : Check}
                        busy={saving}
                        onClick={() => save()}
                      >
                        {t(failed ? 'common.retry' : 'settings.save')}
                      </BusyButton>
                    )}
                  </>
                ) : (
                  <button type="button" className="btn plain" onClick={leave}>
                    {t('prefs.done')}
                  </button>
                )}
              </div>
            </footer>
          )}
        </section>
      </div>
      {yaml && (
        <Modal title="config.yaml" kind="yaml-modal" onClose={() => showYaml(false)}>
          <p className="note">
            {dirty && <>{t('settings.unsaved')} </>}
            {t('settings.redacted')}
          </p>
          <pre className="code-block" tabIndex="0">
            {serverYaml}
          </pre>
        </Modal>
      )}
    </dialog>,
    document.body,
  );
}
