import React, { useRef, useState } from 'react';
import { ArrowDown, ArrowUp, FolderTree, FolderOpen, Plus, Trash2 } from 'lucide-react';
import { Combo, IconButton, Toggle } from './Controls';
import { useI18n } from './I18n';
import { sampleParts } from './settingsModel';
import './topicPicker.css';

export const archiveDefaults = (settings) => ({
  order: settings.dir || ['chat_title', 'media_datetime'],
  mode: settings.topicMode || 'both',
});

export function archiveOverride(archive, defaults) {
  return archive.order.join('|') !== defaults.order.join('|') ||
    (archive.order.includes('topic') && archive.mode !== defaults.mode)
    ? archive
    : undefined;
}

function clean(text) {
  const title = (text || '').normalize('NFC').replace(/[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/g, '').trim();
  const safe = title.replace(/[<>:"/\\|?*]/g, '_');
  const bytes = new TextEncoder().encode(safe).slice(0, 160);
  const base = new TextDecoder().decode(bytes).replace(/�$/, '').replace(/[. ]+$/, '');
  return /^(CON|PRN|AUX|NUL|(?:COM|LPT)[0-9¹²³])$/i.test(base.split('.')[0].trimEnd()) ? '_' + base : base;
}
function topicFolder({ id, name }, mode, topics) {
  const safe = clean(name);
  if (!safe || mode === 'id' || safe === 'Topic_' + id) return 'Topic_' + id;
  if (mode === 'name') {
    const first = topics?.find((item) => clean(item.name).toLowerCase() === safe.toLowerCase());
    if (!first || first.id === id) return safe;
  }
  return safe + ' (' + id + ')';
}

// These are illustrative paths, never a list of downloaded files.
export function archiveExample(value, settings, source, t) {
  const { order, mode } = value;
  const active = order.includes('topic');
  const items = source?.items?.length
    ? source.items
    : [
        { id: 42, name: t('picker.photos') },
        { id: 18, name: t('picker.video') },
        { id: 7, name: t('picker.audio') },
      ];
  const examples = [
    ['sunrise.mp4', 'video'],
    ['summit.jpg', 'photo'],
    ['audio.flac', 'music'],
  ];
  return items.slice(0, active ? 3 : 1).map((item, i) => {
    const topic = topicFolder(item, mode, items);
    const [name, icon] = examples[i];
    const { parts, separator } = sampleParts(
      { ...settings, dir: order },
      { channel: clean(source?.channel) || t('filter.demoTitle'), msg: 321 - i, name, icon },
      topic,
    );
    return { parts, separator, topic, directory: parts.slice(0, -1).join(separator) + separator };
  });
}

function ExampleTree({ paths, order }) {
  const { t } = useI18n();
  const start = paths[0].parts;
  let depth = 1;
  while (
    depth < start.length - 1 &&
    order[depth - 1] !== 'topic' &&
    paths.every(({ parts }) => parts[depth] === start[depth])
  )
    depth++;
  return (
    <section className="arc-example" aria-label={t('naming.example')}>
      <div className="arc-subtitle">
        <FolderTree size={16} />
        {t('naming.example')}
      </div>
      <div className="arc-tree" aria-live="polite" aria-atomic="true">
        <div className="arc-root">
          <FolderOpen size={17} />
          <span>{start.slice(0, depth).join(' / ')}</span>
        </div>
        {paths.map(({ parts, topic }, index) => (
          <div className="arc-branch" key={index}>
            <span>
              {parts.slice(depth).map((part, i, rest) => (
                <React.Fragment key={i}>
                  {i > 0 && <i> / </i>}
                  {part === topic ? <b>{part}</b> : i === rest.length - 1 ? <span>{part}</span> : part}
                </React.Fragment>
              ))}
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}

export function Order({ options, selected, set, group, toggle }) {
  const {
    t,
    settingsText: { prefixNames },
  } = useI18n();
  const anchor = useRef(null);
  const [message, tell] = useState('');
  function move(i, d) {
    const next = selected.slice();
    const key = selected[i];
    next.splice(i + d, 0, next.splice(i, 1)[0]);
    set(next);
    tell(t('picker.moved', { field: prefixNames[key], n: i + d + 1 }));
    if (i + d === 0 || i + d === next.length - 1)
      requestAnimationFrame(() => {
        const item = anchor.current?.querySelectorAll('.order-item')[i + d];
        item?.querySelector('button:not(:disabled)')?.focus({ preventScroll: true });
      });
  }
  const missing = options.filter((k) => !selected.includes(k));
  return (
    <div className="order" ref={anchor}>
      {selected.map((id, i) => (
        <div className="order-item" key={id} data-layer={id}>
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
            onClick={() => (toggle ? toggle(id, false) : set(selected.filter((v) => v !== id)))}
          />
        </div>
      ))}
      {!selected.length && <p className="note">{t('naming.root')}</p>}
      {!!missing.length && (
        <div className={toggle ? 'arc-append' : 'add-options'}>
          {missing.map((o) => (
            <button
              className="link-btn"
              key={o}
              aria-label={t('naming.add', { field: prefixNames[o] })}
              onClick={() => (toggle ? toggle(o, true) : set([...selected, o]))}
            >
              <Plus size={15} />
              {toggle ? prefixNames[o] : t('naming.add', { field: prefixNames[o] })}
            </button>
          ))}
        </div>
      )}
      <span className="arc-sr" role="status">
        {message}
      </span>
    </div>
  );
}

export function ArchiveEditor({ value, onChange, source, settings }) {
  const { t } = useI18n();
  const { order, mode } = value;
  const active = order.includes('topic');
  const previous = useRef(-1);
  function toggle(key, include) {
    const next = order.filter((k) => k !== key);
    if (include) {
      const position =
        key === 'topic'
          ? previous.current >= 0
            ? previous.current
            : next.indexOf('chat_title') + 1
          : key === 'chat_title'
            ? 0
            : next.length;
      next.splice(position, 0, key);
    } else if (key === 'topic') previous.current = order.indexOf('topic');
    onChange({ ...value, order: next });
  }
  return (
    <div className="arc-editor">
      <Toggle
        label={t('picker.archive')}
        value={active}
        onChange={(flag) => toggle('topic', flag)}
        description={t('picker.hint')}
      />
      {active && (
        <Combo
          label={t('picker.mode')}
          value={mode}
          options={['both', 'name', 'id'].map((key) => ({
            value: key,
            label: t('picker.' + key),
            hint: archiveExample({ ...value, mode: key }, settings, source, t)[0].topic,
          }))}
          onChange={(mode) => onChange({ ...value, mode })}
        />
      )}
      <section aria-label={t('picker.order')}>
        <div className="arc-subtitle">{t('picker.order')}</div>
        <Order
          options={['chat_title', 'topic', 'media_datetime', 'media_type']}
          selected={order}
          set={(order) => onChange({ ...value, order })}
          toggle={toggle}
        />
      </section>
      <ExampleTree paths={archiveExample(value, settings, source, t)} order={order} />
    </div>
  );
}
