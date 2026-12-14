import {
  Component, lazy, Suspense, useCallback, useEffect, useRef, useState,
  type CSSProperties, type FormEvent, type ReactNode,
} from 'react';
import { createRoot } from 'react-dom/client';
import type { Attachment, Entry, EntryKind, EntryVersion, Project } from './types';
import './studio.css';

const Editor = lazy(() => import('./editors'));
const AgentPanel = lazy(() => import('./agentPanel'));
const API = '/api/studio';
const ENTRY_API = `${API}/entries`;
const RECENT_KEY = 'daylight-studio-recent';

const icons = {
  home: 'm3 10 9-7 9 7v10h-6v-7H9v7H3z',
  grid: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  tasks: 'm3 6 2 2 4-4m3 3h9M3 15l2 2 4-4m3 3h9',
  calendar: 'M3 5h18v16H3zM7 3v4m10-4v4M3 10h18',
  studio: 'M4 5h7l2 2h7v13H4zM8 13h8m-4-4v8',
  settings: 'M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM12 2v3m0 14v3M2 12h3m14 0h3M5 5l2 2m10 10 2 2M19 5l-2 2M7 17l-2 2',
  folder: 'M3 7V5h7l2 2h9v12H3z',
  folderplus: 'M3 7V5h7l2 2h9v12H3zM12 10v6m-3-3h6',
  file: 'M5 3h9l5 5v13H5zM14 3v6h5M8 13h8m-8 4h6',
  table: 'M3 4h18v16H3zM3 9h18M3 14h18M9 4v16m6-16v16',
  network: 'M2 9h6v6H2z M16 3h6v5h-6z M16 16h6v5h-6z M8 12h4V5.5h4M12 12v6.5h4',
  flow: 'M8 2h8v5H8zM12 7v4m0 0-5 4m5-4 5 4M2 15h9v6H2z M13 15h9v6h-9z',
  gantt: 'M4 3v18h17M7 6h8M10 11h10M7 16h9',
  chart: 'M3 3v18h18M7 16v-5m5 5V6m5 10v-8',
  pen: 'm4 20 4-1 12-12-3-3L5 16zM14 7l3 3',
  idea: 'M9 18h6m-5 3h4M8 15a6 6 0 1 1 8 0l-1 3H9z',
  plus: 'M12 5v14M5 12h14',
  search: 'M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0Zm-1 5 5 5',
  clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v6l4 2',
  star: 'm12 3 3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z',
  trash: 'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
  chevron: 'm9 18 6-6-6-6',
  down: 'm6 9 6 6 6-6',
  more: 'M6 12a1 1 0 1 1-2 0 1 1 0 0 1 2 0Zm7 0a1 1 0 1 1-2 0 1 1 0 0 1 2 0Zm7 0a1 1 0 1 1-2 0 1 1 0 0 1 2 0Z',
  close: 'm6 6 12 12M18 6 6 18',
  split: 'M3 4h18v16H3zM12 4v16',
  download: 'M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4',
  upload: 'M12 16V4m-5 5 5-5 5 5M4 17v4h16v-4',
  edit: 'm4 17 13-13 3 3L7 20H4z',
  copy: 'M8 8h13v13H8zM16 8V3H3v13h5',
  move: 'M12 2v20M2 12h20M9 5l3-3 3 3m-6 14 3 3 3-3M5 9l-3 3 3 3m14-6 3 3-3 3',
  restore: 'M3 11a9 9 0 1 1 3 7M3 4v7h7',
  menu: 'M4 6h16M4 12h16M4 18h16',
  arrow: 'M5 12h14m-5-5 5 5-5 5',
  sparkle: 'M12 2c0 6-4 10-10 10 6 0 10 4 10 10 0-6 4-10 10-10-6 0-10-4-10-10Z',
};

type IconName = keyof typeof icons;

const kinds: Record<EntryKind, { label: string; icon: IconName; color: string; bg: string; hint: string; ext: string }> = {
  note: { label: 'Markdown 笔记', icon: 'file', color: '#789ed1', bg: '#eaf2fe', hint: '写下想法与研究', ext: '.md' },
  sheet: { label: '电子表格', icon: 'table', color: '#60a78e', bg: '#e7f4ee', hint: '整理数据与清单', ext: '.table' },
  mind: { label: '图形画布', icon: 'network', color: '#a18bc9', bg: '#f1ebfa', hint: '自由关系、导图与流程', ext: '.diagram' },
  flow: { label: '图形画布', icon: 'flow', color: '#73a3bc', bg: '#eaf3f9', hint: '连接步骤与模块', ext: '.flow' },
  gantt: { label: '甘特图', icon: 'gantt', color: '#b08a52', bg: '#fbf2e5', hint: '规划阶段与进度', ext: '.gantt' },
  chart: { label: '数据图表', icon: 'chart', color: '#8496cf', bg: '#eef0fc', hint: '让数据更直观', ext: '.chart' },
  board: { label: '自由白板', icon: 'pen', color: '#bd90a9', bg: '#f9edf3', hint: '随心记录与构图', ext: '.board' },
  folder: { label: '文件夹', icon: 'folder', color: '#85acd5', bg: '#eaf3fc', hint: '管理相关资料', ext: '' },
  idea: { label: '灵感', icon: 'idea', color: '#ad9057', bg: '#faf3e4', hint: '快速捕捉灵感', ext: '' },
};
const kindOrder = (Object.keys(kinds) as EntryKind[]).filter(kind => kind !== 'flow');
const listViews = {
  recent: { label: '最近打开', hint: '快速继续上次的工作。', icon: 'clock' },
  favorites: { label: '我的收藏', hint: '随时找到重要的文件。', icon: 'star' },
  inbox: { label: '灵感收集箱', hint: '先记录，不必立即立项或设定截止日期。', icon: 'idea' },
  trash: { label: '回收站', hint: '可以恢复已删除的文件或文件夹。', icon: 'trash' },
} as const;

function Icon({ name }: { name: IconName }) {
  return <svg className="st-icon" viewBox="0 0 24 24" aria-hidden="true"><path d={icons[name]} /></svg>;
}

function FileIcon({ kind, tile = false }: { kind: EntryKind; tile?: boolean }) {
  const { icon, color, bg } = kinds[kind];
  return <span className={tile ? 'st-tile' : 'st-file-icon'} style={{ color, background: tile ? bg : undefined }}><Icon name={icon} /></span>;
}

function IconButton({ icon, label, onClick, pressed, expanded, className = '' }: {
  icon: IconName; label: string; onClick: (event: React.MouseEvent<HTMLButtonElement>) => void;
  pressed?: boolean; expanded?: boolean; className?: string;
}) {
  return <button type="button" className={`st-icon-button ${className}`} aria-label={label} title={label}
    aria-pressed={pressed} aria-expanded={expanded} onClick={onClick}><Icon name={icon} /></button>;
}

class ApiError extends Error {
  constructor(readonly status: number, detail: string) { super(detail); }
}

const message = (error: unknown) => error instanceof Error ? error.message : '操作失败，请重试。';
const statusOf = (error: unknown) => error instanceof ApiError ? error.status : 0;
const entryUrl = (id: string) => `${ENTRY_API}/${encodeURIComponent(id)}`;
const json = (method: string, body: object): RequestInit => ({
  method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
});

async function request(url: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  headers.set('X-Workspace-Request', '1');
  const response = await fetch(url, { credentials: 'same-origin', ...init, headers });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === 'string' ? body.detail : Array.isArray(body?.detail) ?
      body.detail.map((item: { msg?: string }) => item.msg).filter(Boolean).join('；') : '';
    throw new ApiError(response.status, detail || `请求失败（${response.status}）`);
  }
  return response;
}

type Draft = { content: Entry['content']; base: number; state: 'queued' | 'saving' | 'error' | 'conflict'; error?: string };

