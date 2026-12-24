import React, { useState } from 'react';
import {
  UserRound,
  Globe2,
  Download,
  FolderOpen,
  ListVideo,
  Bot,
  CloudUpload,
  PanelTop,
  Plus,
  Trash2,
  FileCode2,
  Check,
  ArrowRight,
  FilePenLine,
  LogOut,
  LockKeyhole,
  RadioTower,
  CheckCircle2,
  ArrowUp,
  ArrowDown,
  FolderTree,
  Settings2,
} from 'lucide-react';
import { TextField, Secret, Combo, Modal, Toggle, Tick, Confirm, IconButton, ErrorLine } from './Controls';
import { sampleName, newChannel } from './settingsModel';
import { useI18n, languages } from './I18n';
import { ProxyForm } from './Proxy';
export const pages = [
  ['account', 'page.account', UserRound],
  ['proxy', 'page.proxy', Globe2],
  ['channels', 'page.channels', ListVideo],
  ['download', 'page.download', Download],
  ['naming', 'page.naming', FolderTree],
  ['bot', 'page.bot', Bot],
  ['cloud', 'page.cloud', CloudUpload],
  ['web', 'page.web', PanelTop],
];
// The downloader's YAML uses UA. The Web interface uses the BCP 47 code uk.
const messageLanguages = languages.map(({ code, label }) => ({
  value: code === 'uk' ? 'UA' : code.toUpperCase(),
  label,
}));
function Section({ title, action, info, children }) {
  return (
    <section className="settings-section">
      <div className="section-title">
        <h2>{title}</h2>
        {action}
      </div>
      {info && <p className="section-info">{info}</p>}
      {children}
    </section>
  );
}
const topicModes = ['topic', 'topic_id', 'topic_title'];

