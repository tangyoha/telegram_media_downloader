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
import { mediaNames, prefixNames, sampleName, channelError, newChannel } from './settingsModel';
import { ProxyForm } from './Proxy';
export const pages = [
  ['account', '账号与通用', UserRound],
  ['proxy', '网络代理', Globe2],
  ['channels', '频道任务', ListVideo],
  ['download', '下载与筛选', Download],
  ['naming', '目录与命名', FolderTree],
  ['bot', 'Bot 与转发', Bot],
  ['cloud', '网盘上传', CloudUpload],
  ['web', 'Web 管理', PanelTop],
];
const languages = [
  { value: 'ZH', label: '简体中文' },
  { value: 'EN', label: 'English' },
  { value: 'RU', label: 'Русский' },
  { value: 'UA', label: 'Українська' },
];
const dates = [
  { value: '%Y_%m', label: '按月', hint: '2026_12' },
  { value: '%Y-%m', label: '按月', hint: '2026-12' },
  { value: '%Y-%m-%d', label: '按天', hint: '2026-12-18' },
  { value: '%Y', label: '按年', hint: '2026' },
];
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
function Order({ options, selected, set, group }) {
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
            label={'上移' + prefixNames[id]}
            disabled={!i}
            icon={ArrowUp}
            onClick={() => move(i, -1)}
          />
          <IconButton
            label={'下移' + prefixNames[id]}
            disabled={i === selected.length - 1}
            icon={ArrowDown}
            onClick={() => move(i, 1)}
          />
          <IconButton
            label={'移除' + prefixNames[id]}
            disabled={group === 'name' && selected.length === 1}
            icon={Trash2}
            onClick={() => set(selected.filter((v) => v !== id))}
          />
        </div>
      ))}
      {!selected.length && <p className="note">文件直接保存在下载目录中。</p>}
      {options.some((o) => !selected.includes(o)) && (
        <div className="add-options">
          {options
            .filter((o) => !selected.includes(o))
            .map((o) => (
              <button className="link-btn" key={o} onClick={() => set([...selected, o])}>
                <Plus size={15} />
                添加{prefixNames[o]}
              </button>
            ))}
        </div>
      )}
    </div>
  );
}
function ChannelForm({ list, index, close, apply }) {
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
      title={(index < 0 ? '添加' : '编辑') + '频道任务'}
      onClose={close}
      actions={
        <>
          <button className="btn plain" onClick={close}>
            取消
          </button>
          <button className="btn primary" onClick={save}>
            {index < 0 ? '添加' : '应用'}
          </button>
        </>
      }
    >
      <div className="form-stack">
        <TextField label="频道用户名或 ID" data-initial placeholder="例如 minios_news" {...bind('id')} />
        <div className="pair">
          <TextField label="起始消息 ID" inputMode="numeric" placeholder="从头开始" {...bind('from')} />
          <TextField label="结束消息 ID" inputMode="numeric" placeholder="到最新消息" {...bind('to')} />
        </div>
        <small className="note">范围包含首尾消息。只下载某一条时，两个 ID 填相同的值。</small>
        <TextField label="每次读取条数" placeholder="不限" inputMode="numeric" {...bind('limit')} />
        <TextField label="过滤规则（可选）" placeholder="沿用 download_filter 表达式" {...bind('filter')} />
        <TextField label="上传目标（可选）" placeholder="频道用户名或 ID" {...bind('dest')} />
        <small className="note">保存设置后会更新频道规则，下次启动时按规则读取消息。</small>
        <ErrorLine>{tried && problem}</ErrorLine>
      </div>
    </Modal>
  );
}
function Channels({ list, apply }) {
  const [editor, edit] = useState(null),
    [removing, remove] = useState(null);
  return (
    <>
      <Section
        title="自动下载"
        info="服务启动时按列表读取历史消息。列表为空时，仍可从 Web 或 Bot 创建任务。"
        action={
          <button className="btn secondary small" onClick={() => edit(-1)}>
            <Plus size={16} />
            添加频道
          </button>
        }
      >
        <div className="channel-list">
          {!list.length && (
            <div className="empty-small">
              <ListVideo size={28} />
              尚未添加频道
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
                    ? '消息 #' + c.from
                    : (+c.from ? '#' + c.from : '最早') + ' 至 ' + (+c.to ? '#' + c.to : '最新')}
                  {+c.limit ? ' · 每次 ' + c.limit + ' 条' : ''}
                  {c.filter ? ' · 已设过滤规则' : ''}
                  {c.dest ? ' · 上传至 ' + c.dest : ''}
                </small>
              </button>
              <IconButton icon={FilePenLine} label={'编辑 ' + c.id} onClick={() => edit(i)} />
              <IconButton icon={Trash2} label={'移除 ' + c.id} onClick={() => remove(i)} />
            </div>
          ))}
        </div>
      </Section>
      {editor !== null && <ChannelForm list={list} index={editor} close={() => edit(null)} apply={apply} />}
      {removing !== null && (
        <Confirm
          title="移除频道任务"
          danger
          label="移除"
          close={() => remove(null)}
          confirm={() => {
            apply(list.filter((_, i) => i !== removing));
            remove(null);
          }}
        >
          从自动下载列表移除 {list[removing].id}？已下载的文件会保留。
        </Confirm>
      )}
    </>
  );
}
function SettingsBody({ page, s, update, hasError, signed, login, logout, identity }) {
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
            <strong>{signed ? identity?.name : '尚未登录 Telegram'}</strong>
            <small>{signed ? '用户 ID ' + identity?.id : '扫码或使用手机号登录'}</small>
          </div>
          {signed ? (
            <button className="btn plain small" onClick={logout}>
              <LogOut size={16} />
              锁定管理页
            </button>
          ) : (
            <button className="btn secondary small" onClick={login}>
              去登录
              <ArrowRight size={16} />
            </button>
          )}
        </div>
        <Section
          title="Telegram 应用"
          info={
            signed
              ? '账号已连接，应用凭证和用户绑定已锁定。'
              : '填写 my.telegram.org 提供的 API ID 和 API Hash。在本机保存后即可登录。'
          }
        >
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
                  {s.hasApiHash ? '已设置' : '未设置'}
                </dd>
              </div>
              <div>
                <dt>绑定用户 ID</dt>
                <dd>{s.bind || '未限定'}</dd>
              </div>
            </dl>
          ) : (
            <>
              <div className="pair">
                <TextField label="API ID" readOnly={signed} inputMode="numeric" {...bind('appId')} />
                <Secret label="API Hash" readOnly={signed} {...bind('apiHash')} stored={s.hasApiHash} />
              </div>
              <TextField
                label="绑定用户 ID（可选）"
                readOnly={signed}
                placeholder="不限制登录账号"
                inputMode="numeric"
                {...bind('bind')}
                hint="指定后，只接受对应的 Telegram 用户账号。"
              />
            </>
          )}
        </Section>
        <Section title="通用">
          <Combo label="下载器消息语言" options={languages} {...ctrl('lang')} />
          <small className="note">用于下载器与 Bot 的提示消息。管理界面使用简体中文。</small>
        </Section>
      </>
    );
  if (page === 'proxy')
    return (
      <>
        <Section title="Telegram 连接" info="登录、下载和 Bot 共用这组代理设置。选择直接连接可关闭代理。">
          <ProxyForm value={s.proxy} change={(proxy) => update({ proxy })} attempted={hasError} />
        </Section>
        <small className="note">更换代理服务器时需要重新填写认证信息。SOCKS4 仅支持用户名。</small>
      </>
    );
  if (page === 'channels') return <Channels list={s.chats} apply={(chats) => update({ chats })} />;
  if (page === 'download')
    return (
      <>
        <Section title="本地下载">
          <TextField
            label="下载保存目录"
            {...bind('save')}
            after={<FolderOpen size={18} />}
            hint="这里可填写工作目录内的相对路径。已有绝对路径会保留。"
          />
          <div className="setting-line">
            <span className="row-copy">
              <strong>下载调度</strong>
              <small>{s.limits}</small>
            </span>
            <span className="auto-mode">
              <Settings2 size={16} />
              {s.autoSchedule ? '自动调度' : '兼容配置'}
            </span>
          </div>
          <Toggle label="保存消息文本" description="将附带的消息文字另存为 TXT 文件" {...ctrl('txt')} />
        </Section>
        <Section title="媒体类型">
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
          <Section title="文件格式" info="输入 all 允许所有格式，也可以填写扩展名，例如 mp4, mkv。">
            <div className="format-grid">
              {['video', 'audio', 'document']
                .filter((k) => s.types.includes(k))
                .map((k) => (
                  <TextField
                    key={k}
                    label={mediaNames[k] + '格式'}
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
            保存路径示例
          </div>
          <code>{sampleName(s)}</code>
        </div>
        <Section title="目录层级">
          <Order
            group="path"
            options={['chat_title', 'media_datetime', 'media_type']}
            selected={s.dir}
            set={(dir) => update({ dir })}
          />
          {s.dir.includes('media_datetime') && <Combo label="日期格式" options={dates} {...ctrl('date')} />}
        </Section>
        <Section title="文件名">
          <Order
            group="name"
            options={['message_id', 'file_name', 'caption']}
            selected={s.name}
            set={(name) => update({ name })}
          />
          {s.name.length > 1 && <TextField label="字段分隔符" maxLength={10} {...bind('sep')} />}
        </Section>
      </>
    );
  if (page === 'bot')
    return (
      <>
        <Section title="Bot 命令">
          <Toggle label="启用 Bot" description="接收下载和转发指令" {...ctrl('bot')} />
          {s.bot && (
            <>
              <Secret
                label="Bot Token"
                {...bind('botToken')}
                stored={s.hasBotToken}
                hint="由 BotFather 签发。留空保留当前令牌。"
              />
              <TextField
                label="允许操作的用户 ID"
                placeholder="例如 12345678, 87654321"
                hint="使用英文逗号分隔多个用户 ID。"
                {...bind('allow')}
              />
            </>
          )}
        </Section>
        <Section title="消息转发" info="同一条消息发往同一目标时，改用另一种方式可能触发防重复投递保护。请先核对目标中的消息。">
          <Combo
            label="默认转发方式"
            options={[
              { value: 'copy', label: '复制消息', hint: '不显示来源' },
              { value: 'forward', label: '原样转发', hint: '保留来源' },
            ]}
            {...ctrl('mode')}
          />
          <Toggle
            label="上传至 Telegram 后保留本地文件"
            description={s.keep ? '默认保留本地副本，仅适用于重新上传。' : 'Telegram 确认重新上传成功后，将删除本地副本。'}
            {...ctrl('keep')}
          />
        </Section>
      </>
    );
  if (page === 'cloud')
    return (
      <>
        <Section title="上传至网盘" info="下载完成后，可以将本地文件投递到指定的远程目录。">
          <Toggle
            label="启用网盘上传"
            description={s.aligoAvailable ? '支持 Rclone 和 Aligo' : '未安装 Aligo。安装 aligo 后重启，或使用 Rclone。'}
            {...ctrl('drive')}
          />
          {s.drive && (
            <>
              <Combo
                label="上传工具"
                options={[
                  { value: 'rclone', label: 'Rclone' },
                  ...(s.aligoAvailable || s.adapter === 'aligo'
                    ? [{ value: 'aligo', label: s.aligoAvailable ? 'Aligo' : 'Aligo（未安装）' }]
                    : []),
                ]}
                {...ctrl('adapter')}
              />
              {s.adapter === 'aligo' && !s.aligoAvailable && (
                <p className="change-notice" role="alert">
                  当前无法上传到 Aligo。上传会失败，本地文件会保留。请切换工具或关闭网盘上传。
                </p>
              )}
              <TextField
                label="网盘目标目录"
                placeholder={s.adapter === 'rclone' ? 'remote:telegram' : '/telegram'}
                {...bind('remote')}
              />
              <Toggle label="上传前压缩" description="先将文件打包为 ZIP" {...ctrl('zip')} />
              <Toggle
                label="上传成功后删除本地文件"
                description="仅影响上传至网盘的文件"
                {...ctrl('clean')}
              />
            </>
          )}
        </Section>
      </>
    );
  if (page === 'web')
    return (
      <>
        <Section title="管理页面">
          <Toggle label="启用 Web 管理" description="提供浏览器登录、任务进度和设置入口" {...ctrl('web')} />
          {s.web ? (
            <>
              <div className="host-port">
                <TextField label="监听地址" {...bind('host')} />
                <TextField label="端口" inputMode="numeric" {...bind('webPort')} />
              </div>
              {s.host === '0.0.0.0' && (
                <small className="note">
                  使用本机或局域网 IP 访问。HTTP 连接未加密，仅在可信网络使用。仅限本机时填写 127.0.0.1。
                </small>
              )}
              <Secret
                label="Web 管理密码"
                {...bind('webSecret')}
                stored={s.hasWebSecret}
                hint="至少 12 个字符。重启后生效，与 Telegram 两步验证密码相互独立。"
              />
            </>
          ) : (
            <small className="note">下次启动时将关闭网页管理。如需重新启用，请编辑 config.yaml。</small>
          )}
        </Section>
        <Section title="配置保存">
          <div className="setting-line">
            <span className="row-copy">
              <strong>仅保存明确设置的字段</strong>
              <small>保留已有配置，未设置的默认值不会补写到 config.yaml。</small>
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
  const [yaml, showYaml] = useState(false);
  const title = pages.find((t) => t[0] === page)?.[1];
  return (
    <div className="settings-main">
      <div className="settings-title">
        <div className="settings-lead">
          <h1 tabIndex="-1">{title}</h1>
          <Combo
            compact
            label="设置分区"
            value={page}
            options={pages.map(([value, label]) => ({ value, label }))}
            onChange={pageChange}
          />
        </div>
        <button
          className="btn secondary small yaml-btn"
          onClick={() => {
            showYaml(true);
          }}
        >
          <FileCode2 size={17} />
          查看 YAML
        </button>
      </div>
      {restart && (
        <p className="change-notice" role="status">
          部分设置已保存，重启下载器后生效。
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
              放弃编辑并重新载入
            </button>
          </div>
        ) : issue ? (
          <ErrorLine>{issue[1]}</ErrorLine>
        ) : (
          <span className="note">{dirty ? '有未保存的更改' : '已与 config.yaml 同步'}</span>
        )}
        <div className="actions">
          {dirty && (
            <button className="btn plain" onClick={cancel}>
              放弃更改
            </button>
          )}
          <button className="btn primary" disabled={!dirty || busy} onClick={save}>
            <Check size={17} />
            保存更改
          </button>
        </div>
      </div>
      {yaml && (
        <Modal title="config.yaml" kind="yaml-modal" onClose={() => showYaml(false)}>
          <p className="note">
            {dirty ? '当前编辑尚未保存。' : ''}以下为上次载入或保存的配置摘要，已隐藏凭证和未识别的字段。
          </p>
          <pre className="code-block" tabIndex="0">
            {serverYaml}
          </pre>
        </Modal>
      )}
    </div>
  );
}
