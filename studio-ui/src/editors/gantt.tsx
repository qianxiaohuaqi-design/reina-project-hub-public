import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import Gantt from 'frappe-gantt';
import './gantt.css';
import type { EditorProps } from '../editors';
import { downloadBlob, exportName, svgToPng } from './download';

type ProjectTask = {id:number;title:string;plan_date:string|null;due_date:string|null;status:string;mcp_version:string};
type Task = { id: string; name: string; start: string; end: string; progress: number; dependencies: string[]; group?:string; milestone?:boolean; source_task_id?:number };
const viewLabels = { Day: '日', Week: '周', Month: '月' } as const;
type View = keyof typeof viewLabels;
const dayMs = 86_400_000;
const namespace = 'http://www.w3.org/2000/svg';

// Daylight's task form owns mutations. Frappe's drag binding installs a
// document-level listener without a destructor, including in readonly mode.
class TaskTimeline extends Gantt {
  protected override bind_events() {}
}

function isDate(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(value);
  return Number.isFinite(+date) && date.toISOString().startsWith(value);
}

function normalizeTasks(content: unknown): Task[] {
  const list = (content as { tasks?: Task[] } | null)?.tasks;
  if (!Array.isArray(list)) return [];
  return list.filter((task) => task && typeof task.id === 'string' && typeof task.name === 'string'
    && isDate(task.start) && isDate(task.end) && task.start <= task.end).map((task) => ({
    ...task,
    progress: Number.isFinite(task.progress) ? task.progress : 0,
    dependencies: Array.isArray(task.dependencies) ? task.dependencies
      : typeof task.dependencies === 'string' ? (task.dependencies as string).split(',').map((id) => id.trim()).filter(Boolean) : [],
  }));
}

