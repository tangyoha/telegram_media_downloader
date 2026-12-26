import React, { useRef, useState } from 'react';
import {
  SlidersHorizontal,
  Code2,
  Layers,
  Trash2,
  Plus,
  CheckCircle2,
  X,
  ChevronDown,
  ChevronRight,
  Undo2,
  Filter,
  FileText,
  Image,
  Video,
  ListFilter,
  HardDrive,
  Clock3,
  Hash,
  CalendarDays,
  Type,
  File,
  FileCode2,
  RotateCcw,
  Check,
  MinusCircle,
} from 'lucide-react';
import { IconButton, Combo, Modal, Tick, ErrorLine } from './Controls';
import { useI18n } from './I18n';
import {
  serialize,
  parse,
  test,
  error,
  operators,
  presetWithTopics,
  hasTopicRule,
  topicIds,
  isMessageId,
  media,
  mediaLabel,
  filterLength,
  maxFilterLength,
} from './filterRules';
import { TopicField, TopicPicker, topicSummary, useTopics } from './TopicPicker';
import './filter.css';

const fields = {
  media_type: Layers,
  file_size: HardDrive,
  file_extension: FileCode2,
  file_name: File,
  caption: Type,
  message_date: CalendarDays,
  media_duration: Clock3,
  topic_id: Hash,
  id: Hash,
};
const operatorLabels = {
  '==': 'eq',
  '!=': 'ne',
  '<': 'lt',
  '>': 'gt',
  '<=': 'le',
  '>=': 'ge',
  contains: 'contains',
  excludes: 'excludes',
};
const listField = (field) => field === 'media_type' || field === 'file_extension';
function opLabel(field, op, t) {
  const key = listField(field)
    ? op === '=='
      ? 'in'
      : 'notin'
    : field === 'message_date'
      ? op === '>='
        ? 'since'
        : 'before'
      : operatorLabels[op];
  return t('filter.' + key);
}
function row(field, value, op) {
  const compare =
    op ||
    (field === 'message_date' ? '>=' : operators.get(field).includes('<=') ? '<=' : operators.get(field)[0]);
  return {
    field,
    value: value ?? (listField(field) ? [] : ''),
    op: compare,
    unit: field === 'file_size' ? 'MB' : '',
  };
}
function describe(r, t, topics) {
  if (topics?.forum && r.field === 'topic_id' && ['==', '!='].includes(r.op)) {
    return [
      t('picker.topic'),
      t(r.op === '==' ? 'filter.in' : 'filter.notin'),
      topicSummary(topicIds(r.value), topics),
    ].join(' ');
  }
  const value = Array.isArray(r.value)
    ? r.value.map((v) => (r.field === 'media_type' ? mediaLabel(v, t) : v)).join(', ')
    : r.value;
  const unit = r.unit || (r.field === 'media_duration' ? t('filter.seconds') : '');
  const label =
    listField(r.field) && r.op === '==' ? '' : [t('filter.' + r.field), opLabel(r.field, r.op, t)].join(' ');
  return [label, value, unit].filter(Boolean).join(' ');
}
export function summary(expr, t, topics) {
  if (!expr) return t('filter.noRule');
  const model = parse(expr);
  return model
    ? model.rows
        .map((r) => describe(r, t, topics))
        .join(model.join === 'and' ? ' · ' : ' ' + t('filter.orWord') + ' ')
    : expr;
}

function Templates({ pick }) {
  const { t } = useI18n();
  const word = t('filter.adWord');
  const presets = [
    ['photos', Image, [row('media_type', ['photo', 'video']), row('file_size', '100')]],
    ['docs', FileText, [row('media_type', ['document']), row('file_extension', ['txt', 'pdf', 'epub'])]],
    ['long', Video, [row('media_type', ['video']), row('media_duration', '300', '>=')]],
    ['ads', ListFilter, [row('caption', word, 'excludes')]],
    ['limit', HardDrive, [row('file_size', '100')]],
  ];
  return (
    <div className="df-presets">
      <p className="note">{t('filter.presetsHint')}</p>
      {presets.map(([key, Icon, rows]) => (
        <button key={key} onClick={() => pick(rows)}>
          <i>
            <Icon size={18} />
          </i>
          <span>
            <strong>{t('filter.' + key)}</strong>
            <small>{t('filter.' + key + 'Info', { word })}</small>
          </span>
          <ChevronRight size={16} />
        </button>
      ))}
    </div>
  );
}