// Keep the draft and its base revision together, even after its tab closes.
function useStudioData() {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [trash, setTrash] = useState<Entry[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectsError, setProjectsError] = useState('');
  const [session, setSession] = useState<'loading' | 'login' | 'ready' | 'error'>('loading');
  const [loadError, setLoadError] = useState('');
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [epochs, setEpochs] = useState<Record<string, number>>({});
  const live = useRef(new Map<string, Entry>());
  const full = useRef(new Set<string>());
  const pending = useRef(new Map<string, Draft>());
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const writes = useRef(new Map<string, Promise<boolean>>());
  const locks = useRef(new Set<string>());

  const send = useCallback(async (url: string, init?: RequestInit) => {
    try { return await request(url, init); }
    catch (error) {
      if (statusOf(error) === 401) setSession('login');
      throw error;
    }
  }, []);

  const api = useCallback(async <T,>(url: string, init?: RequestInit): Promise<T> =>
    (await send(url, init)).json() as Promise<T>, [send]);

  function record(entry: Entry, hasContent = Object.hasOwn(entry, 'content')) {
    const old = live.current.get(entry.id);
    if (old && old.revision > entry.revision) return old;
    if (hasContent) full.current.add(entry.id);
    else if (old?.revision !== entry.revision) full.current.delete(entry.id);
    const merged = old ? { ...old, ...entry } : entry;
    if (entry.deleted_at) live.current.delete(entry.id);
    else live.current.set(entry.id, merged);
    setEntries([...live.current.values()]);
    return merged;
  }

  async function refreshEntries() {
    const start = new Map(live.current);
    const rows = await api<Entry[]>(ENTRY_API);
    const current = live.current;
    const next = new Map(rows.map(entry => {
      const old = current.get(entry.id);
      if (old && old.revision > entry.revision) return [old.id, old];
      if (!old && start.has(entry.id)) return [entry.id, null];
      if (Object.hasOwn(entry, 'content')) full.current.add(entry.id);
      else if (old?.revision !== entry.revision) full.current.delete(entry.id);
      return [entry.id, old ? { ...old, ...entry } : entry];
    }));
    for (const [id, entry] of current) {
      if (!next.has(id) && start.get(id) !== entry) next.set(id, entry);
    }
    live.current = new Map([...next].filter((row): row is [string, Entry] => row[1] !== null));
    setEntries([...live.current.values()]);
  }

  const refreshTrash = async () => setTrash(await api<Entry[]>(`${ENTRY_API}?trash=true`));

  async function load() {
    setSession('loading');
    setLoadError('');
    try {
      await refreshEntries();
      setSession('ready');
    } catch (error) {
      if (statusOf(error) !== 401) { setLoadError(message(error)); setSession('error'); }
      return;
    }
    void refreshTrash().catch(() => undefined);
    setProjectsError('');
    void api<Project[]>('/api/projects').then(setProjects, error => setProjectsError(message(error)));
  }

  useEffect(() => { void load(); }, []);
  useEffect(() => {
    const protect = (event: BeforeUnloadEvent) => {
      if (!pending.current.size) return;
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', protect);
    return () => {
      window.removeEventListener('beforeunload', protect);
      for (const timer of timers.current.values()) clearTimeout(timer);
    };
  }, []);

  function setDraft(id: string, draft?: Draft) {
    if (draft) pending.current.set(id, draft);
    else pending.current.delete(id);
    setDrafts(Object.fromEntries(pending.current));
  }

  function clearTimer(id: string) {
    clearTimeout(timers.current.get(id));
    timers.current.delete(id);
  }

  function flush(id: string, withinMutation = false): Promise<boolean> {
    const running = writes.current.get(id);
    if (running) return running;
    if (locks.current.has(id) && !withinMutation) return Promise.resolve(false);
    clearTimer(id);
    const task = (async () => {
      let draft = pending.current.get(id);
      while (draft) {
        if (draft.state === 'conflict') return false;
        const saving: Draft = { ...draft, state: 'saving', error: undefined };
        setDraft(id, saving);
        try {
          const updated = await api<Entry>(entryUrl(id), json('PUT', { expected_revision: saving.base, content: saving.content }));
          record(updated);
          const latest = pending.current.get(id);
          setDraft(id, latest && latest !== saving ? { ...latest, base: updated.revision, state: 'queued' } : undefined);
        } catch (error) {
          const latest = pending.current.get(id) ?? saving;
          setDraft(id, { ...latest, state: statusOf(error) === 409 ? 'conflict' : 'error', error: message(error) });
          return false;
        }
        draft = pending.current.get(id);
      }
      return true;
    })().finally(() => {
      writes.current.delete(id);
      if (pending.current.get(id)?.state !== 'queued') clearTimer(id);
    });
    writes.current.set(id, task);
    return task;
  }

  function schedule(id: string) {
    clearTimer(id);
    timers.current.set(id, setTimeout(() => { void flush(id); }, 650));
  }

  function change(id: string, editedRevision: number, content: Entry['content']) {
    const draft = pending.current.get(id);
    setDraft(id, draft ? { ...draft, content } : { content, base: editedRevision, state: 'queued' });
    if (draft?.state !== 'conflict') schedule(id);
  }

  async function read(id: string) {
    const current = live.current.get(id);
    if (current && full.current.has(id)) return current;
    return record(await api<Entry>(entryUrl(id)), true);
  }

  async function resolve(id: string, keep: boolean) {
    const latest = await api<Entry>(entryUrl(id));
    record(latest, true);
    const draft = pending.current.get(id);
    if (keep && draft) {
      setDraft(id, { ...draft, base: latest.revision, state: 'queued', error: undefined });
      if (!await flush(id)) throw new Error('保存未完成，请重新核对版本后再试。');
    } else {
      setDraft(id);
      setEpochs(old => ({ ...old, [id]: (old[id] ?? 0) + 1 }));
    }
  }

  function assertSaved(id: string) {
    const draft = pending.current.get(id);
    if (draft) throw new Error(draft.state === 'conflict' ? '请先解决此文件的版本冲突。' : draft.error || '文件还有未保存的更改。');
  }

  async function mutate(
    entry: Entry, perform: (revision: number) => Promise<Entry>,
    { replaceContent = false, deleted = false, related = [] }: { replaceContent?: boolean; deleted?: boolean; related?: string[] } = {},
  ) {
    const id = entry.id;
    const affected = [id, ...related];
    if (affected.some(key => locks.current.has(key))) throw new Error('文件正在更新，请稍后重试。');
    for (const key of affected) locks.current.add(key);
    let current: Entry | undefined;
    try {
      for (const key of affected) if (!await flush(key, true)) assertSaved(key);
      current = live.current.get(id) ?? entry;
      const updated = await perform(current.revision);
      record(updated);
      const draft = pending.current.get(id);
      if (draft?.base === current.revision && !replaceContent && !deleted) setDraft(id, { ...draft, base: updated.revision });
      if (replaceContent) setEpochs(old => ({ ...old, [id]: (old[id] ?? 0) + 1 }));
      if (deleted) {
        for (const key of affected) { live.current.delete(key); full.current.delete(key); }
        setEntries([...live.current.values()]);
      }
      return updated;
    } catch (error) {
      if (current && statusOf(error) === 409) throw new Error('服务器数据已更新。请关闭操作窗口，刷新文件后再试。');
      throw error;
    } finally {
      for (const key of affected) {
        locks.current.delete(key);
        if (pending.current.get(key)?.state === 'queued') schedule(key);
      }
    }
  }

  const patch = (entry: Entry, data: Partial<Pick<Entry, 'name' | 'parent_id' | 'favorite' | 'references' | 'project_id'>>) =>
    mutate(entry, revision => api<Entry>(entryUrl(entry.id), json('PUT', { expected_revision: revision, ...data })));

  return { entries, trash, projects, projectsError, session, loadError, drafts, epochs, load, send, api, record,
    refreshEntries, refreshTrash, change, flush, resolve, read, mutate, patch, assertSaved, full: full.current };
}

function ancestry(entry: Entry, map: Map<string, Entry>) {
  const parents: Entry[] = [];
  const seen = new Set([entry.id]);
  let parent = entry.parent_id;
  while (parent && !seen.has(parent)) {
    const folder = map.get(parent);
    if (!folder) break;
    parents.unshift(folder);
    seen.add(parent);
    parent = folder.parent_id;
  }
  return parents;
}

const locationOf = (entry: Entry, map: Map<string, Entry>) => ancestry(entry, map).map(folder => folder.name).join(' / ') || '我的文件';
const stem = (name: string) => name.replace(/\.[^.]+$/, '') || name;
const nameFor = (kind: EntryKind) => kind === 'folder' ? '新建文件夹' : `未命名${kinds[kind].ext}`;
const dateLabel = (date: string) => Number.isNaN(Date.parse(date)) ? date : new Date(date).toLocaleString('zh-CN');
const formText = (data: FormData, name: string) => String(data.get(name) ?? '');
const byName = (a: Entry, b: Entry) => Number(b.kind === 'folder') - Number(a.kind === 'folder') || a.name.localeCompare(b.name, 'zh-CN');

function readRecent(): string[] {
  try {
    const ids: unknown = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]');
    return Array.isArray(ids) ? ids.filter((id): id is string => typeof id === 'string').slice(0, 30) : [];
  } catch { return []; }
}

function saveDownload(response: Response, fallback: string) {
  return response.blob().then(blob => {
    const disposition = response.headers.get('Content-Disposition') ?? '';
    const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)?.[1];
    let name = /filename="?([^";]+)"?/i.exec(disposition)?.[1] || fallback;
    if (encoded) {
      try { name = decodeURIComponent(encoded); } catch { /* use the plain filename */ }
    }
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = name;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
}

type View = 'home' | 'editor' | 'folder' | keyof typeof listViews;
type EntryAction = 'rename' | 'move' | 'delete' | 'restore' | 'links' | 'history' | 'export' | 'convert' | 'copy' | 'conflict' | 'attachments';
type ModalSpec = { action: EntryAction; entry: Entry } | { action: 'create'; kind: EntryKind; parent: string | null } |
  { action: 'idea' | 'import' | 'split' | 'ai' | 'backup' };