function Order({ options, selected, set, group }) {
  const {
    t,
    settingsText: { prefixNames },
  } = useI18n();

  const topic = group === 'path' && selected.find((id) => topicModes.includes(id));
  function move(i, d) {
    const a = [...selected];
    a.splice(i + d, 0, a.splice(i, 1)[0]);
    set(a);
  }
  return (
    <div className="order">
      {selected.map((id, i) => (
        <div className="order-item" key={id}>
          <span className="index-num">{i + 1}</span>
          <span>{prefixNames[id]}</span>
          <IconButton
            label={t('naming.up', { field: prefixNames[id] })}
            disabled={!i}
            icon={ArrowUp}
            onClick={() => move(i, -1)}
          />
          <IconButton
            label={t('naming.down', { field: prefixNames[id] })}
            disabled={i === selected.length - 1}
            icon={ArrowDown}
            onClick={() => move(i, 1)}
          />
          <IconButton
            label={t('naming.remove', { field: prefixNames[id] })}
            disabled={group === 'name' && selected.length === 1}
            icon={Trash2}
            onClick={() => set(selected.filter((v) => v !== id))}
          />
        </div>
      ))}
      {topic && (
        <>
          <Combo
            label={t('naming.topicMode')}
            value={topic}
            options={topicModes.map((value) => ({ value, label: prefixNames[value] }))}
            onChange={(value) => set(selected.map((id) => (id === topic ? value : id)))}
          />
          <p className="note">{t('naming.topicHint')}</p>
        </>
      )}
      {!selected.length && <p className="note">{t('naming.root')}</p>}
      {options.some((o) => !selected.includes(o)) && (
        <div className="add-options">
          {options
            .filter((o) => !selected.includes(o))
            .map((o) => (
              <button className="link-btn" key={o} onClick={() => set([...selected, o])}>
                <Plus size={15} />
                {t('naming.add', { field: prefixNames[o] })}
              </button>
            ))}
        </div>
      )}
    </div>
  );
}
function ChannelForm({ list, index, close, apply }) {
  const {
    t,
    settingsText: { channelError },
  } = useI18n();

  const [row, write] = useState(list[index] || newChannel),
    [tried, setTried] = useState(false);
  const problem = channelError(
    row,
    list.filter((_, i) => i !== index),
    list[index],
  );
  const bind = (k) => ({ value: row[k], onChange: (e) => write({ ...row, [k]: e.target.value }) });
  function save() {
    setTried(true);
    if (!problem) {
      const cleaned = { ...row, id: row.id.trim(), dest: row.dest.trim(), filter: row.filter.trim() };
      apply(index < 0 ? [...list, cleaned] : list.map((c, i) => (i === index ? cleaned : c)));
      close();
    }
  }
  return (
    <Modal
      title={t(index < 0 ? 'channel.add' : 'channel.edit')}
      onClose={close}
      actions={
        <>
          <button className="btn plain" onClick={close}>
            {t('common.cancel')}
          </button>
          <button className="btn primary" onClick={save}>
            {index < 0 ? t('common.add') : t('common.apply')}
          </button>
        </>
      }
    >
      <div className="form-stack">
        <TextField
          label={t('create.peer')}
          data-initial
          placeholder={t('channel.sample')}
          {...bind('id')}
        />
        <div className="pair">
          <TextField
            label={t('create.from')}
            inputMode="numeric"
            placeholder={t('channel.start')}
            {...bind('from')}
          />
          <TextField
            label={t('create.to')}
            inputMode="numeric"
            placeholder={t('channel.end')}
            {...bind('to')}
          />
        </div>
        <small className="note">{t('channel.rangeHint')}</small>
        <TextField
          label={t('channel.limit')}
          placeholder={t('channel.unlimited')}
          inputMode="numeric"
          {...bind('limit')}
        />
        <TextField label={t('channel.filter')} placeholder={t('channel.expression')} {...bind('filter')} />
        <TextField label={t('channel.dest')} placeholder={t('create.peer')} {...bind('dest')} />
        <small className="note">{t('channel.saveHint')}</small>
        <ErrorLine>{tried && problem}</ErrorLine>
      </div>
    </Modal>
  );
}
function Channels({ list, apply }) {
  const { t } = useI18n();

  const [editor, edit] = useState(null),
    [removing, remove] = useState(null);
  return (
    <>
      <Section
        title={t('channel.auto')}
        info={t('channel.hint')}
        action={
          <button className="btn secondary small" onClick={() => edit(-1)}>
            <Plus size={16} />
            {t('channel.create')}
          </button>
        }
      >
        <div className="channel-list">
          {!list.length && (
            <div className="empty-small">
              <ListVideo size={28} />
              {t('channel.none')}
            </div>
          )}
          {list.map((c, i) => (
            <div key={c.id} className="channel-item">
              <span className="channel-art">
                <RadioTower size={20} />
              </span>
              <button className="channel-title" onClick={() => edit(i)}>
                <strong>{c.id}</strong>
                <small>
                  {+c.from === +c.to && +c.from
                    ? t('tasks.message', { id: c.from })
                    : t('channel.range', {
                        from: +c.from ? '#' + c.from : t('channel.earliest'),
                        to: +c.to ? '#' + c.to : t('channel.latest'),
                      })}
                  {+c.limit ? ' · ' + t('channel.batch', { n: c.limit }) : ''}
                  {c.filter ? ' · ' + t('channel.filtered') : ''}
                  {c.dest ? ' · ' + t('channel.upload', { dest: c.dest }) : ''}
                </small>
              </button>
              <IconButton
                icon={FilePenLine}
                label={t('channel.editLabel', { channel: c.id })}
                onClick={() => edit(i)}
              />
              <IconButton
                icon={Trash2}
                label={t('channel.removeLabel', { channel: c.id })}
                onClick={() => remove(i)}
              />
            </div>
          ))}
        </div>
      </Section>
      {editor !== null && <ChannelForm list={list} index={editor} close={() => edit(null)} apply={apply} />}
      {removing !== null && (
        <Confirm
          title={t('channel.remove')}
          danger
          label={t('common.remove')}
          close={() => remove(null)}
          confirm={() => {
            apply(list.filter((_, i) => i !== removing));
            remove(null);
          }}
        >
          {t('channel.removeHint', { channel: list[removing].id })}
        </Confirm>
      )}
    </>
  );
}
function SettingsBody({ page, s, update, hasError, signed, login, logout, identity }) {
  const {
    t,
    settingsText: { mediaNames },
  } = useI18n();

  const bind = (k) => ({ value: s[k], onChange: (e) => update({ [k]: e.target.value }) });
  const ctrl = (k) => ({ value: s[k], onChange: (v) => update({ [k]: v }) });
  if (page === 'account')
    return (
      <>
        <div className="account-row">
          <span className="avatar">
            <UserRound size={28} />
          </span>
          <div className="row-copy">
            <strong>{signed ? identity?.name : t('account.offline')}</strong>
            <small>{signed ? t('account.user', { id: identity?.id }) : t('account.signInHelp')}</small>
          </div>
          {signed ? (
            <button className="btn plain small" onClick={logout}>
              <LogOut size={16} />
              {t('nav.lock')}
            </button>
          ) : (
            <button className="btn secondary small" onClick={login}>
              {t('account.signIn')}
              <ArrowRight size={16} />
            </button>
          )}
        </div>
        <Section title={t('account.application')} info={signed ? t('account.locked') : t('account.hint')}>
          {signed ? (
            <dl className="locked-info">
              <div>
                <dt>API ID</dt>
                <dd>{s.appId}</dd>
              </div>
              <div>
                <dt>API Hash</dt>
                <dd>
                  <LockKeyhole size={14} />
                  {s.hasApiHash ? t('account.set') : t('account.unset')}
                </dd>
              </div>
              <div>
                <dt>{t('account.bound')}</dt>
                <dd>{s.bind || t('account.unrestricted')}</dd>
              </div>
            </dl>
          ) : (
            <>
              <div className="pair">
                <TextField label="API ID" readOnly={signed} inputMode="numeric" {...bind('appId')} />
                <Secret label="API Hash" readOnly={signed} {...bind('apiHash')} stored={s.hasApiHash} />
              </div>
              <TextField
                label={t('account.bind')}
                readOnly={signed}
                placeholder={t('account.any')}
                inputMode="numeric"
                {...bind('bind')}
                hint={t('account.bindHint')}
              />
            </>
          )}
        </Section>
        <Section title={t('account.general')}>
          <Combo label={t('account.messages')} options={messageLanguages} {...ctrl('lang')} />
          <small className="note">{t('account.messageHint')}</small>
        </Section>
      </>
    );
  if (page === 'proxy')
    return (
      <>
        <Section title={t('account.connection')} info={t('account.proxyHint')}>
          <ProxyForm value={s.proxy} change={(proxy) => update({ proxy })} attempted={hasError} />
        </Section>
        <small className="note">{t('proxy.changed')}</small>
      </>
    );
  if (page === 'channels') return <Channels list={s.chats} apply={(chats) => update({ chats })} />;
  if (page === 'download')
    return (
      <>
        <Section title={t('download.local')}>
          <TextField
            label={t('download.folder')}
            {...bind('save')}
            after={<FolderOpen size={18} />}
            hint={t('download.hint')}
          />
          <div className="setting-line">
            <span className="row-copy">
              <strong>{t('download.scheduler')}</strong>
              <small>
                {Number.isInteger(s.prefetchLimit) && Number.isInteger(s.connectionLimit)
                  ? t('download.limits', { prefetch: s.prefetchLimit, connections: s.connectionLimit })
                  : t('download.limitFallback')}
              </small>
            </span>
            <span className="auto-mode">
              <Settings2 size={16} />
              {s.autoSchedule ? t('download.auto') : t('download.legacy')}
            </span>
          </div>
          <Toggle label={t('download.text')} description={t('download.textHint')} {...ctrl('txt')} />
        </Section>
        <Section title={t('download.types')}>
          <div className="types-grid">
            {Object.entries(mediaNames).map(([k, label]) => (
              <Tick
                key={k}
                label={label}
                value={s.types.includes(k)}
                onChange={(on) =>
                  update({
                    types: Object.keys(mediaNames).filter((v) => (v === k ? on : s.types.includes(v))),
                  })
                }
              />
            ))}
          </div>
        </Section>
        {['audio', 'document', 'video'].some((k) => s.types.includes(k)) && (
          <Section title={t('download.formats')} info={t('download.formatHint')}>
            <div className="format-grid">
              {['video', 'audio', 'document']
                .filter((k) => s.types.includes(k))
                .map((k) => (
                  <TextField
                    key={k}
                    label={t('download.format', { type: mediaNames[k] })}
                    value={s.formats[k]}
                    onChange={(e) => update({ formats: { ...s.formats, [k]: e.target.value } })}
                  />
                ))}
            </div>
          </Section>
        )}
      </>
    );
  if (page === 'naming')
    return (
      <>
        <div className="path-example">
          <div>
            <FolderOpen size={18} />
            {t('naming.example')}
          </div>
          <code>{sampleName(s)}</code>
        </div>
        <Section title={t('naming.folders')}>
          <Order
            group="path"
            options={['chat_title', 'media_datetime', 'media_type', ...(s.dir.some((k) => topicModes.includes(k)) ? [] : ['topic'])]}
            selected={s.dir}
            set={(dir) => {
              if (dir.length > s.dir.length && dir.at(-1) === 'topic' && dir.includes('chat_title')) {
                dir.pop();
                dir.splice(dir.indexOf('chat_title') + 1, 0, 'topic');
              }
              update({ dir });
            }}
          />
          {s.dir.includes('media_datetime') && (
            <Combo
              label={t('naming.date')}
              options={[
                { value: '%Y_%m', label: t('naming.month'), hint: '2026_12' },
                { value: '%Y-%m', label: t('naming.month'), hint: '2026-12' },
                { value: '%Y-%m-%d', label: t('naming.day'), hint: '2026-12-18' },
                { value: '%Y', label: t('naming.year'), hint: '2026' },
              ]}
              {...ctrl('date')}
            />
          )}
        </Section>
        <Section title={t('naming.name')}>
          <Order
            group="name"
            options={['message_id', 'file_name', 'caption']}
            selected={s.name}
            set={(name) => update({ name })}
          />
          {s.name.length > 1 && <TextField label={t('naming.separator')} maxLength={10} {...bind('sep')} />}
        </Section>
      </>
    );
  if (page === 'bot')
    return (
      <>
        <Section title={t('bot.title')}>
          <Toggle label={t('bot.enable')} description={t('bot.commands')} {...ctrl('bot')} />
          {s.bot && (
            <>
              <Secret
                label="Bot Token"
                {...bind('botToken')}
                stored={s.hasBotToken}
                hint={t('bot.tokenHint')}
              />
              <TextField
                label={t('bot.allow')}
                placeholder={t('bot.sample')}
                hint={t('bot.allowHint')}
                {...bind('allow')}
              />
            </>
          )}
        </Section>
        <Section title={t('bot.forward')} info={t('bot.duplicates')}>
          <Combo
            label={t('bot.default')}
            options={[
              { value: 'copy', label: t('mode.copy'), hint: t('bot.hideSource') },
              { value: 'forward', label: t('mode.forward'), hint: t('bot.showSource') },
            ]}
            {...ctrl('mode')}
          />
          <Toggle
            label={t('bot.keep')}
            description={s.keep ? t('bot.kept') : t('bot.deleted')}
            {...ctrl('keep')}
          />
        </Section>
      </>
    );
  if (page === 'cloud')
    return (
      <>
        <Section title={t('cloud.title')} info={t('cloud.hint')}>
          <Toggle
            label={t('cloud.enable')}
            description={s.aligoAvailable ? t('cloud.support') : t('cloud.missing')}
            {...ctrl('drive')}
          />
          {s.drive && (
            <>
              <Combo
                label={t('cloud.tool')}
                options={[
                  { value: 'rclone', label: 'Rclone' },
                  ...(s.aligoAvailable || s.adapter === 'aligo'
                    ? [{ value: 'aligo', label: s.aligoAvailable ? 'Aligo' : t('cloud.unavailable') }]
                    : []),
                ]}
                {...ctrl('adapter')}
              />
              {s.adapter === 'aligo' && !s.aligoAvailable && (
                <p className="change-notice" role="alert">
                  {t('cloud.warning')}
                </p>
              )}
              <TextField
                label={t('cloud.remote')}
                placeholder={s.adapter === 'rclone' ? 'remote:telegram' : '/telegram'}
                {...bind('remote')}
              />
              <Toggle label={t('cloud.zip')} description={t('cloud.zipHint')} {...ctrl('zip')} />
              <Toggle label={t('cloud.delete')} description={t('cloud.deleteHint')} {...ctrl('clean')} />
            </>
          )}
        </Section>
      </>
    );
  if (page === 'web')
    return (
      <>
        <Section title={t('web.title')}>
          <Toggle label={t('web.enable')} description={t('web.hint')} {...ctrl('web')} />
          {s.web ? (
            <>
              <div className="host-port">
                <TextField label={t('web.listen')} {...bind('host')} />
                <TextField label={t('proxy.port')} inputMode="numeric" {...bind('webPort')} />
              </div>
              {s.host === '0.0.0.0' && <small className="note">{t('web.hostHint')}</small>}
              <Secret
                label={t('unlock.password')}
                {...bind('webSecret')}
                stored={s.hasWebSecret}
                hint={t('web.passwordHint')}
              />
            </>
          ) : (
            <small className="note">{t('web.off')}</small>
          )}
        </Section>
        <Section title={t('web.saving')}>
          <div className="setting-line">
            <span className="row-copy">
              <strong>{t('web.explicit')}</strong>
              <small>{t('web.defaults')}</small>
            </span>
            <CheckCircle2 size={20} className="green" />
          </div>
        </Section>
      </>
    );
}
export function SettingsContent({
  page,
  s,
  update,
  signed,
  login,
  logout,
  save,
  dirty,
  cancel,
  pageChange,
  issue,
  serverYaml,
  restart,
  feedback,
  reload,
  busy,
  identity,
}) {
  const { t } = useI18n();

  const [yaml, showYaml] = useState(false);
  const title = t(pages.find(([key]) => key === page)[1]);
  return (
    <div className="settings-main">
      <div className="settings-title">
        <div className="settings-lead">
          <h1 tabIndex="-1">{title}</h1>
          <Combo
            compact
            label={t('settings.section')}
            value={page}
            options={pages.map(([value, label]) => ({ value, label: t(label) }))}
            onChange={pageChange}
          />
        </div>
        <button
          className="btn secondary small yaml-btn"
          aria-label={t('settings.yaml')}
          title={t('settings.yaml')}
          onClick={() => {
            showYaml(true);
          }}
        >
          <FileCode2 size={17} />
          <span>{t('settings.yaml')}</span>
        </button>
      </div>
      {restart && (
        <p className="change-notice" role="status">
          {t('settings.restart')}
        </p>
      )}
      <div key={page} className="section-stack">
        <SettingsBody {...{ page, s, update, signed, login, logout, identity }} hasError={!!issue} />
      </div>
      <div className={'settings-foot' + (dirty ? ' changed' : '')}>
        {feedback ? (
          <div>
            <ErrorLine>{feedback}</ErrorLine>
            <button type="button" className="btn link small" disabled={busy} onClick={reload}>
              {t('common.reload')}
            </button>
          </div>
        ) : issue ? (
          <ErrorLine>{issue[1]}</ErrorLine>
        ) : (
          <span className="note">{dirty ? t('settings.dirty') : t('settings.synced')}</span>
        )}
        <div className="actions">
          {dirty && (
            <button className="btn plain" onClick={cancel}>
              {t('common.discard')}
            </button>
          )}
          <button className="btn primary" disabled={!dirty || busy} onClick={save}>
            <Check size={17} />
            {t('settings.save')}
          </button>
        </div>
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
    </div>
  );
}
