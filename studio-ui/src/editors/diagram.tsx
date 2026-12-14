import { useLayoutEffect, useRef, useState } from 'react';
import {
  addEdge, Background, Controls, Handle,
  MarkerType, Position, ReactFlow, ReactFlowProvider, ViewportPortal, useReactFlow,
  type Connection, type Edge, type Node, type NodeProps,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import type { EditorProps } from '../editors';
import { downloadBlob, exportName } from './download';

type Shape = 'process' | 'decision' | 'terminator';
type DiagramNode = Node<{ label: string; shape?: Shape; collapsed?: boolean; note?: string; color?: string; group?: string; width?:number; height?:number; fontSize?:number; file_id?:string }, 'studio'>;
type Graph = { nodes: DiagramNode[]; edges: Edge[] };

function StudioNode({ data }: NodeProps<DiagramNode>) {
  return (
    <div className="sa-node" data-shape={data.shape ?? 'process'} style={{backgroundColor:data.color,width:data.width,minHeight:data.height,fontSize:data.fontSize}}>
      <Handle type="target" position={Position.Left} />
      {data.group&&<small className="sa-node-group">{data.group}</small>}
      <span>{data.label}</span>
      {data.note && <small className="sa-node-note">{data.note}</small>}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

const nodeTypes = { studio: StudioNode };

function cleanGraph(content: unknown): Graph {
  const raw = content as { nodes?: unknown[]; edges?: unknown[] } | null;
  const nodes: DiagramNode[] = [];
  const ids = new Set<string>();
  for (const item of Array.isArray(raw?.nodes) ? raw.nodes : []) {
    const node = item as Partial<DiagramNode> & { x?: number; y?: number; label?: string; text?: string };
    if (typeof node?.id !== 'string' || ids.has(node.id)) continue;
    ids.add(node.id);
    const { x = 0, y = 0 } = node.position ?? node;
    const label = node.data?.label ?? node.label ?? node.text;
    const shape = node.data?.shape;
    nodes.push({
      id: node.id, type: 'studio',
      position: { x: Number.isFinite(x) ? x : 0, y: Number.isFinite(y) ? y : 0 },
      data: {
        label: typeof label === 'string' ? label : '节点',
        ...(shape === 'process' || shape === 'decision' || shape === 'terminator' ? { shape } : {}),
        ...(typeof node.data?.note === 'string' ? {note:node.data.note} : {}),
        ...(typeof node.data?.color === 'string' && /^#[0-9a-f]{6}$/i.test(node.data.color) ? {color:node.data.color}:{}),
        ...(typeof node.data?.group==='string'?{group:node.data.group}:{}),
        ...(typeof node.data?.file_id==='string'?{file_id:node.data.file_id}:{}),
        ...(typeof node.data?.width==='number'&&Number.isFinite(node.data.width)?{width:Math.max(90,Math.min(360,node.data.width))}:{}),
        ...(typeof node.data?.height==='number'&&Number.isFinite(node.data.height)?{height:Math.max(40,Math.min(200,node.data.height))}:{}),
        ...(typeof node.data?.fontSize==='number'&&Number.isFinite(node.data.fontSize)?{fontSize:Math.max(10,Math.min(28,node.data.fontSize))}:{})
      },
    });
  }
  const edges: Edge[] = [];
  const edgeIds = new Set<string>();
  for (const [index,item] of (Array.isArray(raw?.edges) ? raw.edges : []).entries()) {
    const edge = item as Partial<Edge>;
    if (!edge || typeof edge.source !== 'string' || typeof edge.target !== 'string'
      || !ids.has(edge.source) || !ids.has(edge.target)) continue;
    let id=typeof edge.id==='string'&&edge.id&&!edgeIds.has(edge.id)?edge.id:'legacy-edge-'+index;
    while(edgeIds.has(id))id+='-';
    edgeIds.add(id);
    edges.push({
      id, source: edge.source, target: edge.target,
      ...(typeof edge.label === 'string' ? { label: edge.label } : {}),
      ...(edge.type === 'straight' || edge.type === 'smoothstep' || edge.type === 'default' ? {type:edge.type}:{}),
      ...(edge.data?.direction === 'none' || edge.data?.direction === 'both' || edge.data?.direction === 'forward' || edge.data?.dashed === true ? {data:{...(edge.data?.direction === 'none' || edge.data?.direction === 'both' || edge.data?.direction === 'forward' ? {direction:edge.data.direction}:{}),...(edge.data?.dashed === true ? {dashed:true}:{})}}:{}),
    });
  }
  return { nodes, edges };
}

// Bounded breadth-first placement: cycles, isolated components and shared children are valid.
function layoutTree(graph: Graph): Graph {
  const ids = new Set(graph.nodes.map(n => n.id));
  const children = new Map<string, string[]>();
  const incoming = new Set<string>();
  for (const {source,target} of graph.edges) {
    if (!ids.has(source)||!ids.has(target)) continue;
    children.set(source,[...(children.get(source)??[]),target]); incoming.add(target);
  }
  const depth=new Map<string,number>();
  const roots=[...graph.nodes.filter(n=>!incoming.has(n.id)),...graph.nodes];
  for(const root of roots){
    if(depth.has(root.id))continue;
    const queue=[root.id];depth.set(root.id,0);
    for(let i=0;i<queue.length;i++)for(const target of children.get(queue[i])??[]){
      if(depth.has(target))continue;depth.set(target,depth.get(queue[i])!+1);queue.push(target);
    }
  }
  const rows=new Map<number,number>();
  const xStep=Math.max(224,...graph.nodes.map(n=>(n.data.width??140)+80));
  const yStep=Math.max(110,...graph.nodes.map(n=>(n.data.height??80)+60));
  return {...graph,nodes:graph.nodes.map(node=>{
    const col=depth.get(node.id)??0,row=rows.get(col)??0;rows.set(col,row+1);
    return {...node,position:{x:col*xStep,y:row*yStep}};
  })};
}

function Diagram({ entry, entries, onChange, onOpenEntry }: EditorProps) {
  // Both legacy formats use the same unrestricted graph editor. Keep their stored kind for compatibility.
  const [graph, setGraph] = useState(() => cleanGraph(entry.content));
  const live = useRef(graph);
  const [nodes, setNodes] = useState(graph.nodes);
  const [edges, setEdges] = useState(graph.edges);
  const history = useRef<{past:Graph[];future:Graph[]}>({past:[],future:[]});
  const clipboard=useRef<Graph|null>(null);
  const [connectTarget,setConnectTarget]=useState('');
  const [layout,setLayout]=useState<'hierarchy'|'grid'>('hierarchy');
  const [template,setTemplate]=useState('mind');
  const [error, setError] = useState('');
  const [exporting, setExporting] = useState(false);
  const surface = useRef<HTMLDivElement>(null);
  const flow = useReactFlow<DiagramNode, Edge>();

  useLayoutEffect(() => {
    const next = cleanGraph(entry.content);
    if (JSON.stringify(live.current) === JSON.stringify(next)) return;
    history.current={past:[],future:[]};
    live.current = next;
    setGraph(next);
    setNodes(next.nodes);
    setEdges(next.edges);
  }, [entry.content]);

  function commit(next: Graph, record = true) {
    next=cleanGraph(next);
    if(JSON.stringify(next)===JSON.stringify(live.current))return;
    if(record){history.current.past=[...history.current.past.slice(-39),live.current];history.current.future=[];}
    live.current = next;
    setGraph(next);
    setNodes((current) => {
      const existing = new Map(current.map((node) => [node.id, node]));
      return next.nodes.map((node) => ({ ...existing.get(node.id), ...node }));
    });
    setEdges((current) => {
      const existing = new Map(current.map((edge) => [edge.id, edge]));
      return next.edges.map((edge) => ({ ...existing.get(edge.id), ...edge }));
    });
    setError('');
    onChange(next);
  }

  function undo(){const last=history.current.past.pop();if(last){history.current.future.push(live.current);commit(last,false)}}
  function redo(){const next=history.current.future.pop();if(next){history.current.past.push(live.current);commit(next,false)}}

  const selected = nodes.find(node=>node.selected);
  const selectedEdge = edges.find(edge=>edge.selected);
  const selectedCount=nodes.filter(node=>node.selected).length;
  const referenced=entries.filter(e=>entry.references.includes(e.id)&&!e.deleted_at&&e.kind!=='folder');
  const linked=referenced.find(e=>e.id===selected?.data.file_id);
  function connect(source:string,target:string){
    const current=live.current;
    if(!canConnect({source,target})||current.edges.length>=1200)return;
    const nextEdges=addEdge({source,target,id:crypto.randomUUID()},current.edges);
    if(nextEdges!==current.edges)commit({...current,edges:nextEdges});
  }
  function patchEdge(id:string,patch:Partial<Edge>){
    const current=live.current;commit({...current,edges:current.edges.map(e=>e.id===id?{...e,...patch}:e)});
  }
  function copySelected(){
    const ids=new Set(nodes.filter(n=>n.selected).map(n=>n.id));const current=live.current;
    clipboard.current={nodes:current.nodes.filter(n=>ids.has(n.id)),edges:current.edges.filter(e=>ids.has(e.source)&&ids.has(e.target))};
    setError('已复制所选节点及内部连线。');
  }
  function pasteSelected(){
    if(!clipboard.current)return;const current=live.current,copy=clipboard.current;
    if(current.nodes.length+copy.nodes.length>600||current.edges.length+copy.edges.length>1200){setError('超出画布容量。');return;}
    const ids=new Map<string,string>(copy.nodes.map(n=>[n.id,crypto.randomUUID()]));
    commit({nodes:[...current.nodes,...copy.nodes.map(n=>({...n,id:ids.get(n.id)!,position:{x:n.position.x+36,y:n.position.y+36}}))],edges:[...current.edges,...copy.edges.map(e=>({...e,id:crypto.randomUUID(),source:ids.get(e.source)!,target:ids.get(e.target)!}))]});
    setNodes(previous=>previous.map(n=>({...n,selected:[...ids.values()].includes(n.id)})));
  }
  function align(axis:'x'|'y'){
    const ids=new Set(nodes.filter(n=>n.selected).map(n=>n.id));const current=live.current;
    const coord=Math.min(...current.nodes.filter(n=>ids.has(n.id)).map(n=>n.position[axis]));
    commit({...current,nodes:current.nodes.map(n=>ids.has(n.id)?{...n,position:{...n.position,[axis]:coord}}:n)});
  }

  function addTemplate(){
    if(live.current.nodes.length)return;
    const labels=template==='mind'?['中心主题','分支一','分支二']:template==='flow'?['开始','处理','结束']:['对象 A','对象 B','共同目标'];
    const ids=labels.map(()=>crypto.randomUUID());
    const draft:Graph={nodes:labels.map((label,i)=>({id:ids[i],type:'studio',position:{x:i*224,y:0},data:{label,shape:template==='flow'&&i!==1?'terminator':'process'}})),
      edges:(template==='mind'?[[0,1],[0,2]]:template==='flow'?[[0,1],[1,2]]:[[0,2],[1,2]]).map(([source,target])=>({id:crypto.randomUUID(),source:ids[source],target:ids[target],...(template==='mind'?{data:{direction:'none'}}:{})}))};
    commit(layoutTree(draft));requestAnimationFrame(()=>void flow.fitView({padding:.2}));
  }
  function groupSelected(){
    const ids=new Set(nodes.filter(n=>n.selected).map(n=>n.id));
    if(!ids.size)return;const name=window.prompt('分组名称（留空取消分组）');
    if(name===null)return;const current=live.current;
    commit({...current,nodes:current.nodes.map(n=>ids.has(n.id)?{...n,data:{...n.data,group:name.slice(0,80)}}:n)});
  }
  function selectGroup(){
    const name=selected?.data.group;if(!name)return;
    setNodes(current=>current.map(n=>({...n,selected:n.data.group===name})));
    setEdges(current=>current.map(e=>({...e,selected:false})));
  }
  const groupRects=Array.from(new Set(nodes.map(n=>n.data.group).filter(Boolean))).map(name=>{
    const members=nodes.filter(n=>n.data.group===name);
    const left=Math.min(...members.map(n=>n.position.x))-20;
    const top=Math.min(...members.map(n=>n.position.y))-34;
    const right=Math.max(...members.map(n=>n.position.x+(n.measured?.width??n.data.width??140)))+20;
    const bottom=Math.max(...members.map(n=>n.position.y+(n.measured?.height??n.data.height??50)))+20;
    return {name,left,top,width:right-left,height:bottom-top};
  });
  function addNode(shape?: Shape, child = false) {
    const current = live.current;
    const parent = child ? selected : null;
    if(current.nodes.length>=600 || (parent&&current.edges.length>=1200)){setError('超出画布容量。');return;}
    const position=parent?{x:parent.position.x+224,y:parent.position.y}:{x:(current.nodes.length%3)*190,y:Math.floor(current.nodes.length/3)*84};
    while(current.nodes.some(n=>Math.abs(n.position.x-position.x)<140&&Math.abs(n.position.y-position.y)<68))position.y+=90;
    const id = crypto.randomUUID();
    const node: DiagramNode = {
      id, type: 'studio',
      position,
      data: { label: parent ? '新分支' : '新节点', ...(shape ? { shape } : {}) },
    };
    const nextNodes = [...current.nodes, node];
    const next = {
      nodes: nextNodes,
      edges: parent ? [...current.edges, { id: crypto.randomUUID(), source: parent.id, target: id }] : current.edges,
    };
    commit(next);
    setNodes((previous) => previous.map((item) => ({ ...item, selected: item.id === id })));
  }

  function updateNode(id: string, data: Partial<DiagramNode['data']>) {
    const current = live.current;
    commit({ ...current, nodes: current.nodes.map((node) => node.id === id ? { ...node, data: { ...node.data, ...data } } : node) });
  }

  function remove(nodeIds: string[], edgeIds: string[]) {
    const current = live.current;
    const removed = new Set(nodeIds);
    const removedEdges = new Set(edgeIds);
    commit({
      nodes: current.nodes.filter(({ id }) => !removed.has(id)),
      edges: current.edges.filter(({ id, source, target }) => !removedEdges.has(id) && !removed.has(source) && !removed.has(target)),
    });
  }

  function canConnect({ source, target }: Pick<Connection, 'source' | 'target'>) {
    return !!source && !!target && source !== target;
  }

  async function exportDiagram(format: 'svg' | 'png') {
    const viewport = surface.current?.querySelector<HTMLElement>('.react-flow__viewport');
    const visible = nodes;
    if (!viewport || !visible.length) return;
    setExporting(true);
    setError('');
    try {
      const bounds = flow.getNodesBounds(visible.map(({ id }) => id));
      for(const group of groupRects){const right=Math.max(bounds.x+bounds.width,group.left+group.width),bottom=Math.max(bounds.y+bounds.height,group.top+group.height);bounds.x=Math.min(bounds.x,group.left);bounds.y=Math.min(bounds.y,group.top);bounds.width=right-bounds.x;bounds.height=bottom-bounds.y;}
      const scale = Math.min(1, 1800 / Math.max(bounds.width + 64, bounds.height + 64));
      const width = Math.ceil((bounds.width + 64) * scale);
      const height = Math.ceil((bounds.height + 64) * scale);
      const { toBlob, toSvg } = await import('html-to-image');
      const options = {
        width, height, pixelRatio: 2, skipFonts: true, backgroundColor: '#fff',
        style: { transform: `translate(${(32 - bounds.x) * scale}px, ${(32 - bounds.y) * scale}px) scale(${scale})` },
        filter: (node: HTMLElement) => !(node instanceof Element) || !node.classList.contains('react-flow__handle'),
      };
      const file = format === 'svg'
        ? new Blob([decodeURIComponent((await toSvg(viewport, options)).split(',', 2)[1])], { type: 'image/svg+xml;charset=utf-8' })
        : await toBlob(viewport, options);
      if (!file) throw new Error('Empty export');
      downloadBlob(exportName(entry.name, format), file);
    } catch {
      setError(`无法导出 ${format.toUpperCase()}。`);
    } finally {
      setExporting(false);
    }
  }

  return (
    <>
      <div className="sa-tools">
        <button type="button" onClick={() => addNode('process')}>＋ 节点</button>
        <button type="button" disabled={!selected} onClick={() => addNode('process',true)}>＋ 子主题</button>
        <button type="button" onClick={() => addNode('decision')}>＋ 判断</button>
        <button type="button" onClick={() => addNode('terminator')}>＋ 起止</button>
        <label className="sa-layout-select">布局 <select value={layout} onChange={e=>setLayout(e.target.value as typeof layout)}><option value="hierarchy">层级</option><option value="grid">网格</option></select></label>
        <button type="button" disabled={!nodes.length} onClick={() => {
          const current=live.current;commit(layout==="hierarchy"?layoutTree(current):{...current,nodes:current.nodes.map((n,i)=>({...n,position:{x:(i%4)*260,y:Math.floor(i/4)*150}}))});requestAnimationFrame(()=>void flow.fitView({padding:0.2}));
        }}>自动布局</button>
        <button type="button" disabled={!selectedCount} onClick={groupSelected}>分组</button>
        <button type="button" disabled={!selected?.data.group} onClick={selectGroup}>选中同组</button>
        <button type="button" disabled={!selectedCount} onClick={copySelected}>复制节点</button>
        <button type="button" disabled={!clipboard.current?.nodes.length} onClick={pasteSelected}>粘贴节点</button>
        <button type="button" disabled={selectedCount<2} onClick={()=>align('x')}>左对齐</button>
        <button type="button" disabled={selectedCount<2} onClick={()=>align('y')}>顶对齐</button>
        <button type="button" disabled={!history.current.past.length} onClick={undo}>撤销</button>
        <button type="button" disabled={!history.current.future.length} onClick={redo}>重做</button>
        <button type="button" disabled={!selected && !selectedEdge} onClick={() => selected
          ? remove(nodes.filter(n=>n.selected).map(n=>n.id), []) : selectedEdge && remove([], edges.filter(e=>e.selected).map(e=>e.id))}>删除</button>
        <button type="button" disabled={!nodes.length || exporting} onClick={() => void exportDiagram('svg')}>SVG</button>
        <button type="button" disabled={!nodes.length || exporting} onClick={() => void exportDiagram('png')}>PNG</button>
      </div>
      {!nodes.length&&<div className="sa-inspector"><label>初始模板 <select value={template} onChange={e=>setTemplate(e.target.value)}><option value="mind">思维导图</option><option value="flow">流程图</option><option value="relation">关系图</option></select></label><button type="button" className="sa-action" onClick={addTemplate}>应用模板</button></div>}
      {selected ? (
        <div className="sa-inspector"><label>节点名称 <input value={selected.data.label} onChange={(event) => updateNode(selected.id, { label: event.target.value })} /></label><label>形状 <select value={selected.data.shape ?? 'process'} onChange={event=>updateNode(selected.id,{shape:event.target.value as Shape})}><option value="process">矩形</option><option value="decision">判断</option><option value="terminator">起止</option></select></label><label>颜色 <input type="color" value={selected.data.color??"#e7f0fc"} onChange={event=>updateNode(selected.id,{color:event.target.value})}/></label><label>备注 <input value={selected.data.note??""} onChange={event=>updateNode(selected.id,{note:event.target.value})}/></label><label>宽度 <input type="number" min={90} max={360} value={selected.data.width??140} onChange={e=>{const v=e.target.valueAsNumber;if(Number.isFinite(v)&&v>=90&&v<=360)updateNode(selected.id,{width:v})}}/></label><label>字号 <input type="number" min={10} max={28} value={selected.data.fontSize??13} onChange={e=>{const v=e.target.valueAsNumber;if(Number.isFinite(v)&&v>=10&&v<=28)updateNode(selected.id,{fontSize:v})}}/></label><label>关联文件 <select value={selected.data.file_id??""} onChange={e=>updateNode(selected.id,{file_id:e.target.value||undefined})}><option value="">无</option>{referenced.map(file=><option key={file.id} value={file.id}>{file.name}</option>)}{selected.data.file_id&&!linked&&<option value={selected.data.file_id}>引用暂不可用</option>}</select></label>{linked&&onOpenEntry&&<button type="button" className="sa-action" onClick={()=>onOpenEntry(linked)}>打开关联文件</button>}<label>连接到 <select value={connectTarget} onChange={event=>setConnectTarget(event.target.value)}><option value="">选择节点</option>{nodes.filter(n=>n.id!==selected.id).map(n=><option key={n.id} value={n.id}>{n.data.label}</option>)}</select></label><button type="button" className="sa-action" disabled={!connectTarget||connectTarget===selected.id||!nodes.some(n=>n.id===connectTarget)} onClick={()=>{connect(selected.id,connectTarget);setConnectTarget("")}}>添加连线</button></div>
      ) : selectedEdge ? (
        <div className="sa-inspector">
          <label>连线标签 <input value={typeof selectedEdge.label==='string'?selectedEdge.label:''} onChange={event=>patchEdge(selectedEdge.id,{label:event.target.value})}/></label>
          <label>线型 <select value={selectedEdge.type??'default'} onChange={event=>patchEdge(selectedEdge.id,{type:event.target.value})}><option value="default">曲线</option><option value="straight">直线</option><option value="smoothstep">折线</option></select></label>
          <label>箭头 <select value={String(selectedEdge.data?.direction??'forward')} onChange={event=>patchEdge(selectedEdge.id,{data:{...selectedEdge.data,direction:event.target.value}})}><option value="forward">单向</option><option value="both">双向</option><option value="none">无</option></select></label>
          <label><input type="checkbox" checked={selectedEdge.data?.dashed===true} onChange={event=>patchEdge(selectedEdge.id,{data:{...selectedEdge.data,dashed:event.target.checked}})}/> 虚线</label>
        </div>
      ) : null}
      {error && <p role="alert" className="sa-notice">{error}</p>}
      <div className="sa-canvas" ref={surface}>
        <ReactFlow<DiagramNode, Edge>
          nodes={nodes}
          edges={edges.map(edge=>({...edge,markerEnd:edge.data?.direction==='none'?undefined:{type:MarkerType.ArrowClosed,color:'#789dc5'},markerStart:edge.data?.direction==='both'?{type:MarkerType.ArrowClosed,color:'#789dc5'}:undefined,style:edge.data?.dashed===true?{strokeDasharray:'5 4'}:undefined}))}
          nodeTypes={nodeTypes}
          fitView
          proOptions={{ hideAttribution: true }}
          onNodesChange={(changes) => {
            setNodes((previous) => changes.applyTo(previous));
            const positions = new Map(changes.getByType('position').flatMap((change) => change.position && !change.dragging
              ? [[change.id, change.position] as const] : []));
            if (positions.size) {
              const current = live.current;
              commit({ ...current, nodes: current.nodes.map((node) => positions.has(node.id)
                ? { ...node, position: positions.get(node.id)! } : node) });
            }
          }}
          onEdgesChange={(changes) => setEdges((previous) => changes.applyTo(previous))}
          onBeforeDelete={async ({ nodes: removedNodes, edges: removedEdges }) => {
            remove(removedNodes.map(({ id }) => id), removedEdges.map(({ id }) => id));
            return false;
          }}
          isValidConnection={canConnect}
          onConnect={(connection) => {
            if (!canConnect(connection)) return;
            if(connection.source&&connection.target)connect(connection.source,connection.target);
          }}
        >
          <ViewportPortal>{groupRects.map(group=><div key={group.name} className="sa-graph-group" style={{left:group.left,top:group.top,width:group.width,height:group.height}}><span>{group.name}</span></div>)}</ViewportPortal>
          <Background gap={20} color="#dbe7f3" />
          <Controls showInteractive={false} />
        </ReactFlow>
        {!nodes.length && <p className="sa-canvas-empty">添加独立节点或子主题，拖动连接点建立任意多对多关系。</p>}
      </div>
    </>
  );
}

export default function DiagramEditor(props: EditorProps) {
  return <ReactFlowProvider><Diagram {...props} /></ReactFlowProvider>;
}