function escapeText(text: string) {
  // Frappe uses innerHTML for task bar labels.
  return text.replace(/[&<>"']/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[character]!);
}

function hasCycle(tasks: Task[]) {
  const byId = new Map(tasks.map((task) => [task.id, task]));
  const checked = new Set<string>();
  const visiting = new Set<string>();
  function visit(id: string): boolean {
    if (checked.has(id)) return false;
    if (visiting.has(id)) return true;
    visiting.add(id);
    const cycle = byId.get(id)?.dependencies.some(visit) ?? false;
    visiting.delete(id);
    checked.add(id);
    return cycle;
  }
  return tasks.some(({ id }) => visit(id));
}

function today() {
  const date = new Date();
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

function exportTimeline(host: HTMLElement) {
  const original = host.querySelector('svg.gantt') as SVGSVGElement | null;
  if (!original) throw new Error('Timeline unavailable');
  const svg = original.cloneNode(true) as SVGSVGElement;
  const width = Math.max(original.getBoundingClientRect().width, Number(original.querySelector('.grid-row')?.getAttribute('width')));
  const height = original.getBoundingClientRect().height;
  if (!width || !height) throw new Error('Empty timeline');
  const properties = ['fill', 'stroke', 'stroke-width', 'stroke-dasharray', 'opacity', 'font-family', 'font-size',
    'font-weight', 'text-anchor', 'dominant-baseline'];
  const current = original.querySelectorAll('*');
  svg.querySelectorAll<SVGElement>('*').forEach((node, index) => {
    const style = window.getComputedStyle(current[index]);
    for (const property of properties) {
      const value = style.getPropertyValue(property);
      if (!value || (value.includes('url(') && !value.includes('#diagonalHatch'))) continue;
      node.style.setProperty(property, value.includes('#diagonalHatch') ? 'url(#diagonalHatch)' : value);
    }
  });
  svg.querySelectorAll('.handle-group, .grid-column').forEach((element) => element.remove());
  const background = document.createElementNS(namespace, 'rect');
  background.setAttribute('width', String(width));
  background.setAttribute('height', String(height));
  background.setAttribute('fill', '#fff');
  svg.prepend(background);
  const header = host.querySelector<HTMLElement>('.grid-header');
  const headerBounds = header?.getBoundingClientRect();
  for (const label of host.querySelectorAll<HTMLElement>('.upper-text, .lower-text')) {
    const left = parseFloat(label.style.left);
    if (!headerBounds || !Number.isFinite(left)) continue;
    const text = document.createElementNS(namespace, 'text');
    const bounds = label.getBoundingClientRect();
    const upper = label.classList.contains('upper-text');
    text.setAttribute('x', String(left + (upper ? 2 : bounds.width / 2)));
    text.setAttribute('y', String(bounds.top - headerBounds.top + bounds.height / 2));
    text.setAttribute('text-anchor', upper ? 'start' : 'middle');
    text.setAttribute('dominant-baseline', 'middle');
    text.setAttribute('font-family', 'system-ui, sans-serif');
    text.setAttribute('font-size', upper ? '14' : '12');
    text.setAttribute('fill', upper ? '#354b65' : '#6f8196');
    text.textContent = label.textContent;
    svg.append(text);
  }
  svg.setAttribute('width', String(width));
  svg.setAttribute('height', String(height));
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  const blob = new Blob([new XMLSerializer().serializeToString(svg)], { type: 'image/svg+xml;charset=utf-8' });
  return { blob, width, height };
}

export default function GanttEditor({ entry, onChange }: EditorProps) {
  const tasks = useMemo(() => normalizeTasks(entry.content), [entry.content]);
  const [scale, setScale] = useState<View>('Week');
  const [draft, setDraft] = useState<Task | null>(null);
  const [error, setError] = useState('');
  const [liveOpen,setLiveOpen]=useState(false);
  const [liveTasks,setLiveTasks]=useState<ProjectTask[]>([]);
  const [liveError,setLiveError]=useState('');
  const [refresh,setRefresh]=useState(0);
  const [busyTask,setBusyTask]=useState<number|null>(null);
  useEffect(()=>{
    if(!liveOpen||entry.project_id===null){setLiveTasks([]);return;}
    const controller=new AbortController();
    const load=async()=>{try{const r=await fetch('/api/studio/entries/'+encodeURIComponent(entry.id)+'/project-tasks',{credentials:'same-origin',signal:controller.signal});if(!r.ok)throw Error('项目任务不可用');const body=await r.json();if(!controller.signal.aborted){setLiveTasks(body.items);setLiveError('')}}catch{if(!controller.signal.aborted){setLiveTasks([]);setLiveError('读取失败，请刷新重试。')}}};
    void load();const timer=window.setInterval(()=>void load(),15000);
    return ()=>{controller.abort();window.clearInterval(timer)};
  },[entry.id,entry.project_id,liveOpen,refresh]);
  async function complete(task:ProjectTask){
    if(busyTask!==null)return;
    const completed=task.status!=='done';
    if(!window.confirm((completed?'完成':'重新打开')+'实际项目任务「'+task.title+'」？此操作会修改项目工作台中的原任务。'))return;
    setBusyTask(task.id);setLiveError('');
    try{const r=await fetch('/api/collaboration/tasks/'+task.id+'/completion',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-Workspace-Request':'1'},body:JSON.stringify({expected_version:task.mcp_version,completed})});if(!r.ok)throw Error(r.status===409?'任务已被修改，请刷新后重试。':'更新任务失败。');setRefresh(n=>n+1)}catch(e){setLiveError(e instanceof Error?e.message:'更新任务失败。');setRefresh(n=>n+1)}finally{setBusyTask(null)}
  }
  const host = useRef<HTMLDivElement>(null);
  const span = tasks.length ? (Math.max(...tasks.map(({ end }) => +new Date(end)))
    - Math.min(...tasks.map(({ start }) => +new Date(start)))) / dayMs : 0;
  const view = span > 2600 || (scale === 'Day' && span > 365) ? 'Month' : scale;

  useLayoutEffect(() => {
    const element = host.current;
    if (!element || !tasks.length) return;
    const ids = new Map(tasks.map(({ id }, index) => [id, `task_${index}`]));
    const plot = tasks.map(({ id, name, start, end, progress, dependencies }) => ({
      id: ids.get(id)!, name: escapeText(name), start, end, progress,
      dependencies: dependencies.flatMap((item) => ids.has(item) ? [ids.get(item)!] : []),
    }));
    new TaskTimeline(element, plot, {
      view_mode: view, container_height: Math.min(540, 110 + tasks.length * 56),
      readonly: true, popup: false, today_button: false, view_mode_select: false,
      infinite_padding: false, scroll_to: 'start',
    });
    return () => element.replaceChildren();
  }, [tasks, view]);

  async function importProjectTasks(){
    if(entry.project_id===null)return;
    setError('');
    try{
      const response=await fetch('/api/studio/entries/'+encodeURIComponent(entry.id)+'/project-tasks',{credentials:'same-origin'});
      if(!response.ok)throw Error('任务列表不可用');
      const source=(await response.json()).items as ProjectTask[];
      if(!Array.isArray(source))throw Error('任务数据无效');
      const linked=source.filter(t=>isDate(t.plan_date)||isDate(t.due_date));
      if(!linked.length){setError('关联项目暂无带计划或截止日期的任务。');return;}
      if(!window.confirm('将项目任务的日期和状态复制/刷新到甘特图？不会修改原任务。'))return;
      const next=[...tasks];
      for(const item of linked){
        const idx=next.findIndex(t=>t.source_task_id===item.id),previous=next[idx];
        let start=isDate(item.plan_date)?item.plan_date:item.due_date!,end=isDate(item.due_date)?item.due_date:start;
        if(end<start)end=start;
        if((+new Date(end)-+new Date(start))/dayMs>3650)continue;
        const task:Task={...previous,id:previous?.id??crypto.randomUUID(),name:item.title,start,end,progress:item.status==='done'?100:0,dependencies:previous?.dependencies??[],source_task_id:item.id};
        if(idx>=0)next[idx]=task;else if(next.length<300)next.push(task);
      }
      onChange({tasks:next});
    }catch(e){setError(e instanceof Error?e.message:'无法读取项目任务。')}
  }

  function edit(task?: Task) {
    setError('');
    setDraft(task ? { ...task } : { id: crypto.randomUUID(), name: '', start: today(), end: today(), progress: 0, dependencies: [] });
  }

  function saveTask() {
    if (!draft) return;
    const { id, name, start, end, progress } = draft;
    if (!name.trim() || !isDate(start) || !isDate(end) || start < '1970-01-01' || end > '2100-12-31'
      || start > end || (+new Date(end) - +new Date(start)) / dayMs > 3650 || !(progress >= 0 && progress <= 100)) {
      setError('请检查任务名称、日期范围和完成度。');
      return;
    }
    const next = { ...draft, name: name.trim(), dependencies: draft.dependencies.filter((dep) => tasks.some((item) => item.id === dep)) };
    const updated = tasks.some((item) => item.id === id) ? tasks.map((item) => item.id === id ? next : item) : [...tasks, next];
    if (hasCycle(updated)) {
      setError('任务依赖不能形成循环。');
      return;
    }
    onChange({ tasks: updated });
    setDraft(null);
    setError('');
  }

  function deleteTask(id: string) {
    onChange({ tasks: tasks.filter((task) => task.id !== id).map((task) => ({
      ...task, dependencies: task.dependencies.filter((dep) => dep !== id),
    })) });
    if (draft?.id === id) setDraft(null);
    setError('');
  }

  async function exportGantt(format: 'svg' | 'png') {
    if (!host.current) return;
    try {
      const { blob, width, height } = exportTimeline(host.current);
      downloadBlob(exportName(entry.name, format), format === 'svg' ? blob : await svgToPng(blob, width, height));
    } catch {
      setError('甘特图导出失败。');
    }
  }

  return (
    <>
      <div className="sa-tools">
        <button type="button" disabled={tasks.length >= 300} onClick={() => edit()}>＋ 任务</button>
        <button type="button" disabled={entry.project_id===null} aria-pressed={liveOpen} onClick={()=>setLiveOpen(v=>!v)}>实时项目任务</button>
        <button type="button" disabled={entry.project_id===null} onClick={()=>void importProjectTasks()}>同步项目任务快照</button>
        {Object.entries(viewLabels).map(([mode, label]) => (
          <button type="button" key={mode} aria-pressed={view === mode}
            disabled={(mode === 'Day' && span > 365) || (mode === 'Week' && span > 2600)}
            onClick={() => setScale(mode as View)}>{label}</button>
        ))}
        <button type="button" disabled={!tasks.length} onClick={() => void exportGantt('svg')}>SVG</button>
        <button type="button" disabled={!tasks.length} onClick={() => void exportGantt('png')}>PNG</button>
      </div>
      <div className="sa-scroll sa-content">
        {liveOpen&&entry.project_id!==null&&<section className="sa-form" aria-label="实时项目任务"><strong>关联项目 · 实时任务状态</strong><p>每 15 秒刷新。此区域读取实际项目任务；甘特图导出仍使用已保存的快照。</p><button type="button" onClick={()=>setRefresh(n=>n+1)}>刷新实际任务</button>{liveError&&<p role="alert">{liveError}</p>}<div className="sa-table-scroll"><table className="sa-table"><thead><tr><th>任务</th><th>计划日期</th><th>截止日期</th><th>状态</th><th>操作</th></tr></thead><tbody>{liveTasks.map(task=><tr key={task.id}><td>{task.title}</td><td>{task.plan_date??"—"}</td><td>{task.due_date??"—"}</td><td>{task.status==="done"?"已完成":task.status}</td><td><button type="button" disabled={busyTask!==null} onClick={()=>void complete(task)}>{task.status==="done"?"重新打开":"标记完成"}</button></td></tr>)}</tbody></table></div>{!liveTasks.length&&!liveError&&<p>暂无任务或正在读取。</p>}</section>}
        {draft && <form className="sa-form" onSubmit={(event) => { event.preventDefault(); saveTask(); }}>
          <label className="sa-field">任务名称<input required value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /></label>
          <label className="sa-field">分组<input value={draft.group??""} maxLength={80} onChange={e=>setDraft({...draft,group:e.target.value})}/></label>
          <label className="sa-field"><input type="checkbox" checked={draft.milestone??false} onChange={e=>setDraft({...draft,milestone:e.target.checked,...(e.target.checked?{end:draft.start}:{})})}/>里程碑</label>
          <label className="sa-field">开始日期<input required type="date" min="1970-01-01" max="2100-12-31" value={draft.start}
            onChange={(event) => setDraft({ ...draft, start: event.target.value, ...(draft.milestone?{end:event.target.value}:{}) })} /></label>
          <label className="sa-field">结束日期（含当天）<input disabled={draft.milestone} required type="date" min={draft.start || '1970-01-01'} max="2100-12-31" value={draft.end}
            onChange={(event) => setDraft({ ...draft, end: event.target.value })} /></label>
          <label className="sa-field">完成度（%）<input required type="number" min={0} max={100} step="any"
            value={Number.isFinite(draft.progress) ? draft.progress : ''}
            onChange={(event) => setDraft({ ...draft, progress: event.target.valueAsNumber })} /></label>
          {tasks.some(({ id }) => id !== draft.id) && (
            <label className="sa-field">前置任务
              <select multiple value={draft.dependencies} onChange={(event) =>
                setDraft({ ...draft, dependencies: Array.from(event.target.selectedOptions, ({ value }) => value) })}>
                {tasks.filter(({ id }) => id !== draft.id).map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
              </select>
            </label>
          )}
          <button type="submit">保存任务</button>
          <button type="button" onClick={() => { setDraft(null); setError(''); }}>取消</button>
        </form>}
        {error && <p className="sa-notice" role="alert">{error}</p>}
        <div ref={host} className="sa-gantt" hidden={!tasks.length} onClick={(event) => {
          const bar = event.target instanceof Element && event.target.closest('.bar-wrapper');
          const match = bar && /^task_(\d+)$/.exec(bar.getAttribute('data-id') ?? '');
          if (match && tasks[Number(match[1])]) edit(tasks[Number(match[1])]);
        }} />
        {tasks.length ? (
          <div className="sa-table-scroll"><table className="sa-table">
            <thead><tr><th scope="col">任务</th><th scope="col">起止</th><th scope="col">完成度</th><th scope="col">操作</th></tr></thead>
            <tbody>{tasks.map((task) => (
              <tr key={task.id}>
                <td>{task.milestone?"◆ ":""}{task.name}{task.group&&<small> · {task.group}</small>}{task.source_task_id&&<small> · 项目任务快照</small>}</td><td>{task.start} 至 {task.end}</td><td>{task.progress}%</td>
                <td>
                  <button type="button" aria-label={`编辑 ${task.name}`} onClick={() => edit(task)}>编辑</button>
                  <button type="button" aria-label={`删除 ${task.name}`} onClick={() => deleteTask(task.id)}>删除</button>
                </td>
              </tr>
            ))}</tbody>
          </table></div>
        ) : <p className="sa-empty">添加任务后显示时间轴。</p>}
      </div>
    </>
  );
}
