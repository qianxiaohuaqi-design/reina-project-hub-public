import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { init, use, type EChartsType } from 'echarts/core';
import { BarChart, LineChart, PieChart, RadarChart, ScatterChart } from 'echarts/charts';
import { GridComponent, RadarComponent, TitleComponent, TooltipComponent, LegendComponent } from 'echarts/components';
import { SVGRenderer } from 'echarts/renderers';
import type { EChartsOption } from 'echarts';
import type { EditorProps } from '../editors';
import { downloadBlob, exportName, svgToPng } from './download';
import { cellCoordinates, columnName, readSheets, type Sheet } from './workbook';
import { calculateSheet, displayCell, type FormulaIssue } from './formulas';

use([BarChart, LineChart, PieChart, RadarChart, ScatterChart, GridComponent, RadarComponent, TitleComponent, TooltipComponent, LegendComponent, SVGRenderer]);

const labels = { bar: '柱状', line: '折线', pie: '环形', radar: '雷达', area:'面积', scatter:'散点', combo:'组合' } as const;
type ChartType = keyof typeof labels;
type Row = [string, number, ...number[]];
type Source = { file_id: string; sheet_id: string; range?: string };
type ChartSettings={xTitle?:string;yTitle?:string;legend?:boolean;grid?:boolean;colors?:string[];numericX?:boolean};
type Chart = { type: ChartType; title: string; rows: Row[]; series_names?: string[]; settings?:ChartSettings; source?: Source };
type ChartIssue = FormulaIssue & { address: string };

function readChart(content: unknown): Chart {
  const data = content as Partial<Chart> | null;
  return {
    type: data?.type && Object.hasOwn(labels, data.type) ? data.type : 'bar',
    title: typeof data?.title === 'string' ? data.title : '',
    rows: Array.isArray(data?.rows) ? data.rows.filter((row) => Array.isArray(row)
      && typeof row[0] === 'string' && row.length >= 2
      && row.slice(1).every((value) => typeof value === 'number' && Number.isFinite(value))) : [],
    ...(data?.source ? { source: data.source } : {}),
    ...(data?.settings?{settings:data.settings}:{}),
    ...(Array.isArray(data?.series_names)?{series_names:data.series_names.slice(0,12).filter(n=>typeof n==="string")}:{})
  };
}

function parseRange(range?: string) {
  if (!range) return { labelCol: 0, valueCol: 1, start: 0, end: Infinity };
  const match = /^([A-Z]{1,3})([1-9]\d{0,4}):([A-Z]{1,3})([1-9]\d{0,4})$/i.exec(range.trim());
  if (!match) return null;
  const toColumn = (s: string) => Array.from(s.toUpperCase()).reduce((acc, char) => acc * 26 + char.charCodeAt(0) - 64, 0) - 1;
  const labelCol = toColumn(match[1]);
  const valueCol = toColumn(match[3]);
  const start = Number(match[2]) - 1;
  const end = Number(match[4]) - 1;
  if (labelCol >= valueCol || valueCol-labelCol>12 || start > end || end >= 10000 || valueCol >= 1000) return null;
  return { labelCol, valueCol, start, end };
}

function linkedRows(sheet: Sheet, range: NonNullable<ReturnType<typeof parseRange>>) {
  const { labelCol, valueCol, start, end } = range;
  const sourceRows = new Set<number>();
  for (const key of Object.keys(sheet.cells)) {
    const cell = cellCoordinates(key);
    if (cell && (cell.col >= labelCol && cell.col <= valueCol) && cell.row >= start && cell.row <= end) sourceRows.add(cell.row);
  }
  const computed = calculateSheet(sheet);
  const rows: Row[] = [];
  const issues: ChartIssue[] = [];
  for (const row of [...sourceRows].sort((a, b) => a - b)) {
    const labelKey = `${row},${labelCol}`;
    const labelFormula=computed.get(labelKey);
    if(typeof labelFormula==='object'){issues.push({...labelFormula,address:columnName(labelCol)+(row+1)});continue;}
    const values:number[]=[];let valid=true;
    for(let col=labelCol+1;col<=valueCol;col++){
      const key= row+','+col, formula=computed.get(key), address=columnName(col)+(row+1), raw=sheet.cells[key];
      if(typeof formula==='object'){issues.push({...formula,address});valid=false;break;}
      const value=formula!==undefined?formula:typeof raw==='string'&&raw.trim()?Number(raw):raw;
      if(typeof value!=='number'||!Number.isFinite(value)){
        if(formula!==undefined||raw!==undefined)issues.push({address,code:'#VALUE!',message:'图表数值列需要可绘制的数字'});
        valid=false;break;
      }
      values.push(value);
    }
    const label=labelFormula!==undefined?displayCell(labelFormula):String(sheet.cells[labelKey]??'');
    if(valid&&values.length&&(label.trim()||computed.get(row+','+(labelCol+1))!==undefined))rows.push([label.trim()||columnName(labelCol)+(row+1),values[0],...values.slice(1)]);
  }
  return { rows, issues };
}