export function FilterField({
  value = '',
  onChange,
  scope = 'once',
  channelRule = '',
  peer,
  topics,
  ruleSource,
  bindRuleSource,
  children,
}) {
  const { t } = useI18n();
  const [dialog, show] = useState(''),
    [previous, remember] = useState(null);
  if (previous?.ruleSource && bindRuleSource) {
    const bound = bindRuleSource(previous.ruleSource);
    if (bound !== previous.ruleSource) remember({ ...previous, ruleSource: bound });
  }
  function replace(next, source = ruleSource) {
    if (next !== value) remember({ value, ruleSource });
    onChange(next, source);
    show('');
  }
  // Only a picker selection or an explicit editor review can rebind
  // existing topic IDs. Templates and undo carry the entire original source.
  function apply(next, chatId) {
    const bind = topics?.peer && (chatId || topics.stale);
    replace(next, bind ? { peer: topics.peer, chatId } : ruleSource);
  }
  const edit = () => show('editor');
  return (
    <>
      {children?.(edit, apply)}
      <section className="df-field" aria-label={t('filter.title')}>
        <div className="df-title">
          <button type="button" aria-haspopup="dialog" aria-label={t('filter.title')} onClick={edit}>
            <Filter size={16} />
            {t('filter.title')}
            <small>{t('filter.optional')}</small>
          </button>
          {previous !== null ? (
            <button
              type="button"
              onClick={() => {
                onChange(previous.value, previous.ruleSource);
                remember(null);
              }}
            >
              <Undo2 size={14} />
              {t('filter.undo')}
            </button>
          ) : (
            !value &&
            channelRule && (
              <button type="button" onClick={() => replace(channelRule)}>
                {t('filter.reuse')}
              </button>
            )
          )}
        </div>
        <div className="df-panel">
          {value && (
            <div className="df-picked">
              <CheckCircle2 size={16} />
              <span role="status">{summary(value, t, topics)}</span>
              <IconButton icon={X} label={t('filter.remove')} size={16} onClick={() => replace('')} />
            </div>
          )}
          <div className="df-buttons">
            <button type="button" aria-haspopup="dialog" onClick={edit}>
              <SlidersHorizontal size={16} />
              {value ? t('filter.edit') : t('filter.add')}
            </button>
            <button type="button" aria-haspopup="dialog" onClick={() => show('templates')}>
              <Layers size={16} />
              {t('filter.templates')}
              <ChevronDown size={14} />
            </button>
          </div>
          {scope === 'once' && <p className="note">{t('filter.taskHint')}</p>}
          {scope === 'bot' && <p className="note">{t('filter.botHint')}</p>}
        </div>
        {dialog === 'templates' && (
          <Modal title={t('filter.templates')} kind="df-selector" onClose={() => show('')}>
            <Templates
              pick={(rows) => {
                const next = serialize(presetWithTopics(parse(value), rows));
                if (!next || filterLength(next) > maxFilterLength) show('long');
                else replace(next);
              }}
            />
          </Modal>
        )}
        {dialog === 'long' && <ErrorLine>{t('filter.length')}</ErrorLine>}
        {dialog === 'editor' && (
          <FilterDialog
            key={topics?.stale ? topics.chatId : undefined}
            value={value}
            apply={apply}
            close={() => show('')}
            scope={scope}
            peer={peer}
            topics={topics}
          />
        )}
      </section>
    </>
  );
}

