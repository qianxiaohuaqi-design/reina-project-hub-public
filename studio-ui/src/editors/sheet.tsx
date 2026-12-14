import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createTextColumn, DynamicDataSheetGrid, keyColumn } from 'react-datasheet-grid';
import 'react-datasheet-grid/dist/style.css';
import type { EditorProps } from '../editors';
import { cellCoordinates, columnName, isCell, readSheets, type Cell, type Sheet, type Workbook, type CellStyle } from './workbook';
import { calculateSheet, displayCell, type FormulaResult } from './formulas';

type GridValue = Cell | { raw: Cell|null; result: FormulaResult|null; style?:CellStyle } | null;
type GridRow = Record<string, GridValue>;

function parseCell(input: string): Cell | null {
  if (input === '') return null;
  if (/^true$/i.test(input)) return true;
  if (/^false$/i.test(input)) return false;
  if (/^[+-]?(?:0|[1-9]\d*)(?:\.\d+)?(?:e[+-]?\d+)?$/i.test(input)) {
    const number = Number(input);
    if (Number.isFinite(number) && (!Number.isInteger(number) || Number.isSafeInteger(number))) return number;
  }
  return input;
}

function rawValue(value: GridValue | undefined) {
  return value && typeof value === 'object' ? value.raw : value;
}

const cellEditor = createTextColumn<GridValue>({
  parseUserInput: parseCell,
  parsePastedValue: parseCell,
  formatInputOnFocus: (value) => String(rawValue(value) ?? ''),
  formatBlurredInput: (value) => value && typeof value === 'object' ? displayCell(value.result) : String(value ?? ''),
  formatForCopy: (value) => String(rawValue(value) ?? ''),
});
const GridInput = cellEditor.component!;
cellEditor.component = function FormulaCellInput(props) {
  const cell = props.rowData;
  const computed = cell && typeof cell === 'object' ? cell : null;
  const issue = computed?.result && typeof computed.result === 'object' ? computed.result : null;
  return <div className={`sa-formula-cell${issue ? ' sa-formula-error' : ''}`} style={computed?.style?{backgroundColor:computed.style.fill,color:computed.style.color,fontWeight:computed.style.bold?700:undefined}:undefined} title={issue ? `${issue.code} ${issue.message}` : typeof computed?.raw==='string'?computed.raw:undefined}>
    <GridInput {...props} />
  </div>;
};
const emptyCells: Sheet['cells'] = {};