function options({ type, title, series_names, settings }: Chart, rows: Row[]): EChartsOption {
  const seriesData = rows.map(([, value]) => value);
  const count=Math.min(12,Math.max(1,...rows.map(row=>row.length-1)));
  const seriesName=(i:number)=>series_names?.[i]||`系列 ${i+1}`;
  const names = rows.map(([name]) => name);
  const base: EChartsOption = {
    animation: false,
    color: settings?.colors?.length?settings.colors:['#679bd0', '#9f97d5', '#67afa2', '#d5a471', '#79b4d2', '#ce91aa'],
    textStyle: { fontFamily: 'system-ui, sans-serif', color: '#354b65' },
    title: { text: title, left: 'center', top: 12, textStyle: { fontSize: 16, fontWeight: 600 } },
    tooltip: { trigger: 'item', renderMode: 'richText', confine: true },
  };
  if (type === 'pie') return {
    ...base,
    series: [{
      type, radius: ['35%', '66%'], center: ['50%', '55%'],
      data: rows.filter(([, value]) => value >= 0).map(([name, value]) => ({ name, value })),
      stillShowZeroSum: false,
    }],
  };
  if (type === 'radar') {
    const min = Math.min(0, ...seriesData);
    const max = Math.max(min + 1, ...seriesData);
    return {
      ...base,
      radar: { indicator: names.map((name) => ({ name, min, max })), center: ['50%', '57%'], radius: '56%' },
      series: [{ type, data: [{ name: title, value: seriesData }], areaStyle: { opacity: 0.14 } }],
    };
  }
  return {
    ...base,
    legend: settings?.legend!==false&&count>1?{top:40,data:Array.from({length:count},(_,i)=>seriesName(i))}:undefined,
    grid: { left: 58, right: 26, top: count>1?88:65, bottom: 58 },
    xAxis: type==='scatter'&&settings?.numericX?{type:'value',name:settings.xTitle??'',nameLocation:'middle',nameGap:30,splitLine:{show:settings.grid!==false}}:{ type: 'category', data: names, name:settings?.xTitle??'',nameLocation:'middle',nameGap:35,axisLabel: { overflow: 'truncate', width: 100 } },
    yAxis: { type: 'value',name:settings?.yTitle??'',splitLine:{show:settings?.grid!==false} },
    series:Array.from({length:count},(_,i)=>{
      const data=rows.map(row=>typeof row[i+1]==='number'?Number(row[i+1]):null);
      if(type==='scatter')return {type:'scatter' as const,name:seriesName(i),data:settings?.numericX?rows.flatMap(row=>row[0].trim()&&Number.isFinite(Number(row[0]))&&typeof row[i+1]==='number'?[[Number(row[0]),Number(row[i+1])]]:[]):data};
      if(type==='line'||type==='area'||(type==='combo'&&i%2===1))return {type:'line' as const,name:seriesName(i),data,...(type==='area'?{areaStyle:{opacity:.18}}:{})};
      return {type:'bar' as const,name:seriesName(i),data,barMaxWidth:56};
    }),
  };
}

