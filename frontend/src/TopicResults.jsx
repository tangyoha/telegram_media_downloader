import React, { createContext, useContext, useLayoutEffect, useState } from 'react';
import {
  CheckCircle2,
  ChevronRight,
  CircleAlert,
  Files,
  Filter,
  Folder,
  FolderOpen,
  Hash,
  List,
} from 'lucide-react';
import { Combo } from './Controls';
import { RefreshFailed, Unavailable } from './HistoryControls';
import { useI18n } from './I18n';
import { archived, createTopicColorCache, resultCount, statuses } from './historyData';

export const resultIcons = {
  all: List,
  saved: CheckCircle2,
  filtered: Filter,
  existing: Files,
  failed: CircleAlert,
};

const TopicPalette = createContext(new Map());
const colorsForHistory = createTopicColorCache();

// The summary, result dialogs and archive share one job's color assignments.
export function TopicColors({ history, groups, children }) {
  const [colors, setColors] = useState(() => new Map());
  useLayoutEffect(() => {
    if (history && groups?.length) setColors(colorsForHistory(history, groups));
  }, [history, groups]);
  return <TopicPalette.Provider value={colors}>{children}</TopicPalette.Provider>;
}

const shown = 6;

export function TopicSummary({ job, topics, open, browse, children }) {
  const { t, locale } = useI18n();
  const colors = useContext(TopicPalette);
  const [expanded, expand] = useState(false);
  const groups = topics.data?.topics || [];
  const grouped = job.archive?.order?.includes('topic');
  const label = t(job.range === 'one' ? 'topicDetails.topic' : 'topicDetails.distribution');
  return (
    <section className="tr-summary" aria-label={label}>
      <div className="tr-links">
        {children}
        <button
          className="tr-tree"
          type="button"
          aria-haspopup="dialog"
          disabled={!!job.hideFileName}
          onClick={browse}
        >
          <FolderOpen size={17} />
          <span>{t('topicDetails.directory')}</span>
          <small>
            {t(
              job.hideFileName
                ? 'topicDetails.hidden'
                : grouped
                  ? 'topicDetails.grouped'
                  : 'topicDetails.ungrouped',
            )}
          </small>
          <ChevronRight size={16} />
        </button>
      </div>
      <div className="tr-heading">
        <h3>{label}</h3>
        <button type="button" aria-haspopup="dialog" onClick={() => open('all')}>
          {t('topicDetails.allResults')}
          <ChevronRight size={14} />
        </button>
      </div>
      {groups.length > 1 && (
        <div className="tr-share" aria-hidden="true">
          {groups.map(({ id, total }) => (
            <i key={id} style={{ background: colors.get(id), flexGrow: total }} />
          ))}
        </div>
      )}
      {groups.slice(0, expanded ? groups.length : shown).map(({ id, name, total }) => (
        <button
          type="button"
          key={id}
          className="tr-topic"
          aria-haspopup="dialog"
          data-topic={id}
          onClick={() => open('all', String(id))}
        >
          <i className="tr-dot" style={{ background: colors.get(id) }} />
          <span title={name}>{name}</span>
          <small>#{id}</small>
          <b>{total.toLocaleString(locale)}</b>
          <ChevronRight size={15} />
        </button>
      ))}
      {groups.length > shown && (
        <button className="link-btn tr-more" aria-expanded={expanded} onClick={() => expand(!expanded)}>
          {expanded
            ? t('topicDetails.less')
            : t('topicDetails.more', { n: groups.length.toLocaleString(locale) })}
        </button>
      )}
      {groups.length > 0 && <RefreshFailed error={topics.error} retry={topics.reload} />}
      {!groups.length && (
        <Unavailable
          error={topics.error}
          retry={topics.reload}
          empty={topics.data && t('topicDetails.empty')}
        />
      )}
    </section>
  );
}

export function TopicTabs({ status, results, change }) {
  const { t, locale } = useI18n();
  return (
    <div className="tr-tabs" role="group" aria-label={t('topicDetails.status')}>
      {['all', ...statuses].map((key) => {
        const Icon = resultIcons[key];
        const label = t(key === 'all' ? 'topicDetails.all' : 'records.' + key);
        return (
          <button
            title={label}
            type="button"
            key={key}
            aria-pressed={status === key}
            data-status={key}
            onClick={() => change(key)}
          >
            <Icon size={16} aria-hidden="true" />
            <span>{label}</span>
            <b>{resultCount(results, key).toLocaleString(locale)}</b>
          </button>
        );
      })}
    </div>
  );
}

export function TopicFilter({ topic, groups, change }) {
  const { t } = useI18n();
  const options = [
    { value: 'all', label: t('topicDetails.allTopics') },
    ...groups.map(({ id, name }) => ({
      value: String(id),
      label: name,
      hint: '#' + id,
    })),
  ];
  return (
    <Combo
      icon={Hash}
      label={t('topicDetails.filter')}
      options={options}
      value={topic}
      placeholder={'#' + topic}
      onChange={change}
      compact
    />
  );
}

export function TopicLabel({ row, full = false }) {
  const colors = useContext(TopicPalette);
  if (row.topicId == null) return null;
  return (
    <span className="tr-inline">
      <i className="tr-dot" style={{ background: colors.get(row.topicId) }} />
      {row.topicName}
      {full && ' · #' + row.topicId}
    </span>
  );
}

export function TopicMetadata({ row, hidden }) {
  const { t } = useI18n();
  const path = !hidden && row.path;
  if (row.topicId == null && !path) return null;
  return (
    <dl className="tr-meta">
      {row.topicId != null && (
        <div>
          <dt>
            <Hash size={15} />
            {t('topicDetails.topic')}
          </dt>
          <dd>
            <TopicLabel row={row} full />
          </dd>
        </div>
      )}
      {path && (
        <div>
          <dt>
            <Folder size={15} />
            {t(archived(row) ? 'topicDetails.actual' : 'topicDetails.expected')}
          </dt>
          <dd>{path}</dd>
        </div>
      )}
    </dl>
  );
}