function Modal({ title, submit, onSubmit, onDismiss, children, wide = false }: {
  title: string; submit?: string; onSubmit?: (data: FormData, intent: string) => Promise<void>;
  onDismiss: () => void; children: ReactNode; wide?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const working = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const node = dialog.current!;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    node.showModal();
    const focus = node.querySelector<HTMLElement>('input:not([disabled]), textarea:not([disabled]), select:not([disabled])') ?? node.querySelector('button');
    focus?.focus();
    return () => {
      node.close();
      if (previous?.isConnected) previous.focus();
    };
  }, []);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (working.current || !onSubmit) return;
    const button = (event.nativeEvent as SubmitEvent).submitter;
    const data = new FormData(event.currentTarget);
    working.current = true;
    setBusy(true);
    setError('');
    try {
      await onSubmit(data, button instanceof HTMLButtonElement ? button.value : '');
      onDismiss();
    } catch (failure) { setError(message(failure)); }
    finally { working.current = false; setBusy(false); }
  }

  return <dialog ref={dialog} className={`st-dialog ${wide ? 'st-dialog-wide' : ''}`} aria-labelledby="st-dialog-title"
    onCancel={event => { event.preventDefault(); if (!working.current) onDismiss(); }}>
    <h2 id="st-dialog-title">{title}</h2>
    {onSubmit ? <form onSubmit={handleSubmit} aria-busy={busy}>
      <fieldset disabled={busy}>{children}</fieldset>
      {error && <p className="st-error" role="alert">{error}</p>}
      <div className="st-dialog-actions">
        <button type="button" className="st-button" disabled={busy} onClick={onDismiss}>取消</button>
        {submit && <button type="submit" className="st-button st-primary" disabled={busy}>{busy ? '处理中…' : submit}</button>}
      </div>
    </form> : <>{children}<div className="st-dialog-actions"><button type="button" className="st-button" onClick={onDismiss}>关闭</button></div></>}
  </dialog>;
}

class EditorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (!this.state.failed) return this.props.children;
    return <div className="st-empty" role="alert">编辑器加载失败。<button type="button" className="st-button"
      onClick={() => this.setState({ failed: false })}>重试编辑器</button></div>;
  }
}

function Login({ onLogin, hasDrafts }: { onLogin: () => Promise<void>; hasDrafts: boolean }) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const password = formText(new FormData(event.currentTarget), 'password');
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await request('/api/login', json('POST', { password }));
      await onLogin();
    } catch (failure) {
      setError(statusOf(failure) === 401 ? '工作台密码不正确。' : statusOf(failure) === 429 ? '尝试次数过多，请稍后再试。' : message(failure));
    } finally { setBusy(false); }
  }

  return <main className="st-session"><div className="st-session-card">
    <div className="st-logo"><Icon name="sparkle" /></div>
    <h1>登录 Daylight Studio</h1>
    <p className="st-sub">使用 Daylight 工作台密码继续。{hasDrafts && '此页面仍保留未保存的更改。'}</p>
    <form className="st-login-form" onSubmit={signIn}>
      <label>工作台密码<input type="password" name="password" autoComplete="current-password" required maxLength={512} autoFocus /></label>
      {error && <p className="st-error" role="alert">{error}</p>}
      <button className="st-button st-primary" disabled={busy}>{busy ? '登录中…' : '登录'}</button>
    </form>
    <a className="st-text-button" href="/">返回 Daylight</a>
  </div></main>;
}

function HistoryOptions({ entry, load }: { entry: Entry; load: () => Promise<EntryVersion[]> }) {
  const [rows, setRows] = useState<EntryVersion[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    void load().then(versions => { if (active) setRows(versions); }, failure => { if (active) setError(message(failure)); });
    return () => { active = false; };
  }, [entry.id]);
  const versions = rows?.filter(item => item.revision !== entry.revision).sort((a, b) => b.revision - a.revision);
  return <>
    <p className="st-sub">当前版本 r{entry.revision}。恢复会创建一个新版本。</p>
    {error ? <p className="st-error" role="alert">{error}</p> : rows === null ? <p role="status">正在读取版本…</p> :
      versions?.length ? <label>选择历史版本<select name="revision" required defaultValue="">
        <option value="" disabled>选择要恢复的版本</option>{versions.map(item => <option key={item.revision} value={item.revision}>
          r{item.revision} · {dateLabel(item.created_at)}
        </option>)}
      </select></label> : <p className="st-sub">这个文件还没有可恢复的历史版本。</p>}
  </>;
}

function AttachmentOptions({ entry, load, download }: {
  entry: Entry; load: () => Promise<Attachment[]>; download: (attachment: Attachment) => Promise<void>;
}) {
  const [rows, setRows] = useState<Attachment[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    void load().then(items => { if (active) setRows(items); }, failure => { if (active) setError(message(failure)); });
    return () => { active = false; };
  }, [entry.id]);
  return <>
    {error && <p className="st-error" role="alert">{error}</p>}
    {!rows && !error && <p role="status">正在读取附件…</p>}
    {rows?.length ? <ul className="st-attachments">{rows.map(attachment => <li key={attachment.id}>
      <div><span>{attachment.name}</span><small>{new Intl.NumberFormat('zh-CN').format(attachment.size)} 字节</small></div>
      <IconButton icon="download" label={`下载 ${attachment.name}`} onClick={() => {
        setError('');
        void download(attachment).catch(failure => setError(message(failure)));
      }} />
    </li>)}</ul> : rows && <p className="st-sub">暂无附件。</p>}
    <label>上传图片<input type="file" name="attachment" accept="image/png,image/jpeg,image/gif" required /></label>
    <p className="st-sub">支持 PNG、JPEG 和 GIF，单张图片最多 2 MB。</p>
  </>;
}

const exportFormats: Record<EntryKind, string[]> = {
  folder: ['zip'], note: ['md', 'html', 'json'], idea: ['md', 'html', 'json'], sheet: ['xlsx', 'csv', 'json'],
  mind: ['md', 'json'], flow: ['md', 'json'], board: ['source'], gantt: ['json'], chart: ['json'],
};
const importFormats = ['md', 'xlsx', 'csv', 'json', 'zip'] as const;
type ImportFormat = typeof importFormats[number];

function ImportFileFields() {
  const [format, setFormat] = useState<ImportFormat>('md');
  const [acknowledged, setAcknowledged] = useState(false);
  return <>
    <label>文件<input type="file" name="file" accept=".md,.markdown,.xlsx,.csv,.json,.zip" required onChange={event => {
      setAcknowledged(false);
      const file = event.currentTarget.files?.[0];
      if (!file) return;
      const extension = file.name.split('.').at(-1)?.toLowerCase();
      const kind = importFormats.find(value => value === (extension === 'markdown' ? 'md' : extension));
      if (kind) setFormat(kind);
      const name = event.currentTarget.form?.elements.namedItem('name');
      if (name instanceof HTMLInputElement) name.value = Array.from(kind === 'zip' ? stem(file.name) : file.name).slice(0, 140).join('');
    }} /></label>
    <label>格式<select name="format" value={format} onChange={event => {
      setFormat(event.currentTarget.value as ImportFormat);
      setAcknowledged(false);
    }}>{importFormats.map(kind => <option key={kind} value={kind}>{formatLabel(kind)}</option>)}</select></label>
    {format === 'xlsx' && <div className="st-import-notice">
      <p>导入为新的 Studio 工作簿。保留普通单元格公式、数据、粗体和直接 RGB 文字/填充色；不保留其他 XLSX 样式、合并单元格、原有图表、图片或条件格式。宏、外部链接及数组公式无法导入。请保留原始文件。</p>
      <label className="st-check"><input type="checkbox" name="acknowledge_xlsx" required checked={acknowledged}
        onChange={event => setAcknowledged(event.currentTarget.checked)} /> 我已了解 XLSX 格式限制</label>
    </div>}
    <label>名称<input name="name" required maxLength={140} /></label>
  </>;
}
const formatLabel = (format: string) => format === 'source' ? '可编辑源文件（JSON）' : format.toUpperCase();
const conversion: Partial<Record<EntryKind, EntryKind>> = { note: 'mind', idea: 'mind', mind: 'note', flow: 'note', sheet: 'chart' };
const conversionTitle: Partial<Record<EntryKind, string>> = { mind: '转为图形画布', note: '转为 Markdown 笔记', chart: '生成关联图表' };

type MenuItem = { label: string; icon: IconName; act: () => void; danger?: boolean };
type MenuTarget = { entry: Entry; anchor: HTMLButtonElement };

function EntryMenu({ target, items, onClose }: { target: MenuTarget; items: MenuItem[]; onClose: (restoreFocus: boolean) => void }) {
  const menu = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState({ left: 0, top: 0, visibility: 'hidden' } as CSSProperties);
  useEffect(() => {
    const node = menu.current!;
    const place = () => {
      const rect = target.anchor.getBoundingClientRect();
      setPosition({ left: Math.max(8, Math.min(rect.left, window.innerWidth - node.offsetWidth - 8)),
        top: Math.max(8, Math.min(rect.bottom + 5, window.innerHeight - node.offsetHeight - 8)) });
    };
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !node.contains(event.target) && !target.anchor.contains(event.target)) onClose(false);
    };
    place();
    document.addEventListener('pointerdown', outside);
    window.addEventListener('resize', place);
    return () => {
      document.removeEventListener('pointerdown', outside);
      window.removeEventListener('resize', place);
    };
  }, [target]);
  useEffect(() => { if (!position.visibility) menu.current?.querySelector('button')?.focus(); }, [position.visibility]);

  return <div ref={menu} className="st-menu" style={position} role="group" aria-label={`${target.entry.name}的操作`}
    onKeyDown={event => {
      if (event.key === 'Escape') { event.stopPropagation(); onClose(true); }
      if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
        event.preventDefault();
        const buttons = Array.from(menu.current?.querySelectorAll('button') ?? []);
        const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1 :
          (index + (event.key === 'ArrowDown' ? 1 : buttons.length - 1)) % buttons.length;
        buttons[next]?.focus();
      }
    }} onBlur={event => {
      if (event.relatedTarget instanceof Node && !event.currentTarget.contains(event.relatedTarget) && event.relatedTarget !== target.anchor) onClose(false);
    }}>
    {items.map(item => <button type="button" key={item.label} className={item.danger ? 'st-danger-text' : ''}
      onClick={() => { onClose(true); item.act(); }}><Icon name={item.icon} />{item.label}</button>)}
  </div>;
}