function MediaPicker({ value, patch }) {
  const { t } = useI18n();
  const [open, show] = useState(false);
  const trigger = useRef();
  const selected = value.map((v) => mediaLabel(v, t)).join(', ');
  function close() {
    show(false);
    trigger.current?.focus({ preventScroll: true });
  }
  return (
    <div
      className="df-types"
      onKeyDown={(e) => {
        if (open && e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          close();
        }
      }}
      onBlur={(e) => {
        if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) show(false);
      }}
    >
      <button
        ref={trigger}
        className="combo-open"
        aria-expanded={open}
        aria-label={t('filter.mediaLabel', { items: selected })}
        onClick={() => show(!open)}
        title={selected}
      >
        <span>
          {value.length ? value.map((v) => <b key={v}>{mediaLabel(v, t)}</b>) : t('filter.typePick')}
        </span>
        <ChevronDown className="combo-arrow" size={16} />
      </button>
      {open && (
        <div className="df-types-pop">
          {media.map((k) => (
            <Tick
              key={k}
              label={mediaLabel(k, t)}
              value={value.includes(k)}
              onChange={(on) => patch({ value: on ? [...value, k] : value.filter((x) => x !== k) })}
            />
          ))}
          <button onClick={close}>{t('filter.done')}</button>
        </div>
      )}
    </div>
  );
}

function Value({ r, patch, n }) {
  const { t } = useI18n();
  const { field, value, unit } = r;
  const label = t('filter.value', { n });
  if (field === 'media_type') return <MediaPicker value={value} patch={patch} />;
  if (field === 'file_extension')
    return (
      <div className="field-in">
        <input
          aria-label={label}
          placeholder="txt, pdf, epub"
          value={r.raw ?? value.join(', ')}
          onChange={(e) =>
            patch({
              raw: e.target.value,
              value: [
                ...new Set(
                  e.target.value
                    .toLowerCase()
                    .split(/[\s,，、]+/)
                    .map((x) => x.replace(/^\./, ''))
                    .filter(Boolean),
                ),
              ],
            })
          }
          onBlur={() => r.raw !== undefined && patch({ raw: undefined })}
        />
      </div>
    );
  const text = field === 'caption' || field === 'file_name',
    date = field === 'message_date';
  return (
    <div className="field-in">
      <input
        aria-label={label}
        type={date ? 'date' : 'text'}
        placeholder={text ? t('filter.keyword') : t('filter.number')}
        inputMode={text || date ? undefined : 'numeric'}
        value={value}
        onChange={(e) => patch({ value: e.target.value })}
      />
      {field === 'file_size' ? (
        <Combo
          compact
          label={t('filter.unit', { n })}
          value={unit}
          options={['KB', 'MB', 'GB']}
          onChange={(unit) => unit !== r.unit && patch({ unit })}
        />
      ) : (
        field === 'media_duration' && <span>{t('filter.seconds')}</span>
      )}
    </div>
  );
}

function Condition({ n, r, join, patch, remove, topics, choices }) {
  const { t } = useI18n();
  const failure = error(r);
  const multi =
    r.field === 'topic_id' &&
    ['==', '!='].includes(r.op) &&
    (Array.isArray(r.value) || (topics.forum && isMessageId(r.value)));
  return (
    <div className="df-condition">
      {n > 1 && <div className="df-join">{t(join === 'and' ? 'filter.andWord' : 'filter.orWord')}</div>}
      <div className="df-row">
        <Combo
          compact
          label={t('filter.field', { n })}
          value={r.field}
          options={(r.field === 'topic_id' ? Object.entries(fields) : choices).map(([value, icon]) => ({
            value,
            icon,
            label: t(value === 'topic_id' && topics.forum ? 'picker.topic' : 'filter.' + value),
          }))}
          onChange={(field) =>
            field !== r.field &&
            patch({
              ...(field === 'topic_id' && topics.forum ? row(field, [], '==') : row(field)),
              raw: undefined,
            })
          }
        />
        <Combo
          compact
          label={t('filter.operator', { n })}
          value={r.op}
          options={(multi ? ['==', '!='] : operators.get(r.field)).map((value) => ({
            value,
            label: multi ? t(value === '==' ? 'filter.in' : 'filter.notin') : opLabel(r.field, value, t),
          }))}
          onChange={(op) => op !== r.op && patch({ op })}
        />
        <div className={'df-value' + (failure ? ' bad' : '')}>
          {multi ? (
            <TopicField value={r.value} topics={topics} change={(value) => patch({ value })} />
          ) : (
            <Value {...{ r, n, patch }} />
          )}
        </div>
        <IconButton label={t('filter.removeRow', { n })} icon={Trash2} size={17} onClick={remove} />
      </div>
      {failure ? (
        <small className="df-error">{t(failure)}</small>
      ) : r.field === 'file_extension' ? (
        <small>{t('filter.extensionHint')}</small>
      ) : (
        r.field === 'message_date' && <small>{t('filter.dateHint')}</small>
      )}
    </div>
  );
}

