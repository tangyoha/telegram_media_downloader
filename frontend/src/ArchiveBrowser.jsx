import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowUpLeft, Check, ChevronRight, Copy, Folder, RefreshCw } from 'lucide-react';
import { IconButton, Modal } from './Controls';
import { FileArt, FileName } from './Parts';
import { HistorySearch, Pages, Unavailable } from './HistoryControls';
import { TopicLabel } from './TopicResults';
import { formatSize, useHistory } from './historyData';
import { useI18n } from './I18n';

const limit = 10;

function FileLocation({ file }) {
  const { t, locale } = useI18n();
  return (
    <div className="arc-inspect">
      <div className="arc-selected">
        <FileArt job={{ kind: 'download', name: file.name }} />
        <strong>
          <FileName name={file.name} />
        </strong>
      </div>
      <dl>
        <div>
          <dt>{t('details.message')}</dt>
          <dd>#{file.id}</dd>
        </div>
        {file.topicId != null && (
          <div>
            <dt>{t('topicDetails.topic')}</dt>
            <dd>
              <TopicLabel row={file} full />
            </dd>
          </div>
        )}
        <div>
          <dt>{t('records.size')}</dt>
          <dd>{formatSize(file.bytes, locale)}</dd>
        </div>
        <div>
          <dt>{t('records.results')}</dt>
          <dd>{t('records.' + file.status)}</dd>
        </div>
      </dl>
    </div>
  );
}

