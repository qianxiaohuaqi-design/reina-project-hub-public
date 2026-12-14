import { useEffect, useState } from 'react';
import type { Entry } from './types';
import './agentPanel.css';

type Principal = { id: string; name: string; enabled: boolean };
type Grant = { file_id: string; scopes: string[] };
type Preview = {
  preview_id: string;
  principal_id: string;
  status: string;
  target_name: string;
  target_revision: number;
  action: string;
  reason: string;
  payload_hash: string;
  diff?: unknown;
};
type Audit = { id: number; actor_id: string; action: string; outcome: string; created_at: string };

async function request<T>(path: string, method = 'GET', payload?: unknown): Promise<T> {
  const response = await fetch('/api/studio/agent' + path, {
    method, headers: { 'X-Workspace-Request': '1', 'Content-Type': 'application/json' },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '无法处理此请求');
  return data as T;
}

const labels: Record<string, string> = {
  read: '读取', write: '提议修改', export: '导出', create_child: '在目录中新建',
  pending: '待确认', approved: '待执行', applied: '已执行', revoked: '已撤销',
  rejected: '已拒绝', expired: '已过期', conflict: '已冲突', failed: '执行失败',
};

export default function AgentPanel({ entries }: { entries: Entry[] }) {
  const [enabled, setEnabled] = useState(false);
  const [principals, setPrincipals] = useState<Principal[]>([]);
  const [principal, setPrincipal] = useState('');
  const [files, setFiles] = useState<Grant[]>([]);
  const [target, setTarget] = useState('');
  const [chosenScopes, setChosenScopes] = useState<string[]>([]);
  const [name, setName] = useState('');
  const [token, setToken] = useState('');
  const [operations, setOperations] = useState<Preview[]>([]);
  const [focus, setFocus] = useState<Preview | null>(null);
  const [events, setEvents] = useState<Audit[]>([]);
  const [tab, setTab] = useState<'grants' | 'preview' | 'audit'>('grants');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);

  async function refresh() {
    const info = await request<{ enabled: boolean; items: Principal[] }>('/principals');
    setEnabled(info.enabled);
    setPrincipals(info.items);
    setPrincipal(current => current || info.items[0]?.id || '');
    setOperations((await request<{ items: Preview[] }>('/operations')).items);
  }

  async function act(callback: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setStatus('');
    try { await callback(); } catch (error) { setStatus((error as Error).message); }
    finally { setBusy(false); }
  }

  useEffect(() => { void refresh().catch(error => setStatus(error.message)); }, []);
  useEffect(() => {
    setFiles([]);
    if (!principal) return;
    let active = true;
    request<{ items: Grant[] }>('/principals/' + principal + '/grants').then(info => {
      if (active) setFiles(info.items);
    }).catch(error => { if (active) setStatus(error.message); });
    return () => { active = false; };
  }, [principal]);
  useEffect(() => { setChosenScopes(files.find(grant => grant.file_id === target)?.scopes || []); }, [target, files]);

  const editor = entries.find(entry => entry.id === target);
  const scopes = editor?.kind === 'folder' ? ['read', 'create_child'] : ['read', 'write', 'export'];
  const pending = operations.filter(item => item.status === 'pending' || item.status === 'approved').length;

  return <div className="studio-agent">
    <p className="studio-agent-state"><strong>{enabled ? '已启用' : 'AI 接口已关闭'}</strong> · 每个客户端单独授权，默认无文件权限。私人日历不在此范围内。</p>
    <nav aria-label="AI 协作视图">
      <button type="button" aria-pressed={tab === 'grants'} onClick={() => setTab('grants')}>客户端与授权</button>
      <button type="button" aria-pressed={tab === 'preview'} onClick={() => void act(async () => { setTab('preview'); await refresh(); })}>修改预览（{pending}）</button>
      <button type="button" aria-pressed={tab === 'audit'} onClick={() => void act(async () => { setTab('audit'); setEvents((await request<{ items: Audit[] }>('/audit')).items); })}>审计记录</button>
      <button type="button" onClick={() => void act(refresh)}>刷新</button>
    </nav>
    {status && <p role="status">{status}</p>}
    {tab === 'grants' && <>
      <fieldset disabled={busy}>
        <legend>注册客户端</legend>
        <input aria-label="客户端名称" value={name} maxLength={100} placeholder="例如 Codex 本地" onChange={event => setName(event.target.value)}/>
        <button disabled={!name.trim()} type="button" onClick={() => void act(async () => {
          const result = await request<{ principal: Principal; token: string }>('/principals', 'POST', { name: name.trim() });
          setName(''); setToken(result.token); setPrincipal(result.principal.id); await refresh();
        })}>生成独立凭据</button>
        {token && <div className="studio-agent-secret"><label>仅显示一次，请保存到客户端的凭据管理器
          <textarea readOnly spellCheck={false} value={token}/>
        </label><button type="button" onClick={() => setToken('')}>隐藏凭据</button></div>}
      </fieldset>
      <fieldset disabled={busy || !principals.length}>
        <legend>文件授权</legend>
        <label>客户端 <select value={principal} onChange={event => setPrincipal(event.target.value)}>
          {principals.map(item => <option key={item.id} value={item.id}>{item.name}{item.enabled ? '' : '（停用）'}</option>)}
        </select></label>
        {principals.find(item => item.id === principal) && <button type="button" onClick={() => void act(async () => {
          const current = principals.find(item => item.id === principal);
          if (!current) return;
          await request('/principals/' + principal, 'PATCH', { enabled: !current.enabled }); await refresh();
        })}>{principals.find(item => item.id === principal)?.enabled ? '停用客户端' : '重新启用'}</button>}
        <label>文件 <select value={target} onChange={event => setTarget(event.target.value)}>
          <option value="">选择文件或目录</option>
          {entries.filter(entry => !entry.deleted_at).map(entry => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
        </select></label>
        {editor && <div className="studio-agent-scopes">{scopes.map(scope => <label key={scope}>
          <input type="checkbox" checked={chosenScopes.includes(scope)} onChange={event =>
            setChosenScopes(value => event.target.checked ? [...value, scope] : value.filter(item => item !== scope))}/>{labels[scope]}
        </label>)}</div>}
        <button type="button" disabled={!target || !principal} onClick={() => void act(async () => {
          const grant = await request<Grant>('/principals/' + principal + '/grants/' + target, 'PUT', { scopes: chosenScopes });
          setFiles(value => [...value.filter(item => item.file_id !== target), grant]);
          setStatus(chosenScopes.length ? '授权已保存' : '已取消此文件授权');
        })}>保存权限</button>
        <p>清空权限后保存即撤销。目录授权不会继承给子文件。</p>
      </fieldset>
    </>}
    {tab === 'preview' && <section aria-label="修改预览">
      {operations.length === 0 && <p>还没有修改请求。</p>}
      <ul>{operations.map(item => <li key={item.preview_id}><button type="button" onClick={() => void act(async () => {
        setFocus(await request<Preview>('/operations/' + item.preview_id));
      })}>{item.target_name} · {item.action} · {labels[item.status] || item.status}</button></li>)}</ul>
      {focus && <fieldset disabled={busy}>
        <legend>检查修改 · {focus.target_name}</legend>
        <p>基线版本 {focus.target_revision} · {labels[focus.status] || focus.status}</p><p>{focus.reason}</p>
        <pre tabIndex={0}>{JSON.stringify(focus.diff, null, 2)}</pre>
        {['pending', 'approved'].includes(focus.status) && ['approve', 'reject'].map(decision =>
          <button key={decision} type="button" onClick={() => void act(async () => {
            setFocus(await request<Preview>('/operations/' + focus.preview_id + '/' + decision, 'POST', { payload_hash: focus.payload_hash }));
            await refresh();
          })}>{decision === 'approve' ? '允许此次修改' : '拒绝修改'}</button>)}
      </fieldset>}
    </section>}
    {tab === 'audit' && <ul aria-label="最近审计记录">{events.length === 0 && <li>暂无审计事件</li>}
      {events.map(event => <li key={event.id}>{event.created_at} · {event.actor_id} · {event.action} · {event.outcome}</li>)}</ul>}
  </div>;
}