export default function ChartEditor({ entry, entries, onChange }: EditorProps) {
  const data = readChart(entry.content);
  const workbooks = entries.filter((item) => item.kind === 'sheet' && !item.deleted_at && readSheets(item.content).length);
  const sourceEntry = workbooks.find((item) => item.id === data.source?.file_id);
  const sourceSheet = readSheets(sourceEntry?.content).find((item) => item.id === data.source?.sheet_id);
  const range = useMemo(() => parseRange(data.source?.range), [data.source?.range]);
  const linked = useMemo(() => sourceSheet && range ? linkedRows(sourceSheet, range) : null, [sourceSheet, range]);
  const rows = data.source ? linked?.rows ?? [] : data.rows;
  const seriesCount=Math.min(12,Math.max(1,...rows.map(row=>row.length-1),data.series_names?.length??0));
  const usable = rows.length > 0 && (data.type !== 'radar' || rows.length >= 3)
    && (data.type !== 'pie' || rows.some(([, value]) => value > 0));
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<EChartsType | null>(null);
  const [draft, setDraft] = useState<Source | null>(null);
  const [error, setError] = useState('');
  const [settingsOpen,setSettingsOpen]=useState(false);
  const [selectedFile, setSelectedFile] = useState('');

  useLayoutEffect(() => {
    if (!host.current) return;
    const element = host.current;
    const instance = init(element, undefined, { renderer: 'svg', width: Math.max(element.clientWidth, 1), height: Math.max(element.clientHeight, 1) });
    chart.current = instance;
    const observer = new ResizeObserver(() => {
      const { clientWidth: width, clientHeight: height } = element;
      if (width && height) instance.resize({ width, height });
    });
    observer.observe(element);
    return () => { observer.disconnect(); instance.dispose(); chart.current = null; };
  }, []);

  useLayoutEffect(() => {
    if (usable) chart.current?.setOption(options(data, rows), { notMerge: true });
    else chart.current?.clear();
  }, [data.type, data.title, data.series_names,data.settings, rows, usable]);

  function update(patch: Partial<Chart>) {
    onChange({ ...data, ...patch });
  }

  async function exportChart(format: 'svg' | 'png') {
    const instance = chart.current;
    if (!instance || !usable) return;
    try {
      const svg = new Blob([instance.renderToSVGString({ useViewBox: true })], { type: 'image/svg+xml;charset=utf-8' });
      const file = format === 'svg' ? svg : await svgToPng(svg, instance.getWidth(), instance.getHeight());
      downloadBlob(exportName(entry.name, format), file);
    } catch {
      setError('图表导出失败。');
    }
  }

  const draftSheets = readSheets(workbooks.find(({ id }) => id === selectedFile)?.content);
  const startLink = () => {
    const workbook = sourceEntry ?? workbooks[0];
    if (!workbook) return;
    setError('');
    setSelectedFile(workbook.id);
    setDraft({
      file_id: workbook.id,
      sheet_id: sourceSheet?.id ?? readSheets(workbook.content)[0].id,
      range: data.source?.range ?? '',
    });
  };

  return (
    <>
      <div className="sa-tools">
        {Object.entries(labels).map(([type, label]) =>
          <button type="button" key={type} aria-pressed={data.type === type} onClick={() => update({ type: type as ChartType })}>{label}</button>)}
        <button type="button" disabled={!workbooks.length} onClick={startLink}>{data.source ? '更换来源' : '关联表格'}</button>
        {data.source && <button type="button" onClick={() => {
          const { source: _source, ...manual } = data;
          setDraft(null);
          onChange(manual);
        }}>解除关联</button>}
        <button type="button" aria-pressed={settingsOpen} onClick={()=>setSettingsOpen(v=>!v)}>图表设置</button>
        <button type="button" disabled={!usable} onClick={() => void exportChart('svg')}>SVG</button>
        <button type="button" disabled={!usable} onClick={() => void exportChart('png')}>PNG</button>
      </div>
      <div className="sa-scroll sa-content">
        <label className="sa-field">图表标题<input value={data.title} onChange={(event) => update({ title: event.target.value })} /></label>
        {settingsOpen&&<div className="sa-chart-settings">
          <label className="sa-field">横轴标题<input maxLength={100} value={data.settings?.xTitle??''} onChange={e=>update({settings:{...data.settings,xTitle:e.target.value}})}/></label>
          <label className="sa-field">纵轴标题<input maxLength={100} value={data.settings?.yTitle??''} onChange={e=>update({settings:{...data.settings,yTitle:e.target.value}})}/></label>
          <label><input type="checkbox" checked={data.settings?.legend!==false} onChange={e=>update({settings:{...data.settings,legend:e.target.checked}})}/>显示图例</label>
          <label><input type="checkbox" checked={data.settings?.grid!==false} onChange={e=>update({settings:{...data.settings,grid:e.target.checked}})}/>显示网格线</label>
          {data.type==='scatter'&&<label><input type="checkbox" checked={data.settings?.numericX===true} onChange={e=>update({settings:{...data.settings,numericX:e.target.checked}})}/>数值横轴</label>}
          {Array.from({length:seriesCount},(_,i)=><label key={i}>系列 {i+1} 颜色 <input type="color" value={data.settings?.colors?.[i]??['#679bd0','#9f97d5','#67afa2','#d5a471','#79b4d2','#ce91aa'][i%6]} onChange={e=>update({settings:{...data.settings,colors:Array.from({length:seriesCount},(_,j)=>i===j?e.target.value:data.settings?.colors?.[j]??['#679bd0','#9f97d5','#67afa2','#d5a471','#79b4d2','#ce91aa'][j%6])}})}/></label>)}
          <button type="button" className="sa-action" onClick={()=>update({settings:{}})}>恢复默认</button>
        </div>}
        {data.type==='scatter'&&data.settings?.numericX&&rows.some(row=>!row[0].trim()||!Number.isFinite(Number(row[0])))&&<p className="sa-notice">非数字分类不显示在数值横轴散点图中。</p>}
        {draft && (
          <form className="sa-form" onSubmit={(event) => {
            event.preventDefault();
            const value = draft.range?.trim().toUpperCase();
            if (!parseRange(value) || !draftSheets.some(({ id }) => id === draft.sheet_id)) {
              setError('请输入有效的范围，例如 A2:B20，或留空读取 A、B 列。');
              return;
            }
            update({ source: { file_id: selectedFile, sheet_id: draft.sheet_id, ...(value ? { range: value } : {}) } });
            setDraft(null);
            setError('');
          }}>
            <label className="sa-field">表格文件
              <select value={selectedFile} onChange={(event) => {
                const file_id = event.target.value;
                setSelectedFile(file_id);
                setDraft({ ...draft, file_id, sheet_id: readSheets(workbooks.find(({ id }) => id === file_id)?.content)[0]?.id ?? '' });
              }}>{workbooks.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}</select>
            </label>
            <label className="sa-field">工作表
              <select value={draft.sheet_id} onChange={(event) => setDraft({ ...draft, sheet_id: event.target.value })}>
                {draftSheets.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
              </select>
            </label>
            <label className="sa-field">数据范围<input placeholder="A2:B20" value={draft.range} onChange={(event) => setDraft({ ...draft, range: event.target.value })} /></label>
            <button type="submit">确认关联</button>
            <button type="button" onClick={() => { setDraft(null); setError(''); }}>取消</button>
          </form>
        )}
        {error && <p role="alert" className="sa-notice">{error}</p>}
        {data.source && <p className="sa-notice" role="status">
          {sourceSheet && range ? `${sourceEntry?.name} / ${sourceSheet.name} · ${rows.length} 条数据` : '关联的工作表或数据范围不可用。'}
        </p>}
        {!!linked?.issues.length && <div className="sa-chart-issues" role="status">
          {linked.issues.length} 个单元格无法绘制。{linked.issues[0].address} {linked.issues[0].code} {linked.issues[0].message}。
          {linked.issues.length > 1 && <details>
            <summary>查看其余错误</summary>
            <ul>{linked.issues.slice(1, 10).map(issue => <li key={issue.address}>{issue.address} {issue.code} {issue.message}</li>)}</ul>
            {linked.issues.length > 10 && <p>还有 {linked.issues.length - 10} 个单元格有错误。可打开源表查看。</p>}
          </details>}
        </div>}
        <div className="sa-chart-panel">
          <div ref={host} className="sa-chart" role="img" aria-label={data.title || `${labels[data.type]}图`} />
          {!usable && <p className="sa-canvas-empty">
            {linked?.issues.length && !rows.length ? '修正源表中的公式或数值后显示图表。'
              : data.type === 'radar' ? '雷达图需要至少三条数据。' : data.type === 'pie' ? '环形图需要至少一个正数。' : '添加或关联数据后显示图表。'}
          </p>}
        </div>
        {(data.type==="pie"||data.type==="radar")&&seriesCount>1&&<p className="sa-notice">环形与雷达图仅显示第一数值系列；切换柱状、折线等可查看全部系列。</p>}
        {!data.source&&seriesCount>1&&<button type="button" className="sa-action" onClick={()=>{if(window.confirm("删除最后一个数据系列？可从历史版本恢复。"))update({series_names:data.series_names?.slice(0,seriesCount-1),rows:rows.map(row=>[row[0],row[1],...row.slice(2,seriesCount).map(Number)])})}}>删除末尾系列</button>}
        {!data.source&&<button type="button" className="sa-action" disabled={seriesCount>=12} onClick={()=>update({series_names:Array.from({length:seriesCount+1},(_,i)=>data.series_names?.[i]||`系列 ${i+1}`),rows:rows.map(row=>[row[0],row[1],...Array.from({length:seriesCount},(_,i)=>Number(row[i+2]??0))])})}>＋ 数据系列</button>}
        <div className="sa-table-scroll">
          <table className="sa-table">
            <thead><tr><th scope="col">分类</th>{Array.from({length:seriesCount},(_,i)=><th scope="col" key={i}>{data.source?`系列 ${i+1}`:<input aria-label={`系列 ${i+1} 名称`} value={data.series_names?.[i]??`系列 ${i+1}`} onChange={e=>update({series_names:Array.from({length:seriesCount},(_,j)=>i===j?e.target.value:data.series_names?.[j]||`系列 ${j+1}`)})}/>}</th>)}{!data.source && <th scope="col">操作</th>}</tr></thead>
            <tbody>{rows.map(([label, value, ...rest], index) => (
              <tr key={index}>
                <td>{data.source ? label : <input aria-label={`第 ${index + 1} 行分类`} value={label} onChange={(event) =>
                  update({ rows: rows.map((row, i) => i === index ? [event.target.value, value, ...rest] : row) })} />}</td>
                <td>{data.source ? value : <input aria-label={`第 ${index + 1} 行数值`} key={value} type="number" step="any" defaultValue={value}
                  onBlur={(event) => {
                    const next = event.currentTarget.valueAsNumber;
                    if (!Number.isFinite(next)) event.currentTarget.value = String(value);
                    else if (next !== value) update({ rows: rows.map((row, i) => i === index ? [label, next, ...rest] : row) });
                  }}
                  onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }} />}</td>
                {Array.from({length:seriesCount-1},(_,i)=><td key={i}>{data.source?rest[i]??'—':<input aria-label={`第 ${index+1} 行系列 ${i+2}`} type="number" step="any" key={rest[i]} defaultValue={rest[i]??0} onBlur={e=>{const v=e.currentTarget.valueAsNumber;if(Number.isFinite(v))update({rows:rows.map((r,j)=>j===index?[r[0],r[1],...Array.from({length:seriesCount-1},(_,k)=>i===k?v:Number(r[k+2]??0))]:r)})}}/>}</td>)}
                {!data.source && <td><button type="button" aria-label={`删除第 ${index + 1} 行`}
                  onClick={() => update({ rows: rows.filter((_, i) => i !== index) })}>删除</button></td>}
              </tr>
            ))}</tbody>
          </table>
        </div>
        {!data.source && <button type="button" className="sa-action" disabled={rows.length >= 2500}
          onClick={() => update({ rows: [...rows, [`分类 ${rows.length + 1}`, 0, ...Array.from({length:seriesCount-1},()=>0)]] })}>＋ 数据</button>}
      </div>
    </>
  );
}