export default function SheetEditor({ entry, entries, onChange }: EditorProps) {
  const sheets = readSheets(entry.content);
  const [active, setActive] = useState('');
  const [notice,setNotice]=useState("");
  const [styleOpen,setStyleOpen]=useState(false);
  const [address,setAddress]=useState('A1');
  const [bold,setBold]=useState(false);
  const [color,setColor]=useState('#354b65');
  const [fill,setFill]=useState('#e4effc');
  const [viewOpen,setViewOpen]=useState(false);
  const [filter,setFilter]=useState('');
  const [sort,setSort]=useState<'none'|'asc'|'desc'>('none');
  const sheet = sheets.find(({ id }) => id === active) ?? sheets[0];
  const cells = sheet?.cells ?? emptyCells;
  const cellTypes = sheet?.cell_types;
  const cellStyles=sheet?.cell_styles;
  const [extent, setExtent] = useState({ rows: 24, cols: 8 });
  const gridHost = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(320);

  useLayoutEffect(() => {
    const host = gridHost.current;
    if (!host) return;
    const observer = new ResizeObserver(([size]) => setHeight(Math.max(160, Math.floor(size.contentRect.height))));
    observer.observe(host);
    return () => observer.disconnect();
  }, [Boolean(sheet)]);

  const layout = useMemo(() => {
    let rows = 24;
    let cols = 8;
    const sparse = new Map<number, GridRow>();
    const results = calculateSheet({ cells, cell_types: cellTypes });
    for (const key of new Set([...Object.keys(cells),...Object.keys(cellStyles??{})])) {
      const value=cells[key]??null;
      const point = cellCoordinates(key);
      if (!point || (value!==null&&!isCell(value))) continue;
      const { row, col } = point;
      // Keep very distant imported cells in the workbook without allocating a dense grid.
      if (row >= 10000 || col >= 1000) continue;
      rows = Math.max(rows, row + 2);
      cols = Math.max(cols, col + 2);
      const values = sparse.get(row) ?? {};
      const result = results.get(key);
      const style=cellStyles?.[key];
      values[String(col)] = style||result!==undefined ? { raw:value,result:result??value,style } : value;
      sparse.set(row, values);
    }
    return { rows: Math.min(10000, rows), cols: Math.min(1000, cols), sparse };
  }, [cells, cellTypes,cellStyles]);

  const rowCount = Math.max(extent.rows, layout.rows);
  const colCount = Math.max(extent.cols, layout.cols);
  const columns = useMemo(() => Array.from({ length: colCount }, (_, col) => ({
    ...keyColumn<GridRow, string>(String(col), cellEditor),
    title: columnName(col),
    minWidth: 104,
    basis: 112,
  })), [colCount]);
  const data = useMemo(() => Array.from({ length: rowCount }, (_, index) => layout.sparse.get(index) ?? {}), [layout, rowCount]);

  function save(sheets: Sheet[]) {
    onChange({ sheets } satisfies Workbook);
  }

  function addSheet() {
    let suffix = sheets.length + 1;
    while (sheets.some(({ name }) => name === `工作表 ${suffix}`)) suffix++;
    const next = { id: crypto.randomUUID(), name: `工作表 ${suffix}`, cells: {} };
    save([...sheets, next]);
    setActive(next.id);
  }

  function isLinked(){return entries.some(item=>item.kind==="chart"&&item.content?.source?.file_id===entry.id&&item.content?.source?.sheet_id===sheet?.id&&!item.deleted_at)}
  function duplicateSheet(){if(!sheet||sheets.length>=20)return;let i=1,name="";do{name=sheet.name.slice(0,22)+` 副本${i++}`}while(sheets.some(s=>s.name.toLowerCase()===name.toLowerCase()));const copy={...sheet,id:crypto.randomUUID(),name,cells:{...sheet.cells},cell_types:{...sheet.cell_types},cell_styles:{...sheet.cell_styles}};save([...sheets,copy]);setActive(copy.id)}
  function deleteSheet(){if(!sheet||sheets.length<=1)return;if(isLinked()){setNotice("请先解除关联图表，再删除工作表。");return;}if(!window.confirm(`删除工作表 ${sheet.name}？可通过文件历史恢复。`))return;const next=sheets.filter(s=>s.id!==sheet.id);save(next);setActive(next[0].id)}
  function shift(axis:"row"|"col",insert:boolean){if(!sheet)return;setNotice("");if(Object.keys(sheet.cell_styles??{}).length||isLinked()||sheets.some(s=>Object.entries(s.cells).some(([k,v])=>typeof v==="string"&&v.startsWith("=")&&s.cell_types?.[k]!=="text"))){setNotice("包含格式、公式或关联图表时，暂不支持结构性插入/删除，以免破坏引用。");return;}const raw=window.prompt(`${insert?"插入":"删除"}${axis==="row"?"行":"列"}：输入从 1 开始的序号`);if(raw===null)return;const at=Number(raw)-1;if(!Number.isInteger(at)||at<0||at>=(axis==="row"?10000:1000)){setNotice("请输入有效序号。");return;}if(!insert&&!window.confirm("删除该行/列及其数据？"))return;const next:Sheet["cells"]={},types:NonNullable<Sheet["cell_types"]>={};for(const [key,value] of Object.entries(sheet.cells)){const p=cellCoordinates(key);if(!p)continue;if(!insert&&p[axis]===at)continue;const pos=p[axis]+(p[axis]>=at?(insert?1:-1):0);if(pos>=(axis==="row"?10000:1000)){setNotice("移动会超出工作表范围。");return;}const k=axis==="row"?`${pos},${p.col}`:`${p.row},${pos}`;next[k]=value;const t=sheet.cell_types?.[key];if(t)types[k]=t;}updateSheet({cells:next,cell_types:types});}
  function styleCell(clear=false){
    if(!sheet)return;const match=/^([A-Z]{1,3})([1-9][0-9]{0,4})$/i.exec(address.trim());
    if(!match){setNotice('请输入 A1 形式的单元格地址。');return;}
    const col=Array.from(match[1].toUpperCase()).reduce((n,c)=>n*26+c.charCodeAt(0)-64,0)-1,row=Number(match[2])-1;
    if(col>=1000||row>=10000){setNotice('超出单元格范围。');return;}
    const key=row+','+col,styles={...sheet.cell_styles};
    if(clear)delete styles[key];else styles[key]={bold,color,fill};
    updateSheet({cell_styles:styles});setNotice('单元格格式已保存。');
  }
  const previewRows=useMemo(()=>{
    if(!viewOpen)return [];
    const grouped=new Map<number,string[]>();
    const calculated=calculateSheet({cells,cell_types:cellTypes});
    for(const [key,value] of Object.entries(cells)){
      const pos=cellCoordinates(key);if(!pos||pos.col>=12)continue;
      const row=grouped.get(pos.row)??[];
      row[pos.col]=displayCell(calculated.get(key)??value);grouped.set(pos.row,row);
    }
    let rows=[...grouped.entries()].filter(([,values])=>!filter||values.some(v=>v?.toLocaleLowerCase().includes(filter.toLocaleLowerCase())));
    if(sort!=='none')rows.sort((a,b)=>(a[1][0]??'').localeCompare(b[1][0]??'',undefined,{numeric:true})*(sort==='asc'?1:-1));
    else rows.sort((a,b)=>a[0]-b[0]);
    return rows.slice(0,200);
  },[viewOpen,cells,cellTypes,filter,sort]);
  function updateSheet(update: Partial<Sheet>) {
    if (sheet) save(sheets.map((item) => item.id === sheet.id ? { ...item, ...update } : item));
  }

  return (
    <>
      <div className="sa-tools">
        {sheets.map((item) => (
          <button type="button" key={item.id} aria-pressed={item.id === sheet?.id} onClick={() => setActive(item.id)}>{item.name}</button>
        ))}
        <button type="button" disabled={sheets.length >= 20} onClick={addSheet}>＋ 工作表</button>
        {sheet && <>
          <button type="button" onClick={() => {
            const name = window.prompt('工作表名称', sheet.name)?.trim();
            if (name && name !== sheet.name && name.length <= 31 && !/[\\/:?*\[\]]/.test(name)
              && !sheets.some((item) => item.id !== sheet.id && item.name.toLowerCase() === name.toLowerCase())) updateSheet({ name });
          }}>重命名</button>
          <button type="button" disabled={sheets.length>=20} onClick={duplicateSheet}>复制工作表</button>
          <button type="button" disabled={sheets.length<=1} onClick={deleteSheet}>删除工作表</button>
          <button type="button" aria-pressed={styleOpen} onClick={()=>setStyleOpen(v=>!v)}>单元格格式</button>
          <button type="button" aria-pressed={viewOpen} onClick={()=>setViewOpen(v=>!v)}>筛选与排序视图</button>
          <button type="button" onClick={()=>shift("row",true)}>插入行</button><button type="button" onClick={()=>shift("row",false)}>删除行</button><button type="button" onClick={()=>shift("col",true)}>插入列</button><button type="button" onClick={()=>shift("col",false)}>删除列</button>
          <button type="button" disabled={rowCount >= 10000} onClick={() => setExtent({ ...extent, rows: Math.min(10000, rowCount + 24) })}>增加行</button>
          <button type="button" disabled={colCount >= 1000} onClick={() => setExtent({ ...extent, cols: Math.min(1000, colCount + 4) })}>增加列</button>
        </>}
      </div>
      {styleOpen&&<div className="sa-inspector"><label>单元格 <input value={address} onChange={e=>setAddress(e.target.value)} placeholder="A1"/></label><label><input type="checkbox" checked={bold} onChange={e=>setBold(e.target.checked)}/>粗体</label><label>文字色 <input type="color" value={color} onChange={e=>setColor(e.target.value)}/></label><label>填充色 <input type="color" value={fill} onChange={e=>setFill(e.target.value)}/></label><button type="button" className="sa-action" onClick={()=>styleCell()}>应用格式</button><button type="button" className="sa-action" onClick={()=>styleCell(true)}>清除格式</button></div>}
      {viewOpen&&<div className="sa-sheet-view"><div className="sa-inspector"><label>筛选文本 <input value={filter} onChange={e=>setFilter(e.target.value)}/></label><label>按 A 列排序 <select value={sort} onChange={e=>setSort(e.target.value as typeof sort)}><option value="none">原顺序</option><option value="asc">升序</option><option value="desc">降序</option></select></label><span>只读视图，不改变公式及原表顺序（前 12 列、最多 200 行）</span></div><table className="sa-table"><thead><tr><th>原行</th>{Array.from({length:12},(_,i)=><th key={i}>{columnName(i)}</th>)}</tr></thead><tbody>{previewRows.map(([index,row])=><tr key={index}><td>{index+1}</td>{Array.from({length:12},(_,i)=><td key={i}>{row[i]??""}</td>)}</tr>)}</tbody></table></div>}
      {notice&&<p role="status" className="sa-sheet-status">{notice}</p>}
      {sheet ? (
        <div className="sa-grid" ref={gridHost}>
          <DynamicDataSheetGrid<GridRow>
            key={sheet.id}
            value={data}
            columns={columns}
            height={height}
            lockRows
            onChange={(rows, operations) => {
              const next = { ...cells };
              const nextTypes = { ...cellTypes };
              let changed = false;
              for (const { type, fromRowIndex, toRowIndex } of operations) {
                if (type !== 'UPDATE') continue;
                for (let row = fromRowIndex; row < toRowIndex; row++) {
                  for (const col of new Set([...Object.keys(data[row] ?? {}), ...Object.keys(rows[row] ?? {})])) {
                    const key = `${row},${col}`;
                    const value = rawValue(rows[row]?.[col]);
                    if (isCell(value)) {
                      if (next[key] !== value) { next[key] = value; delete nextTypes[key]; changed = true; }
                    } else if (Object.hasOwn(next, key)) {
                      delete next[key];
                      delete nextTypes[key];
                      changed = true;
                    }
                  }
                }
              }
              if (changed) updateSheet({ cells: next, cell_types: Object.keys(nextTypes).length ? nextTypes : undefined });
            }}
          />
        </div>
      ) : <p className="sa-empty">新建工作表后即可编辑单元格。</p>}
    </>
  );
}