function Studio() {
  const data = useStudioData();
  const { entries, trash, projects, drafts, session } = data;
  const [view, setView] = useState<View>('home');
  const [folder, setFolder] = useState<string | null>(null);
  const [tabs, setTabs] = useState<string[]>([]);
  const [left, setLeft] = useState<string | null>(null);
  const [right, setRight] = useState<string | null>(null);
  const [focus, setFocus] = useState<'left' | 'right'>('left');
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [recent, setRecent] = useState(readRecent);
  const [query, setQuery] = useState('');
  const [sidebar, setSidebar] = useState({ desktop: true, mobile: false });
  const [modal, setModal] = useState<ModalSpec | null>(null);
  const [menu, setMenu] = useState<MenuTarget | null>(null);
  const [dragOver, setDragOver] = useState<string | null>(null);
  const [treeError, setTreeError] = useState('');
  const [fileErrors, setFileErrors] = useState<Record<string, string>>({});
  const [toast, setToast] = useState<{ text: string; error?: boolean } | null>(null);
  const dragId = useRef<string | null>(null);
  const sidebarToggle = useRef<HTMLDivElement>(null);
  const mainBody = useRef<HTMLElement>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const map = new Map(entries.map(entry => [entry.id, entry]));
  const locations = new Map([...trash, ...entries].map(entry => [entry.id, entry]));
  const sorted = [...entries].sort(byName);
  const children = new Map<string | null, Entry[]>();
  for (const entry of sorted) {
    const childrenOf = children.get(entry.parent_id) ?? [];
    childrenOf.push(entry);
    children.set(entry.parent_id, childrenOf);
  }
  const folders = sorted.filter(entry => entry.kind === 'folder');
  const files = sorted.filter(entry => entry.kind !== 'folder');
  const lists = {
    recent: recent.map(id => map.get(id)).filter((entry): entry is Entry => !!entry),
    favorites: sorted.filter(entry => entry.favorite),
    inbox: entries.filter(entry => entry.kind === 'idea' && entry.parent_id === null).sort((a, b) => b.created_at.localeCompare(a.created_at)),
    trash,
  };
  const primary = left ? map.get(left) : undefined;
  const secondary = right ? map.get(right) : undefined;
  const focused = view === 'editor' ? (focus === 'right' ? secondary ?? primary : primary) : undefined;
  const currentFolder = folder && map.get(folder)?.kind === 'folder' ? folder : null;
  const folderEntry = currentFolder ? map.get(currentFolder) : undefined;
  const liveTabs = tabs.filter(id => map.has(id));
  const editorEntries = entries.map(entry => drafts[entry.id] ? { ...entry, content: drafts[entry.id].content } : entry);

  function notify(text: string, error = false) {
    clearTimeout(toastTimer.current);
    setToast({ text, error });
    toastTimer.current = setTimeout(() => setToast(null), error ? 6000 : 3000);
  }

  function report(error: unknown) {
    if (statusOf(error) !== 401) notify(message(error), true);
  }

  function closeSidebar(restoreFocus = false) {
    setSidebar(old => ({ ...old, mobile: false }));
    if (restoreFocus) requestAnimationFrame(() => sidebarToggle.current?.querySelector<HTMLButtonElement>('.st-mobile-toggle')?.focus());
  }

  function navigate(next: Exclude<View, 'editor' | 'folder'>) {
    setView(next);
    setLeft(null);
    setRight(null);
    setFocus('left');
    closeSidebar();
    if (next === 'trash') {
      setTreeError('');
      void data.refreshTrash().catch(error => { if (statusOf(error) !== 401) setTreeError(message(error)); });
    }
  }

  function reveal(entry: Entry) {
    const ids = ancestry(entry, map).map(parent => parent.id);
    if (entry.kind === 'folder') ids.push(entry.id);
    setExpanded(old => new Set([...old, ...ids]));
  }

  function readFile(id: string) {
    setFileErrors(old => ({ ...old, [id]: '' }));
    void data.read(id).catch(error => setFileErrors(old => ({ ...old, [id]: message(error) })));
  }

  function open(entry: Entry, pane: 'left' | 'right' = 'left') {
    reveal(entry);
    closeSidebar();
    if (entry.kind === 'folder') {
      setFolder(entry.id);
      setView('folder');
      setLeft(null);
      setRight(null);
      setFocus('left');
      return;
    }
    const id = entry.id;
    if (pane === 'right' && view === 'editor' && primary && primary.id !== id) {
      setRight(id);
      setFocus('right');
    } else if (id === right && primary) {
      setFocus('right');
    } else {
      setLeft(id);
      setFocus('left');
    }
    setView('editor');
    setFolder(entry.parent_id);
    setTabs(old => old.includes(id) ? old : [...old, id]);
    setRecent(old => [id, ...old.filter(value => value !== id)].slice(0, 30));
    readFile(id);
  }

  useEffect(() => {
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(recent)); } catch { /* recent files still work for this session */ }
  }, [recent]);
  useEffect(() => { mainBody.current?.scrollTo(0, 0); }, [view, folder]);
  useEffect(() => () => clearTimeout(toastTimer.current), []);

  function create(kind: EntryKind = 'note') {
    setModal(kind === 'idea' ? { action: 'idea' } : { action: 'create', kind, parent: currentFolder });
  }

  function chooseEntry(action: EntryAction, entry: Entry) {
    setModal({ action, entry });
  }

  function selectTab(id: string) {
    const entry = map.get(id);
    if (entry) open(entry);
  }

  function closeTab(id: string) {
    setTabs(old => old.filter(tab => tab !== id));
    void data.flush(id);
    if (id === right) { setRight(null); setFocus('left'); }
    if (id === left) {
      const next = secondary?.id ?? liveTabs.filter(tab => tab !== id).at(-1);
      setRight(null);
      setFocus('left');
      if (next) selectTab(next);
      else navigate('home');
    }
  }

  function split(entry: Entry, force = false) {
    if (right && !force) { setRight(null); setFocus('left'); return; }
    if (view !== 'editor' || !primary) { open(entry); return; }
    if (force && primary.id !== entry.id) { open(entry, 'right'); return; }
    setModal({ action: 'split' });
  }

  useEffect(() => {
    const handle = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's' && session === 'ready') {
        event.preventDefault();
        if (focused && !modal) void data.flush(focused.id);
      }
      if (event.key === 'Escape' && sidebar.mobile && !modal && !menu) closeSidebar(true);
    };
    window.addEventListener('keydown', handle);
    return () => window.removeEventListener('keydown', handle);
  });

  function toggleFolder(id: string) {
    setExpanded(old => {
      const next = new Set(old);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function showMenu(event: React.MouseEvent<HTMLButtonElement>, entry: Entry) {
    if (menu?.anchor === event.currentTarget) { setMenu(null); return; }
    setMenu({ entry, anchor: event.currentTarget });
  }

  async function favorite(entry: Entry) {
    try { await data.patch(entry, { favorite: !entry.favorite }); }
    catch (error) { report(error); }
  }

  async function move(entry: Entry, destination: string | null) {
    const target = destination ? map.get(destination) : undefined;
    if (destination && target?.kind !== 'folder') throw new Error('目标文件夹不可用。');
    if (entry.id === destination || (target && ancestry(target, map).some(parent => parent.id === entry.id))) {
      throw new Error('不能将文件夹移入自身或子目录。');
    }
    if (destination === entry.parent_id) return;
    const updated = await data.patch(entry, { parent_id: destination });
    await data.refreshEntries();
    reveal(updated);
    if (focused?.id === entry.id || folderEntry?.id === entry.id) setFolder(updated.kind === 'folder' ? updated.id : updated.parent_id);
    notify('已移动');
  }

  async function download(entry: Entry | null, format: string) {
    if (entry) {
      if (!await data.flush(entry.id)) data.assertSaved(entry.id);
    } else {
      for (const id of Object.keys(drafts)) if (!await data.flush(id)) data.assertSaved(id);
    }
    const url = entry ? `${entryUrl(entry.id)}/export?${new URLSearchParams({ format })}` : `${API}/backup`;
    const fallback = entry ? `${stem(entry.name)}.${format === 'source' ? 'json' : format}` : 'Daylight-Studio.zip';
    await saveDownload(await data.send(url), fallback);
    notify(entry ? '已导出文件' : '已导出工作室备份');
  }

  function openCreated(entry: Entry, notice: string) {
    data.record(entry);
    open(entry);
    notify(notice);
    if (entry.parent_id) void data.refreshEntries().catch(report);
  }

  async function reconsiderTree() {
    try { await Promise.all([data.refreshEntries(), data.refreshTrash()]); }
    catch (error) { report(error); }
  }

  function folderChoices(excluded?: Entry) {
    return <><option value="">我的文件（根目录）</option>{folders.filter(entry => entry.id !== excluded?.id &&
      !ancestry(entry, map).some(parent => parent.id === excluded?.id)).map(entry =>
      <option key={entry.id} value={entry.id}>{`${locationOf(entry, map)} / ${entry.name}`}</option>)}</>;
  }

  function renderModal() {
    if (!modal) return null;
    const dismiss = () => setModal(null);
    if (modal.action === 'create') return <Modal title={`新建${kinds[modal.kind].label}`} submit="创建" onDismiss={dismiss}
      onSubmit={async fields => {
        const kind = formText(fields, 'kind') as EntryKind;
        let name = formText(fields, 'name').trim();
        if (!name) throw new Error('请输入文件名称。');
        if (kind === 'note' && !/\.md$/i.test(name)) name += '.md';
        const parent_id = formText(fields, 'parent') || null;
        const entry = await data.api<Entry>(ENTRY_API, json('POST', { parent_id, kind, name }));
        openCreated(entry, `已创建 ${entry.name}`);
      }}>
      <label>文件类型<select name="kind" defaultValue={modal.kind} onChange={event => {
        const name = event.currentTarget.form?.elements.namedItem('name');
        if (name instanceof HTMLInputElement && kindOrder.some(kind => name.value === nameFor(kind))) {
          name.value = nameFor(event.currentTarget.value as EntryKind);
        }
      }}>{kindOrder.filter(kind => kind !== 'idea').map(kind => <option key={kind} value={kind}>{kinds[kind].label}</option>)}</select></label>
      <label>名称<input name="name" required maxLength={140} defaultValue={nameFor(modal.kind)} onFocus={event => event.currentTarget.select()} /></label>
      <label>保存位置<select name="parent" defaultValue={modal.parent ?? ''}>{folderChoices()}</select></label>
    </Modal>;

    if (modal.action === 'idea') return <Modal title="捕捉一个灵感" submit="收集灵感" onDismiss={dismiss}
      onSubmit={async fields => {
        const content = formText(fields, 'content').trim();
        if (!content) throw new Error('请输入灵感内容。');
        const name = Array.from(content.split(/\r?\n/, 1)[0].replace(/[\\/\u0000-\u001f]/g, ' ').trim()).slice(0, 30).join('');
        const duplicate = (value: string) => entries.some(entry => !entry.parent_id && entry.name.toLowerCase() === value.toLowerCase());
        const base = !name || name === '.' || name === '..' ? '新灵感' : name;
        let unique = base;
        for (let suffix = 2; duplicate(unique); suffix += 1) unique = `${base} ${suffix}`;
        data.record(await data.api<Entry>(ENTRY_API, json('POST', { parent_id: null, kind: 'idea', name: unique, content })));
        navigate('inbox');
        notify('灵感已收集');
      }}>
      <p className="st-sub">先把想法记下来，之后再慢慢整理。</p>
      <label>灵感内容<textarea name="content" rows={5} required maxLength={4000} placeholder="突然想到什么了？" /></label>
    </Modal>;

    if (modal.action === 'import') return <Modal title="导入文件" submit="导入" onDismiss={dismiss}
      onSubmit={async fields => {
        const file = fields.get('file');
        if (!(file instanceof File) || !file.name) throw new Error('请选择要导入的文件。');
        const kind = formText(fields, 'format');
        if (kind === 'xlsx' && !fields.has('acknowledge_xlsx')) throw new Error('请先确认 XLSX 格式限制。');
        const name = formText(fields, 'name').trim();
        if (!name) throw new Error('请输入导入名称。');
        const params = new URLSearchParams({ kind, name });
        const parent = formText(fields, 'parent');
        if (parent) params.set('parent_id', parent);
        const entry = await data.api<Entry>(`${API}/imports?${params}`, {
          method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file,
        });
        if (kind === 'zip') await reconsiderTree();
        openCreated(entry, '导入完成');
      }}>
      <p className="st-sub">选择 Markdown、Excel、CSV、Studio 源文件或工作室 ZIP。</p>
      <ImportFileFields />
      <label>导入到<select name="parent" defaultValue={currentFolder ?? ''}>{folderChoices()}</select></label>
    </Modal>;

    if (modal.action === 'backup') return <Modal title="导出工作室" submit="导出 ZIP" onDismiss={dismiss}
      onSubmit={() => download(null, 'zip')}><p className="st-sub">将工作室文件和目录打包为 ZIP，之后可通过导入功能重新加入工作室。</p></Modal>;

    if (modal.action === 'ai') return <Modal title="AI 协作" onDismiss={dismiss} wide>
      <EditorBoundary><Suspense fallback={<p role="status">正在加载 AI 协作…</p>}>
        <AgentPanel entries={entries} />
      </Suspense></EditorBoundary>
    </Modal>;

    if (modal.action === 'split') {
      const choices = files.filter(entry => entry.id !== primary?.id);
      return <Modal title="在右侧打开" submit={choices.length ? '打开' : undefined} onDismiss={dismiss}
        onSubmit={choices.length ? async fields => {
          const entry = map.get(formText(fields, 'entry'));
          if (!entry) throw new Error('请选择文件。');
          open(entry, 'right');
        } : undefined}>
        {choices.length ? <label>选择文件<select name="entry" defaultValue={liveTabs.find(id => id !== primary?.id) ?? ''} required>
          <option value="" disabled>选择要打开的文件</option>{choices.map(entry => <option key={entry.id} value={entry.id}>
            {`${locationOf(entry, map)} / ${entry.name}`}
          </option>)}
        </select></label> : <p className="st-sub">创建另一个文件后即可分屏查看。</p>}
      </Modal>;
    }

    if (!('entry' in modal)) return null;
    const entry = map.get(modal.entry.id) ?? modal.entry;
    const url = entryUrl(entry.id);
    switch (modal.action) {
      case 'rename': return <Modal title="重命名" submit="保存名称" onDismiss={dismiss}
        onSubmit={async fields => {
          const name = formText(fields, 'name').trim();
          if (!name) throw new Error('请输入文件名称。');
          await data.patch(entry, { name });
          notify('已重命名');
        }}><label>名称<input name="name" defaultValue={entry.name} required maxLength={140} onFocus={event => event.currentTarget.select()} /></label></Modal>;
      case 'move': return <Modal title={`移动 · ${entry.name}`} submit="移动" onDismiss={dismiss}
        onSubmit={fields => move(entry, formText(fields, 'parent') || null)}>
        <label>目标文件夹<select name="parent" defaultValue={entry.parent_id ?? ''}>{folderChoices(entry)}</select></label>
      </Modal>;
      case 'delete': return <Modal title="移至回收站？" submit="移至回收站" onDismiss={dismiss} onSubmit={async () => {
        const related = entry.kind === 'folder' ? entries.filter(item => ancestry(item, map).some(parent => parent.id === entry.id)).map(item => item.id) : [];
        const removed = new Set([entry.id, ...related]);
        await data.mutate(entry, revision => data.api<Entry>(`${url}?${new URLSearchParams({ expected_revision: String(revision) })}`, {
          method: 'DELETE',
        }), { related, deleted: true });
        setTabs(old => old.filter(id => !removed.has(id)));
        if (left && removed.has(left)) {
          if (secondary && !removed.has(secondary.id)) { setLeft(secondary.id); setRight(null); setFocus('left'); }
          else navigate('home');
        } else if (right && removed.has(right)) { setRight(null); setFocus('left'); }
        if (folder && removed.has(folder)) { setFolder(null); if (view === 'folder') navigate('home'); }
        await reconsiderTree();
        notify('已移至回收站');
      }}><p>将「{entry.name}」{entry.kind === 'folder' && '及其内容'}移到回收站。之后可以恢复。</p></Modal>;
      case 'restore': return <Modal title="恢复文件" submit="恢复" onDismiss={dismiss} onSubmit={async () => {
        await data.api<Entry>(`${url}/restore`, json('POST', { expected_revision: entry.revision }));
        await reconsiderTree();
        notify('已恢复');
      }}><p>从回收站恢复「{entry.name}」。</p></Modal>;
      case 'links': return <Modal title={`关联文件 · ${entry.name}`} submit="保存关联" onDismiss={dismiss}
        onSubmit={async fields => {
          const references = fields.getAll('references').map(String);
          const available = entry.references.filter(id => map.has(id));
          const changes: Partial<Pick<Entry, 'project_id' | 'references'>> = {};
          if (references.length !== available.length || references.some(id => !available.includes(id))) changes.references = references;
          if (!data.projectsError && fields.has('project')) {
            const project = formText(fields, 'project');
            const project_id = project === '' ? null : Number(project);
            if (project_id !== entry.project_id) changes.project_id = project_id;
          }
          if (Object.keys(changes).length) await data.patch(entry, changes);
          notify('关联已保存');
        }}>
        <p className="st-sub">通过引用打开其他文件。项目关联会显示在此文件的工具栏中。</p>
        <fieldset className="st-check-list"><legend>关联的文件</legend>
          {files.filter(file => file.id !== entry.id).map(file => <label key={file.id} className="st-check">
            <input type="checkbox" name="references" value={file.id} defaultChecked={entry.references.includes(file.id)} />
            <span>{locationOf(file, map)} / {file.name}</span>
          </label>)}{files.length <= 1 && <p className="st-sub">没有其他文件。</p>}
        </fieldset>
        {entry.references.some(id => !map.has(id)) && <p className="st-sub">部分引用的文件暂不可用。</p>}
        <label>关联正式项目<select name="project" defaultValue={entry.project_id ?? ''} disabled={!!data.projectsError}>
          <option value="">不关联</option>
          {entry.project_id !== null && !projects.some(project => project.id === entry.project_id) &&
            <option value={entry.project_id}>当前项目暂不可用</option>}
          {projects.map(project => <option key={project.id} value={project.id}>{project.name}</option>)}
        </select></label>
        {data.projectsError && <p className="st-error" role="alert">未能读取项目列表。{data.projectsError}</p>}
      </Modal>;
      case 'history': return <Modal title={`历史版本 · ${entry.name}`} submit="恢复版本" onDismiss={dismiss}
        onSubmit={async fields => {
          const revision = Number(formText(fields, 'revision'));
          if (!Number.isInteger(revision) || revision < 1) throw new Error('请选择要恢复的版本。');
          await data.mutate(entry, expected_revision => data.api<Entry>(`${url}/versions/${revision}/restore`, json('POST', { expected_revision })), { replaceContent: true });
          notify('已恢复历史版本');
        }}><HistoryOptions entry={entry} load={() => data.api<EntryVersion[]>(`${url}/versions`)} /></Modal>;
      case 'attachments': return <Modal title={`附件 · ${entry.name}`} submit="上传" onDismiss={dismiss} onSubmit={async fields => {
        const file = fields.get('attachment');
        if (!(file instanceof File) || !file.name) throw new Error('请选择要上传的附件。');
        await data.mutate(entry, async revision => {
          const params = new URLSearchParams({ name: file.name, expected_revision: String(revision) });
          await data.api<{ revision: number }>(`${url}/attachments?${params}`, {
            method: 'POST', headers: { 'Content-Type': file.type || 'application/octet-stream' }, body: file,
          });
          return data.api<Entry>(url);
        });
        notify('附件已上传');
      }}><AttachmentOptions entry={entry} load={() => data.api<Attachment[]>(`${url}/attachments`)}
        download={async attachment => saveDownload(await data.send(`${url}/attachments/${encodeURIComponent(attachment.id)}`), attachment.name)} />
      </Modal>;
      case 'export': return <Modal title={`导出 · ${entry.name}`} submit="导出" onDismiss={dismiss}
        onSubmit={fields => download(entry, formText(fields, 'format'))}>
        <label>文件格式<select name="format">{exportFormats[entry.kind].map(format =>
          <option key={format} value={format}>{formatLabel(format)}</option>)}</select></label>
        {entry.kind === 'sheet' && <p className="st-sub">XLSX 保存数据和公式原文。原始工作簿的样式、合并单元格和图表不会出现在导出文件中。</p>}
      </Modal>;
      case 'copy': return <Modal title={`复制 · ${entry.name}`} submit="复制" onDismiss={dismiss}
        onSubmit={async fields => {
          if (!await data.flush(entry.id)) data.assertSaved(entry.id);
          const source = await data.read(entry.id);
          const name = formText(fields, 'name').trim();
          if (!name) throw new Error('请输入文件名称。');
          const created = await data.api<Entry>(ENTRY_API, json('POST', { kind: source.kind, name, parent_id: source.parent_id, content: source.content, references: source.references }));
          openCreated(created, '已复制文件');
        }}><label>副本名称<input name="name" maxLength={140} required
          defaultValue={`${stem(entry.name).slice(0, 120)} · 副本${kinds[entry.kind].ext}`} /></label></Modal>;
      case 'convert': {
        const kind = conversion[entry.kind];
        if (!kind) return null;
        const label = conversionTitle[kind];
        return <Modal title={label ?? '转换文件'} submit="创建转换文件" onDismiss={dismiss} onSubmit={async fields => {
          const name = formText(fields, 'name').trim();
          if (!name) throw new Error('请输入新文件名称。');
          if (!await data.flush(entry.id)) data.assertSaved(entry.id);
          const source = await data.read(entry.id);
          const created = await data.api<Entry>(`${url}/convert`, json('POST', { expected_revision: source.revision, kind, name }));
          openCreated(created, '已创建转换文件');
        }}>
          <p className="st-sub">在同一目录创建新文件，并保留对「{entry.name}」的引用。</p>
          <label>新文件名称<input name="name" required maxLength={140}
            defaultValue={`${stem(entry.name).slice(0, 110)} · ${kinds[kind].label}${kinds[kind].ext}`} /></label>
        </Modal>;
      }
      case 'conflict': return <Modal title={`解决保存冲突 · ${entry.name}`} onDismiss={dismiss}
        onSubmit={async (_, intent) => {
          await data.resolve(entry.id, intent === 'keep');
          notify(intent === 'keep' ? '本地内容已保存为新版本' : '已加载服务器版本');
        }}>
        <p>服务器上的文件已更新。你的更改仍保留在此页面。</p>
        <p className="st-sub">载入服务器版本会丢弃这份本地草稿。保存本地草稿会以它替换服务器内容，并保留历史版本。</p>
        <div className="st-conflict-actions">
          <button type="submit" value="reload" className="st-button">载入服务器版本</button>
          <button type="submit" value="keep" className="st-button st-primary">保存本地草稿</button>
        </div>
      </Modal>;
    }
  }

  function menuItems(entry: Entry): MenuItem[] {
    const items: MenuItem[] = [
      { label: '重命名', icon: 'edit', act: () => chooseEntry('rename', entry) },
      { label: entry.favorite ? '取消收藏' : '收藏', icon: 'star', act: () => { void favorite(entry); } },
      { label: '移动到…', icon: 'move', act: () => chooseEntry('move', entry) },
    ];
    if (entry.kind !== 'folder') {
      items.push(
        { label: '复制文件', icon: 'copy', act: () => chooseEntry('copy', entry) },
        { label: '在右侧打开', icon: 'split', act: () => split(entry, true) },
        { label: '附件', icon: 'upload', act: () => chooseEntry('attachments', entry) },
      );
    }
    items.push({ label: entry.kind === 'folder' ? '导出文件夹 ZIP' : '导出', icon: 'download', act: () => chooseEntry('export', entry) });
    items.push({ label: '移至回收站', icon: 'trash', danger: true, act: () => chooseEntry('delete', entry) });
    return items;
  }

  function more(entry: Entry, className = '') {
    return <IconButton icon="more" label={`${entry.name}的操作`} className={className}
      expanded={menu?.entry.id === entry.id && menu.anchor.classList.contains(className.split(' ')[0] || 'st-icon-button')}
      onClick={event => showMenu(event, entry)} />;
  }

  function fileLine(entry: Entry, deleted = false) {
    return <li key={entry.id} className="st-file-line">
      <FileIcon kind={entry.kind} />
      <div className="st-file-line-copy">
        {deleted ? <span>{entry.name}</span> : <button type="button" onClick={() => open(entry)}>{entry.name}</button>}
        <small>{locationOf(entry, locations)} · {kinds[entry.kind].label}</small>
      </div>
      {deleted ? <button type="button" className="st-button" onClick={() => chooseEntry('restore', entry)}>
        <Icon name="restore" />恢复<span className="st-sr-only"> {entry.name}</span>
      </button> : more(entry, 'st-list-more')}
    </li>;
  }

  function renderTree(parent: string | null, depth = 0, ancestors = new Set<string>()) {
    const ordered = (children.get(parent) ?? []).filter(entry => !ancestors.has(entry.id));
    if (!ordered.length) return null;
    return <ul className="st-tree-list">{ordered.map(entry => {
      const isFolder = entry.kind === 'folder';
      const isOpen = isFolder && expanded.has(entry.id);
      const selected = (view === 'folder' && entry.id === currentFolder) || focused?.id === entry.id;
      return <li key={entry.id}>
        <div className={`st-tree-row${selected ? ' is-selected' : ''}${dragOver === entry.id ? ' is-drop-target' : ''}`}
          style={{ '--st-level': depth } as CSSProperties}
          onDragOver={isFolder ? event => {
            const id = dragId.current;
            if (!id || id === entry.id || ancestry(entry, map).some(folder => folder.id === id)) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = 'move';
            setDragOver(entry.id);
          } : undefined}
          onDragLeave={event => {
            if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setDragOver(null);
          }}
          onDrop={isFolder ? event => {
            const id = dragId.current;
            if (!id) return;
            event.preventDefault();
            setDragOver(null);
            dragId.current = null;
            const moved = map.get(id);
            if (moved) void move(moved, entry.id).catch(report);
          } : undefined}>
          {isFolder ? <IconButton className="st-tree-chevron" icon={isOpen ? 'down' : 'chevron'}
            label={`${isOpen ? '折叠' : '展开'} ${entry.name}`} expanded={isOpen} onClick={() => toggleFolder(entry.id)} /> : <span className="st-tree-pad" />}
          <button type="button" className="st-tree-entry" aria-current={selected ? 'page' : undefined} title={entry.name}
            onClick={() => open(entry)} draggable onDragStart={event => {
              dragId.current = entry.id;
              event.dataTransfer.effectAllowed = 'move';
              event.dataTransfer.setData('text/plain', entry.id);
            }} onDragEnd={() => { dragId.current = null; setDragOver(null); }}>
            <FileIcon kind={entry.kind} /><span>{entry.name}</span>
          </button>
          {more(entry, 'st-tree-more')}
        </div>
        {isOpen && renderTree(entry.id, depth + 1, new Set([...ancestors, entry.id]))}
      </li>;
    })}</ul>;
  }

  function saveControl(entry: Entry) {
    const draft = drafts[entry.id];
    if (draft?.state === 'conflict') return <button type="button" className="st-text-button st-danger-text"
      onClick={() => chooseEntry('conflict', entry)}>解决版本冲突</button>;
    if (draft?.state === 'error') return <button type="button" className="st-text-button st-danger-text" title={draft.error}
      onClick={() => { void data.flush(entry.id); }}>重试保存</button>;
    return null;
  }

  function renderEditor(entry: Entry, pane: 'left' | 'right') {
    const project = projects.find(item => item.id === entry.project_id);
    const draft = drafts[entry.id];
    const editorEntry = draft ? { ...entry, content: draft.content } : entry;
    const chartSource = entry.kind === 'chart' ? editorEntry.content?.source?.file_id : undefined;
    const links = [...new Set([...entry.references, ...entries.filter(item => item.references.includes(entry.id) ||
      (item.kind === 'chart' && (drafts[item.id]?.content ?? item.content)?.source?.file_id === entry.id)).map(item => item.id),
    ...(typeof chartSource === 'string' ? [chartSource] : [])])];
    const targetKind = conversion[entry.kind];
    return <section key={entry.id} className={`st-editor${pane === focus ? ' is-focused' : ''}`}
      aria-label={`${pane === 'left' ? '主编辑区' : '分屏编辑区'} · ${entry.name}`}
      onFocusCapture={() => setFocus(pane)} onPointerDownCapture={() => setFocus(pane)}>
      <header className="st-editor-head">
        <FileIcon kind={entry.kind} />
        <div className="st-editor-path" title={`${locationOf(entry, map)} / ${entry.name}`}>
          {locationOf(entry, map)} / <strong>{entry.name}</strong>
        </div>
        <IconButton icon="star" label={entry.favorite ? '取消收藏' : '收藏'} pressed={entry.favorite} className={entry.favorite ? 'st-starred' : ''}
          onClick={() => { void favorite(entry); }} />
        <IconButton icon="download" label="导出文件" onClick={() => chooseEntry('export', entry)} />
        <IconButton icon="split" label={right ? '关闭分屏' : '分屏'} pressed={!!right} onClick={() => split(entry)} />
        {more(entry, 'st-editor-more')}
      </header>
      <div className="st-editor-links" aria-label="文档工具与引用">
        <button type="button" onClick={() => chooseEntry('history', entry)}>历史版本</button>
        <button type="button" onClick={() => chooseEntry('links', entry)}>关联文件</button>
        {targetKind && <button type="button" onClick={() => chooseEntry('convert', entry)}>{conversionTitle[targetKind]}</button>}
        {project && <span className="st-chip">{project.name}</span>}
        {links.map(id => {
          const linked = map.get(id);
          return linked ? <button type="button" className="st-chip" key={id} onClick={() => open(linked)}>↗ {linked.name}</button> :
            <span className="st-chip" key={id}>引用不可用</span>;
        })}
      </div>
      {draft && (draft.state === 'conflict' || draft.state === 'error') && <div className="st-save-alert">
        <span role="status">{draft.state === 'conflict' ? '服务器已有新版本，本地草稿已保留。' : `保存失败。${draft.error ?? ''}`}</span>
        {saveControl(entry)}
      </div>}
      <div className="st-editor-content">
        {fileErrors[entry.id] ? <div className="st-empty" role="alert">{fileErrors[entry.id]}
          <button type="button" className="st-button" onClick={() => readFile(entry.id)}>重新读取</button></div> :
          !data.full.has(entry.id) ? <p className="st-empty" role="status">正在打开文件…</p> :
          <EditorBoundary key={data.epochs[entry.id] ?? 0}>
            <Suspense fallback={<p className="st-empty" role="status">正在加载编辑器…</p>}>
              <Editor entry={editorEntry} entries={editorEntries} onOpenEntry={linked=>open(linked)} onChange={content => data.change(entry.id, entry.revision, content)} />
            </Suspense>
          </EditorBoundary>}
      </div>
    </section>;
  }

  function renderWelcome() {
    return <div className="st-welcome">
      <section className="st-hero">
        <div className="st-eyebrow">YOUR CREATIVE WORKSPACE</div>
        <h1>今天，想创造点什么？</h1>
        <p>在有序的工作之外，给尚未成形的想法留一点空间。<br />笔记、表格、图形和灵感，都在这里慢慢长成作品。</p>
        <button type="button" className="st-button" onClick={() => create('idea')}><Icon name="idea" />捕捉一个灵感<Icon name="arrow" /></button>
      </section>
      <section aria-labelledby="st-create-heading">
        <div className="st-section-heading"><h2 id="st-create-heading">开始创作</h2><span className="st-sub">选择一种文件类型</span></div>
        <div className="st-tools">{kindOrder.map(kind => {
          const item = kinds[kind];
          const label = kind === 'folder' ? '新建文件夹' : kind === 'idea' ? '记录灵感' : item.label;
          return <button key={kind} type="button" className="st-tool" onClick={() => create(kind)}>
            <FileIcon kind={kind} tile /><span><strong>{label}</strong><small>{item.hint}</small></span>
          </button>;
        })}</div>
      </section>
      <section aria-labelledby="st-recent-heading">
        <div className="st-section-heading"><h2 id="st-recent-heading">继续上次的工作</h2>
          <IconButton icon="arrow" label="全部最近文件" onClick={() => navigate('recent')} />
        </div>
        <div className="st-recent-grid">
          <section className="st-panel"><h3>最近打开</h3>{lists.recent.length ?
            <ul>{lists.recent.slice(0, 3).map(entry => fileLine(entry))}</ul> : <p className="st-empty">还没有最近文件</p>}</section>
          <section className="st-panel"><h3>灵感收集箱</h3>{lists.inbox.length ?
            <ul>{lists.inbox.slice(0, 3).map(entry => fileLine(entry))}</ul> : <p className="st-empty">等待新的灵感</p>}
            <button type="button" className="st-button st-capture" onClick={() => create('idea')}><Icon name="plus" />快速记录</button>
          </section>
        </div>
      </section>
    </div>;
  }

  function renderList() {
    if (view === 'editor' || view === 'home') return null;
    const isFolder = view === 'folder';
    const title = isFolder ? folderEntry?.name ?? '我的文件' : listViews[view].label;
    const hint = isFolder ? `文件夹 · ${folderEntry ? locationOf(folderEntry, map) : '我的文件'}` : listViews[view].hint;
    const rows = isFolder ? children.get(currentFolder) ?? [] : lists[view];
    return <div className="st-list-page">
      <header className="st-section-heading"><div><h1>{title}</h1><p className="st-sub">{hint}</p></div>
        {(isFolder || view === 'inbox') && <button className="st-button st-primary" onClick={() => create(isFolder ? 'note' : 'idea')}>
          <Icon name="plus" />{isFolder ? '新建' : '记录'}
        </button>}
      </header>
      <div className="st-panel">{view === 'trash' && treeError ? <div className="st-empty" role="alert">{treeError}
        <button type="button" className="st-button" onClick={() => navigate('trash')}>重试</button></div> : rows.length ?
        <ul>{rows.map(entry => fileLine(entry, view === 'trash'))}</ul> : <p className="st-empty">这里还没有内容。</p>}</div>
    </div>;
  }

  function toggleSidebar() {
    const mobile = matchMedia('(max-width: 760px)').matches;
    setSidebar(old => mobile ? { ...old, mobile: !old.mobile } : { ...old, desktop: !old.desktop });
  }

  useEffect(() => {
    if (!sidebar.mobile) return;
    const breakpoint = matchMedia('(max-width: 760px)');
    document.getElementById('st-search')?.focus();
    const onResize = () => { if (!breakpoint.matches) closeSidebar(); };
    breakpoint.addEventListener('change', onResize);
    return () => breakpoint.removeEventListener('change', onResize);
  }, [sidebar.mobile]);

  if (session === 'login') return <Login hasDrafts={!!Object.keys(drafts).length} onLogin={async () => {
    await data.load();
    for (const id of Object.keys(drafts)) if (drafts[id].state !== 'conflict') void data.flush(id);
  }} />;
  if (session !== 'ready') return <main className="st-session"><div className="st-session-card">
    <div className="st-logo"><Icon name="sparkle" /></div><h1>Daylight Studio</h1>
    {session === 'loading' ? <p role="status">正在连接工作室…</p> : <>
      <p className="st-error" role="alert">{data.loadError}</p>
      <button type="button" className="st-button st-primary" onClick={() => { void data.load(); }}>重新连接</button>
    </>}
  </div></main>;

  const search = query.trim().toLocaleLowerCase();
  const matches = search ? sorted.filter(entry => `${entry.name} ${locationOf(entry, map)}`.toLocaleLowerCase().includes(search)) : [];
  const stalled = Object.entries(drafts).filter(([, draft]) => draft.state === 'error' || draft.state === 'conflict');
  const hiddenDrafts = stalled.filter(([id]) => view !== 'editor' || (id !== left && id !== right));
  const saving = Object.values(drafts).some(draft => draft.state === 'saving' || draft.state === 'queued');
  const saveLabel = stalled.length ? `有 ${stalled.length} 个文件未保存` : saving ? '正在保存…' : '已连接到工作室';

  return <div className={`st-app${sidebar.desktop ? '' : ' st-sidebar-collapsed'}`}>
    <nav className="st-rail" aria-label="Daylight 导航" {...(sidebar.mobile ? { inert: '' } : {})}>
      <div className="st-logo" title="Daylight Studio"><Icon name="sparkle" /></div>
      <a href="/" className="st-icon-button" aria-label="返回 Daylight 工作台" title="返回 Daylight 工作台"><Icon name="home" /></a>
      <IconButton icon="studio" label="工作室首页" className="st-rail-active" onClick={() => navigate('home')} />
      <a href="/collaboration/" className="st-icon-button" aria-label="AI 协作与日常" title="AI 协作与日常"><Icon name="sparkle" /></a>
      <IconButton icon="settings" label="工作室备份" className="st-rail-bottom" onClick={() => setModal({ action: 'backup' })} />
      <span className="st-avatar" aria-hidden="true">R</span>
    </nav>
    {sidebar.mobile && <div className="st-scrim" aria-hidden="true" onClick={() => closeSidebar(true)} />}
    <aside id="st-sidebar" className={`st-sidebar${sidebar.mobile ? ' is-open' : ''}`} aria-label="工作室文件导航">
      <div className="st-sidebar-head">
        <div className="st-sidebar-title"><strong>Studio</strong><div className="st-sidebar-buttons">
          <IconButton icon="plus" label="新建文件" onClick={() => create()} />
          <IconButton icon="close" label="关闭文件树" className="st-mobile-close" onClick={() => closeSidebar(true)} />
        </div></div>
        <div className="st-sub">你的创意工作室</div>
        <label className="st-search" htmlFor="st-search"><Icon name="search" />
          <input id="st-search" type="search" aria-label="搜索文件" value={query} onChange={event => setQuery(event.currentTarget.value)} placeholder="搜索文件…" />
        </label>
      </div>
      <nav className="st-shortcuts" aria-label="文件快捷视图">
        {(['recent', 'favorites', 'inbox'] as const).map(key => <button type="button" key={key}
          aria-current={view === key ? 'page' : undefined} className={view === key ? 'is-selected' : ''} onClick={() => navigate(key)}>
          <Icon name={listViews[key].icon} /><span>{listViews[key].label}</span><small>{lists[key].length}</small>
        </button>)}
      </nav>
      <div className="st-tree-area">
        <div className="st-tree-heading"><h2>{search ? '搜索结果' : '我的文件'}</h2>
          <IconButton icon="folderplus" label="新建文件夹" onClick={() => create('folder')} />
        </div>
        {search ? matches.length ? <ul className="st-search-results">{matches.map(entry => <li key={entry.id}>
          <button type="button" onClick={() => open(entry)} title={`${locationOf(entry, map)} / ${entry.name}`}>
            <FileIcon kind={entry.kind} /><span>{entry.name}<small>{locationOf(entry, map)}</small></span>
          </button>
        </li>)}</ul> : <p className="st-empty">找不到匹配的文件。</p> : entries.length ? renderTree(null) : <p className="st-empty">还没有文件。</p>}
      </div>
      <div className="st-sidebar-foot">
        <button type="button" className={view === 'trash' ? 'is-selected' : ''} aria-current={view === 'trash' ? 'page' : undefined}
          onClick={() => navigate('trash')}><Icon name="trash" /><span>回收站</span><small>{trash.length}</small></button>
        <button type="button" onClick={() => { void reconsiderTree(); }}><Icon name="restore" /><span>刷新文件</span></button>
      </div>
    </aside>
    <div className="st-main" {...(sidebar.mobile ? { inert: '' } : {})}>
      <header className="st-top">
        <div ref={sidebarToggle}>
          <button type="button" className="st-icon-button st-desktop-toggle" aria-label={sidebar.desktop ? '折叠文件树' : '展开文件树'}
            aria-expanded={sidebar.desktop} aria-controls="st-sidebar" onClick={toggleSidebar}><Icon name="menu" /></button>
          <button type="button" className="st-icon-button st-mobile-toggle" aria-label="展开文件树" aria-expanded={sidebar.mobile}
            aria-controls="st-sidebar" onClick={toggleSidebar}><Icon name="menu" /></button>
        </div>
        <div className="st-crumb"><b>Daylight Studio</b>{focused ? <> / {locationOf(focused, map)}</> : folderEntry && view === 'folder' ? <> / {folderEntry.name}</> : null}</div>
        <div className="st-top-actions">
          <button type="button" className="st-button" aria-label="记录灵感" title="记录灵感" onClick={() => create('idea')}><Icon name="idea" /><span>记录灵感</span></button>
          <button type="button" className="st-button st-primary" aria-label="新建" title="新建" onClick={() => create()}><Icon name="plus" /><span>新建</span></button>
          <button type="button" className="st-button" aria-label="导入文件" title="导入文件" onClick={() => setModal({ action: 'import' })}><Icon name="upload" /><span>导入</span></button>
          <button type="button" className="st-button" aria-label="导出工作室" title="导出工作室" onClick={() => setModal({ action: 'backup' })}><Icon name="download" /><span>导出工作室</span></button>
          <button type="button" className="st-button st-ai" aria-label="AI 协作" title="AI 协作" onClick={() => setModal({ action: 'ai' })}><Icon name="sparkle" /><span>AI 协作</span></button>
        </div>
      </header>
      <nav className="st-tabs" aria-label="打开的文件">
        <div className={`st-tab${view === 'home' ? ' is-active' : ''}`}><button type="button" className="st-tab-open"
          aria-current={view === 'home' ? 'page' : undefined} onClick={() => navigate('home')}><Icon name="home" /><span>工作室</span></button></div>
        {liveTabs.map(id => {
          const entry = map.get(id)!;
          const active = view === 'editor' && id === left;
          const second = view === 'editor' && id === right;
          return <div key={id} className={`st-tab${active ? ' is-active' : ''}${second ? ' is-secondary' : ''}`}>
            <button type="button" className="st-tab-open" aria-current={focused?.id === id ? 'page' : undefined} title={entry.name}
              onClick={() => selectTab(id)}><FileIcon kind={entry.kind} /><span>{entry.name}</span>
              {drafts[id] && <span className="st-tab-dot" aria-label="尚未保存" />}
            </button>
            <IconButton icon="close" className="st-tab-close" label={`关闭 ${entry.name}`} onClick={() => closeTab(id)} />
          </div>;
        })}
        <IconButton icon="plus" className="st-tab-add" label="新建标签页" onClick={() => create()} />
      </nav>
      {hiddenDrafts.length > 0 && <div className="st-save-alert st-save-summary" aria-label="未保存的文件">{hiddenDrafts.map(([id]) => {
        const entry = map.get(id);
        return <div key={id}><span>{entry?.name ?? '不可用的文件'} · 未保存</span>{entry && saveControl(entry)}</div>;
      })}</div>}
      <main ref={mainBody} className="st-body" aria-label="工作室内容" tabIndex={-1}>
        {view === 'editor' && primary ? <div className="st-editors">{renderEditor(primary, 'left')}{secondary && renderEditor(secondary, 'right')}</div> :
          view === 'home' || view === 'editor' ? renderWelcome() : renderList()}
      </main>
      <footer className="st-status" aria-label="工作室状态">
        <span className={`st-status-dot${stalled.length ? ' is-error' : saving ? ' is-saving' : ''}`} aria-hidden="true" />
        <span role="status">{saveLabel}</span>
        {focused && <span className="st-status-detail">{kinds[focused.kind].label} · r{focused.revision}</span>}
        <span className="st-status-brand">Daylight Studio</span>
      </footer>
    </div>
    {menu && <EntryMenu key={menu.entry.id} target={menu} items={menuItems(map.get(menu.entry.id) ?? menu.entry)} onClose={restoreFocus => {
      setMenu(null);
      if (restoreFocus && menu.anchor.isConnected) menu.anchor.focus();
    }} />}
    {renderModal()}
    {toast && <div className={`st-toast${toast.error ? ' is-error' : ''}`} role={toast.error ? 'alert' : 'status'}>{toast.text}</div>}
  </div>;
}

const root = document.getElementById('root');
if (!root) throw new Error('Daylight Studio mount point is missing.');
createRoot(root).render(<Studio />);