// The archive is a view of recorded relative paths. Never browse the server's filesystem.
export function ArchiveBrowser({ job, close }) {
  const { t, locale } = useI18n();
  const [parts, setParts] = useState([]);
  const [selected, show] = useState(null);
  const [query, search] = useState('');
  const [offset, setOffset] = useState(0);
  const [notice, report] = useState('');
  const bar = useRef(null),
    pathNode = useRef(null),
    lastRow = useRef(null);
  const { data, error, loading, reload } = useHistory(
    'archive',
    {
      history: job.history,
      parts,
      query: query.trim(),
      offset,
      limit,
    },
    query ? 240 : 0,
  );
  const total = data?.total || 0;
  const rows = data?.items || [];
  const saved = data?.results?.saved || 0;
  const existing = data?.results?.existing || 0;
  const path = selected?.path || parts.join('/');
  const crumb = selected ? selected.path.split('/').slice(0, -1) : parts;
  const number = (n) => n.toLocaleString(locale);

  useEffect(() => {
    if (data && offset && offset >= total) setOffset(Math.max(0, Math.ceil(total / limit) - 1) * limit);
  }, [data, offset, total]);
  useLayoutEffect(() => {
    const content = bar.current.closest('.modal-content');
    content.scrollTop = 0;
    if (selected) {
      content.closest('dialog')?.querySelector('h2')?.focus({ preventScroll: true });
    } else if (lastRow.current) {
      const target = content.querySelector('[data-archive-file="' + lastRow.current.id + '"]');
      content.scrollTop = lastRow.current.top;
      target?.focus({ preventScroll: true });
      lastRow.current = null;
    }
  }, [parts, query, offset, selected]);

  function jump(next) {
    setOffset(next);
    report('');
  }
  function changeQuery(next) {
    search(next);
    jump(0);
  }
  function go(next) {
    if (next) {
      lastRow.current = null;
      setParts(next);
      changeQuery('');
    }
    show(null);
    report('');
  }
  async function copy() {
    const source = pathNode.current;
    try {
      await navigator.clipboard.writeText(path);
      if (source?.isConnected) report('topicDetails.copied');
    } catch {
      if (!source?.isConnected) return;
      const range = document.createRange();
      range.selectNodeContents(source);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      report('topicDetails.manual');
    }
  }
  const actions = (
    <>
      {selected ? (
        <button className="btn plain" type="button" onClick={() => go()}>
          {t('common.back')}
        </button>
      ) : (
        <Pages offset={offset} limit={limit} total={total} jump={jump} disabled={loading} />
      )}
      <span className="arc-report" role="status">
        {notice && t(notice)}
      </span>
      <button className="btn plain" type="button" onClick={copy} disabled={!path}>
        {notice === 'topicDetails.copied' ? <Check size={16} /> : <Copy size={16} />}
        {t('topicDetails.copy')}
      </button>
    </>
  );

  return (
    <Modal
      title={t(selected ? 'topicDetails.location' : 'topicDetails.directory')}
      kind="arc-browser"
      back={!!selected}
      onClose={selected ? () => go() : close}
      actions={actions}
    >
      <div ref={bar} className="arc-directory">
        <nav className="arc-crumb" aria-label={t('topicDetails.crumb')}>
          <IconButton
            label={t('topicDetails.up')}
            icon={ArrowUpLeft}
            disabled={!selected && !parts.length}
            onClick={() => go(selected ? crumb : parts.slice(0, -1))}
          />
          <span>
            {[t('topicDetails.root'), ...crumb].map((d, i) => (
              <React.Fragment key={i}>
                {i > 0 && <ChevronRight size={13} />}
                {i === crumb.length && !selected ? (
                  <b aria-current="location">{d}</b>
                ) : (
                  <button type="button" onClick={() => go(crumb.slice(0, i))}>
                    {d}
                  </button>
                )}
              </React.Fragment>
            ))}
          </span>
          {!selected && (
            <IconButton label={t('records.refresh')} icon={RefreshCw} onClick={reload} disabled={loading} />
          )}
        </nav>
        {selected ? (
          <FileLocation file={selected} />
        ) : (
          <>
            <div className="arc-summary">
              {data &&
                (query.trim() ? (
                  <>
                    <span>{t('topicDetails.found', { n: number(total) })}</span>
                    <small>{t('topicDetails.recursive')}</small>
                  </>
                ) : (
                  <>
                    <span>{t('topicDetails.files', { n: number(saved + existing) })}</span>
                    <small>
                      {t('records.saved')} {number(saved)} · {t('records.existing')} {number(existing)}
                    </small>
                  </>
                ))}
            </div>
            <HistorySearch label={t('topicDetails.search')} query={query} change={changeQuery} />
            <div className="arc-list">
              {rows.map((item) =>
                item.dir ? (
                  <button
                    className="arc-entry"
                    type="button"
                    key={item.path}
                    onClick={() => go(item.path.split('/'))}
                  >
                    <Folder className="arc-folder" size={27} />
                    <b>{item.name}</b>
                    <small>{t('topicDetails.files', { n: number(item.count) })}</small>
                    <ChevronRight size={15} />
                  </button>
                ) : (
                  <button
                    className="arc-entry"
                    type="button"
                    key={item.id}
                    data-archive-file={item.id}
                    onClick={() => {
                      lastRow.current = { id: item.id, top: bar.current.closest('.modal-content').scrollTop };
                      show(item);
                      report('');
                    }}
                  >
                    <FileArt job={{ name: item.name, kind: 'download' }} />
                    <span>
                      <b>{item.name}</b>
                      <small>
                        #{item.id} · {formatSize(item.bytes, locale)} · {t('records.' + item.status)}
                      </small>
                    </span>
                    <ChevronRight size={15} />
                  </button>
                ),
              )}
              {!rows.length && (
                <Unavailable
                  error={error}
                  retry={reload}
                  empty={data && t(query.trim() ? 'common.noMatches' : 'topicDetails.noFiles')}
                >
                  {query.trim() ? (
                    <button type="button" className="link-btn" onClick={() => changeQuery('')}>
                      {t('tasks.clearSearch')}
                    </button>
                  ) : (
                    <small>{t('topicDetails.onlySaved')}</small>
                  )}
                </Unavailable>
              )}
            </div>
          </>
        )}
        {path && (
          <div className="arc-address" key={path} ref={pathNode}>
            {path}
          </div>
        )}
      </div>
    </Modal>
  );
}