// Local examples only. No Telegram data or arbitrary regular expressions are evaluated in the browser.
function Samples({ model }) {
  const { t } = useI18n();
  const [expanded, expand] = useState(-1),
    [selection, select] = useState('all');
  const examples = [
    ['sunrise.mp4', 'video', 86, t('filter.demoTitle'), 123, 42],
    ['summit.jpg', 'photo', 4.2, '', null, 42],
    ['drone.mov', 'video', 236, '4K', 370, 18],
    ['trail.txt', 'document', 0.03125, t('filter.demo2'), null, 18],
    ['lake.mp4', 'video', 100, '', 64, 42],
    ['flyer.jpg', 'photo', 2.6, t('filter.adWord'), null, 7],
  ].map(([file_name, media_type, size, caption, media_duration, topic_id], i) => ({
    file_name,
    media_type,
    size,
    caption,
    media_duration,
    topic_id,
    id: 321 - i,
    file_extension: file_name.split('.').pop(),
    file_size: Math.round(size * 1024 ** 2),
    message_date: '2026-12-' + (22 - i),
  }));
  const files = examples.map((file) => {
    const results = model.rows.map((r) => test(r, file));
    const hit = results[model.join === 'and' ? 'every' : 'some'](Boolean);
    return { file, results, hit };
  });
  const count = files.filter((x) => x.hit).length;
  const shown = files.filter((x) => selection === 'all' || x.hit === (selection === 'hit'));
  return (
    <details className="df-trial">
      <summary>
        <ChevronRight size={16} />
        {t('filter.preview')}
        <span>{t('filter.sampleCount', { n: count, total: files.length })}</span>
      </summary>
      <div className="df-tabs">
        {['all', 'hit', 'skip'].map((key) => (
          <button key={key} aria-pressed={selection === key} onClick={() => select(key)}>
            {t('filter.' + key)} {key === 'all' ? '' : key === 'hit' ? count : files.length - count}
          </button>
        ))}
      </div>
      {shown.map(({ file: f, results, hit }) => {
        const open = expanded === f.id;
        const Icon = { video: Video, photo: Image, document: FileText }[f.media_type];
        return (
          <div key={f.id} className="df-example">
            <button aria-expanded={open} onClick={() => expand(open ? -1 : f.id)}>
              <i>
                <Icon size={18} />
              </i>
              <span>
                {f.file_name}
                <small>
                  {f.size < 1 ? f.size * 1024 + ' KB' : f.size + ' MB'}
                  {f.media_duration ? ' · ' + f.media_duration + ' ' + t('filter.seconds') : ''}
                </small>
              </span>
              <span className={hit ? 'df-match' : ''}>
                {hit ? <CheckCircle2 size={15} /> : <MinusCircle size={15} />}
                {hit ? t('filter.hit') : t('filter.skip')}
              </span>
              <ChevronRight size={14} />
            </button>
            {open && (
              <div className="df-breakdown">
                <p>
                  {f.message_date} · #{f.id} · {t('filter.topic_id')} {f.topic_id}
                </p>
                <p>
                  {t('filter.caption')} · {f.caption || '—'}
                </p>
                {model.rows.map((r, i) => (
                  <p key={i} className={results[i] ? 'df-match' : ''}>
                    {results[i] ? <Check size={14} /> : <X size={14} />} {describe(r, t)}
                  </p>
                ))}
              </div>
            )}
          </div>
        );
      })}
      {!shown.length && <p className="note">{t('filter.empty')}</p>}
      <p className="note">{t('filter.examples')}</p>
    </details>
  );
}

