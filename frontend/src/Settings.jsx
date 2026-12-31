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
  ArrowRight,
  FilePenLine,
  LogOut,
  LockKeyhole,
  RadioTower,
  CheckCircle2,
  FolderTree,
  Settings2,
} from 'lucide-react';
import { TextField, Secret, Combo, Modal, Toggle, Tick, Confirm, IconButton, ErrorLine } from './Controls';
import { ArchiveEditor, Order, archiveDefaults } from './ArchiveEditor';
import { canKeep, newChannel } from './settingsModel';
import { useI18n, languages } from './I18n';
import { ProxyForm } from './Proxy';
import { FilterField } from './DownloadFilter';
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
      const cleaned = { ...row, id: row.id.trim(), dest: row.dest.trim(), keep: row.keep && canKeep(row) };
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
        <TextField label={t('create.peer')} data-initial placeholder={t('channel.sample')} {...bind('id')} />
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
        <FilterField
          scope="channel"
          peer={row.id}
          value={row.filter}
          onChange={(filter) => write({ ...row, filter })}
        />
        <TextField label={t('channel.dest')} placeholder={t('create.peer')} {...bind('dest')} />
        {canKeep(row) && (
          <Toggle
            label={t('create.follow')}
            description={t('create.followHint')}
            value={row.keep}
            onChange={(keep) => write({ ...row, keep })}
          />
        )}
        <small className="note">{t('channel.saveHint')}</small>
        <ErrorLine>{tried && problem}</ErrorLine>
      </div>
    </Modal>
  );
}
function Channels({ list, apply }) {
  const { t } = useI18n();

  // Named by channel: the list can be refreshed while a dialog is open. '' adds one.
  const [editor, edit] = useState(null),
    [removing, remove] = useState(null);
  return (
    <>
      <Section
        title={t('channel.auto')}
        info={t('channel.hint')}
        action={
          <button className="btn secondary small" onClick={() => edit('')}>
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
          {list.map((c) => (
            <div key={c.id} className="channel-item">
              <span className="channel-art">
                <RadioTower size={20} />
              </span>
              <button className="channel-title" onClick={() => edit(c.id)}>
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
                  {c.keep && canKeep(c) ? ' · ' + t('create.follow') : ''}
                </small>
              </button>
              <IconButton
                icon={FilePenLine}
                label={t('channel.editLabel', { channel: c.id })}
                onClick={() => edit(c.id)}
              />
              <IconButton
                icon={Trash2}
                label={t('channel.removeLabel', { channel: c.id })}
                onClick={() => remove(c.id)}
              />
            </div>
          ))}
        </div>
      </Section>
      {editor !== null && (
        <ChannelForm
          list={list}
          index={list.findIndex((c) => c.id === editor)}
          close={() => edit(null)}
          apply={apply}
        />
      )}
      {removing !== null && (
        <Confirm
          title={t('channel.remove')}
          danger
          icon={Trash2}
          label={t('common.remove')}
          close={() => remove(null)}
          confirm={() => {
            apply(list.filter((c) => c.id !== removing));
            remove(null);
          }}
        >
          {t('channel.removeHint', { channel: removing })}
        </Confirm>
      )}
    </>
  );
}
export function SettingsBody({ page, s, update, hasError, signed, login, logout, identity }) {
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
  if (page === 'channels')
    return (
      <>
        <Channels list={s.chats} apply={(chats) => update({ chats })} />
        <Section title={t('create.follow')} info={t('channel.intervalHint')}>
          <TextField label={t('channel.interval')} inputMode="numeric" {...bind('interval')} />
        </Section>
      </>
    );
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
          <Toggle label={t('download.messageTime')} description={t('download.messageTimeHint')} {...ctrl('msgTime')} />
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
        <section className="settings-section" aria-label={t('naming.folders')}>
          <ArchiveEditor
            value={archiveDefaults(s)}
            settings={s}
            onChange={({ order, mode }) =>
              update({ dir: order, ...(mode !== (s.topicMode || 'both') && { topicMode: mode }) })
            }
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
        </section>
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
              <FilterField scope="bot" value={s.botFilter} onChange={(botFilter) => update({ botFilter })} />
              <Toggle label={t('bot.final')} description={t('bot.finalHint')} {...ctrl('botFinal')} />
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
          <p className="section-info">{t('bot.kept')}</p>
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