export function FilterDialog({
  value = '',
  apply,
  close,
  applyLabel,
  scope = 'once',
  peer,
  forum,
  topics: shared,
}) {
  const { t } = useI18n();
  const discovered = useTopics(shared ? '' : peer, forum);
  const topics = shared || discovered;
  const choices = Object.entries(fields).filter(([field]) => field !== 'topic_id' || topics.forum !== false);
  const builder = useRef(null);
  const templateButton = useRef(null);
  // Keep the original bytes (including legacy syntax) until a visual edit actually occurs.
  function makeEditor(draft, stale) {
    const model = parse(draft);
    // Topic IDs are local to a forum. Require a fresh choice in every
    // affected row while keeping unrelated filter conditions intact.
    if (stale && model) {
      for (const row of model.rows) {
        if (row.field === 'topic_id') row.value = ['==', '!='].includes(row.op) ? [] : '';
      }
    }
    return { draft, model };
  }
  const [editor, setEditor] = useState(() => makeEditor(value, topics.stale));
  const [source, rememberSource] = useState(topics.chatId);
  const { draft, model } = editor;
  const [visual, setVisual] = useState(!!model);
  const [sourceChanged, markSourceChanged] = useState(!!topics.stale);
  const [reviewed, setReviewed] = useState(null);
  const [menu, show] = useState(''),
    [backup, save] = useState(null);
  // An inner picker can already have handed its selection to this dialog.
  if (topics.chatId && topics.chatId !== source) {
    rememberSource(topics.chatId);
    if (source) {
      setEditor(makeEditor(draft, true));
      markSourceChanged(true);
      setReviewed(null);
      save(null);
      show('');
      setVisual(!!model);
    }
  }
  const invalid = visual && model.rows.some(error);
  const length = filterLength(draft);
  const long = length > maxFilterLength;
  const templates = menu === 'templates';
  // Keep the source change across editor modes and resets. Only the
  // exact draft reviewed for the current forum may reuse topic IDs.
  const review = sourceChanged && !invalid && hasTopicRule(draft, model);
  const canApply = !invalid && !long && (!review || reviewed === editor);
  function change(text) {
    setEditor({ draft: text, model: parse(text) });
  }
  function update(rows, join = model.join, undo = false) {
    save(undo ? editor : null);
    setEditor({ model: { rows, join }, draft: serialize(rows, join) });
    show('');
  }
  function toggle(next) {
    if (next === visual || invalid || !model) return;
    show('');
    save(null);
    setVisual(next);
  }
  function add(field) {
    if (field === 'topic_id' && topics.forum) {
      show('pick');
      return;
    }
    update([...model.rows, row(field, field === 'media_type' ? ['video'] : undefined)], model.join, true);
    requestAnimationFrame(() => {
      const el = builder.current?.querySelector('.df-condition:last-child .df-value :is(input,button)');
      el?.focus({ preventScroll: true });
      el?.scrollIntoView({ block: 'nearest' });
    });
  }
  const undo = backup && (
    <button
      className="df-undo"
      onClick={() => {
        setEditor(backup);
        save(null);
        show('');
      }}
    >
      <Undo2 size={16} />
      {t('filter.undo')}
    </button>
  );
  return (
    <Modal
      title={t('filter.title')}
      kind="df-dialog"
      onClose={close}
      actions={
        <>
          {scope === 'once' && !applyLabel && <small>{t('filter.once')}</small>}
          <button className="btn plain" onClick={close}>
            {t('common.cancel')}
          </button>
          <button
            className="btn primary"
            disabled={!canApply}
            onClick={() => apply(draft.trim() ? draft : '', topics.forum ? topics.chatId : undefined)}
          >
            {applyLabel || t(scope === 'once' ? 'filter.apply' : 'common.apply')}
          </button>
        </>
      }
    >
      <div className="df-top">
        <div className="df-options" role="group" aria-label={t('filter.mode')}>
          <button aria-pressed={visual} disabled={!model} onClick={() => toggle(true)}>
            <SlidersHorizontal size={15} />
            {t('filter.visual')}
          </button>
          <button aria-pressed={!visual} disabled={invalid} onClick={() => toggle(false)}>
            <Code2 size={15} />
            {t('filter.code')}
          </button>
        </div>
        {visual ? (
          <button
            className="df-template"
            ref={templateButton}
            aria-expanded={templates}
            onClick={() => show(templates ? '' : 'templates')}
          >
            <Layers size={16} />
            {t('filter.templates')}
            <ChevronDown size={14} />
          </button>
        ) : (
          <button className="df-undo" onClick={() => change(value)}>
            <RotateCcw size={15} />
            {t('filter.reset')}
          </button>
        )}
      </div>
      {menu === 'pick' && (
        <TopicPicker
          topics={topics}
          close={() => show('')}
          apply={(ids) => update([...model.rows, row('topic_id', ids, '==')], model.join, true)}
        />
      )}
      {templates ? (
        <Templates
          pick={(rows) => {
            update(presetWithTopics(model, rows), 'and', true);
            templateButton.current?.focus();
          }}
        />
      ) : visual ? (
        <div>
          <div className="df-logic">
            <span>{t('filter.logic')}</span>
            <div className="df-options" role="group" aria-label={t('filter.logic')}>
              {['and', 'or'].map((k) => (
                <button
                  key={k}
                  aria-pressed={model.join === k}
                  onClick={() => {
                    if (k !== model.join) update(model.rows, k);
                  }}
                >
                  {t('filter.' + k)}
                </button>
              ))}
            </div>
            {!!model.rows.length && (
              <button onClick={() => update([], model.join, true)}>{t('filter.clear')}</button>
            )}
          </div>
          <div ref={builder}>
            {model.rows.map((r, i) => (
              <Condition
                key={i}
                n={i + 1}
                r={r}
                topics={topics}
                choices={choices}
                join={model.join}
                patch={(part) => update(model.rows.map((x, j) => (j === i ? { ...x, ...part } : x)))}
                remove={() =>
                  update(
                    model.rows.filter((_, j) => j !== i),
                    model.join,
                    true,
                  )
                }
              />
            ))}
          </div>
          {model.rows.length ? (
            <div className="df-add">
              <button aria-expanded={menu === 'add'} onClick={() => show(menu === 'add' ? '' : 'add')}>
                <Plus size={17} />
                {t('filter.addRow')}
              </button>
              {undo}
            </div>
          ) : (
            <p className="note">{t('filter.choose')}</p>
          )}
          {(menu === 'add' || menu === 'pick' || !model.rows.length) && (
            <div className="df-fields">
              {choices.map(([field, Icon]) => (
                <button key={field} onClick={() => add(field)}>
                  <Icon size={17} />
                  {t(field === 'topic_id' && topics.forum ? 'picker.topic' : 'filter.' + field)}
                  <Plus size={15} />
                </button>
              ))}
            </div>
          )}
          {!model.rows.length && undo}
        </div>
      ) : (
        <div className="df-advanced">
          <label>
            <span>
              {scope === 'bot' ? 'bot_download_filter' : 'download_filter'}
              <small>{length} / {maxFilterLength}</small>
            </span>
            <textarea
              autoFocus
              value={draft}
              rows={5}
              spellCheck={false}
              onChange={(e) => change(e.target.value)}
            />
          </label>
          <p className="note">{t(model ? 'filter.codeHint' : 'filter.raw')}</p>
        </div>
      )}
      {review && (
        <Tick
          label={t('picker.confirmSource', { id: topics.chatId })}
          value={reviewed === editor}
          onChange={(checked) => setReviewed(checked ? editor : null)}
        />
      )}
      {long && <ErrorLine>{t('filter.length')}</ErrorLine>}
      {!templates && !!model?.rows.length && canApply && <Samples model={model} />}
    </Modal>
  );
}
