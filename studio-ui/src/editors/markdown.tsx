import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { EditorSelection, EditorState, Transaction } from '@codemirror/state';
import { markdown } from '@codemirror/lang-markdown';
import { basicSetup, EditorView } from 'codemirror';
import ReactMarkdown, { defaultUrlTransform } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { EditorProps } from '../editors';
import { MathPreview, remarkStudioMath } from './note-math';
import type { Attachment } from '../types';

export default function Markdown({ entry, onChange }: EditorProps) {
  const value = typeof entry.content === 'string' ? entry.content : '';
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const latest = useRef({ value, onChange });
  const [preview, setPreview] = useState(false);
  const [split,setSplit]=useState(false);
  const [outline,setOutline]=useState(false);
  const [find,setFind]=useState('');
  const [replacement,setReplacement]=useState('');
  const [searchOpen,setSearchOpen]=useState(false);
  const [imagesOpen,setImagesOpen]=useState(false);
  const [attachments,setAttachments]=useState<Attachment[]>([]);
  const [attachmentError,setAttachmentError]=useState('');
  const hasLocalImage=value.includes('attachment:');
  useEffect(()=>{
    if(!imagesOpen&&!((preview||split)&&hasLocalImage))return;
    const controller=new AbortController();
    setAttachmentError('');
    fetch('/api/studio/entries/'+encodeURIComponent(entry.id)+'/attachments',{credentials:'same-origin',signal:controller.signal})
      .then(async r=>{if(!r.ok)throw Error('附件列表不可用');return r.json()})
      .then(rows=>{if(Array.isArray(rows)&&!controller.signal.aborted)setAttachments(rows)})
      .catch(()=>{if(!controller.signal.aborted)setAttachmentError('无法读取当前文件附件。')});
    return ()=>controller.abort();
  },[entry.id,entry.revision,imagesOpen,preview,split,hasLocalImage]);
  function imageName(src:string|undefined){try{return src?.startsWith('attachment:')?decodeURIComponent(src.slice(11)):null}catch{return null}}
  function imagePath(src:string|undefined){const name=imageName(src);if(!name)return null;const matches=attachments.filter(a=>a.name===name);return matches.length===1&&matches[0].content_type?.startsWith('image/')?'/api/studio/entries/'+encodeURIComponent(entry.id)+'/attachments/'+encodeURIComponent(matches[0].id)+'/preview':null}
  const headings=value.split('\n').map((text,index)=>({text,index})).filter(({text})=>/^#{1,6}\s/.test(text));
  function goTo(index:number){const editor=view.current;if(!editor)return;setPreview(false);const line=editor.state.doc.line(index+1);editor.dispatch({selection:{anchor:line.from},scrollIntoView:true});requestAnimationFrame(()=>editor.focus())}
  function findNext(){const editor=view.current;if(!editor||!find)return;const text=editor.state.doc.toString();let pos=text.indexOf(find,editor.state.selection.main.to);if(pos<0)pos=text.indexOf(find);if(pos>=0)editor.dispatch({selection:{anchor:pos,head:pos+find.length},scrollIntoView:true})}
  function replaceSelected(){const editor=view.current;if(!editor||!find)return;const {from,to}=editor.state.selection.main;if(editor.state.sliceDoc(from,to)===find)editor.dispatch({changes:{from,to,insert:replacement}});findNext()}

  useLayoutEffect(() => {
    latest.current = { value, onChange };
    const editor = view.current;
    if (editor && value !== editor.state.doc.toString()) {
      editor.dispatch({
        changes: { from: 0, to: editor.state.doc.length, insert: value },
        annotations: [Transaction.remote.of(true), Transaction.addToHistory.of(false)],
      });
    }
  }, [value, onChange]);

  useEffect(() => {
    if (!host.current) return;
    const editor = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: latest.current.value,
        extensions: [
          basicSetup, markdown(), EditorView.lineWrapping,
          EditorView.contentAttributes.of({ 'aria-label': 'Markdown 正文' }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged && !update.transactions.some((tr) => tr.annotation(Transaction.remote))) {
              latest.current.onChange(update.state.doc.toString());
            }
          }),
        ],
      }),
    });
    view.current = editor;
    return () => { view.current = null; editor.destroy(); };
  }, []);

  function format(prefix: string, suffix = '') {
    const editor = view.current;
    if (!editor) return;
    editor.dispatch(editor.state.changeByRange(({ from, to }) => {
      const text = editor.state.sliceDoc(from, to);
      return {
        changes: { from, to, insert: prefix + text + suffix },
        range: EditorSelection.range(from + prefix.length, to + prefix.length),
      };
    }));
    editor.focus();
  }

  return (
    <>
      <div className="sa-tools">
        <button type="button" aria-pressed={!preview&&!split} onClick={() => {setPreview(false);setSplit(false)}}>编辑</button>
        <button type="button" aria-pressed={preview} onClick={() => {setPreview(true);setSplit(false)}}>预览</button>
        <button type="button" aria-pressed={split} onClick={()=>{setPreview(false);setSplit(true)}}>分屏预览</button>
        <button type="button" aria-pressed={outline} onClick={()=>setOutline(v=>!v)}>目录</button>
        {!preview && <>
          <button type="button" onClick={()=>setSearchOpen(v=>!v)}>查找替换</button>
          <button type="button" onClick={()=>setImagesOpen(v=>!v)}>插入附件图片</button>
          <button type="button" onClick={()=>format("$","$")}>行内公式</button>
          <button type="button" onClick={()=>format("\n$$\n","\n$$\n")}>独立公式</button>
          <button type="button" onClick={()=>format("*","*")}>斜体</button>
          <button type="button" onClick={()=>format("> ")}>引用</button>
          <button type="button" onClick={()=>format("\n| 列一 | 列二 |\n| --- | --- |\n| 内容 | 内容 |\n")}>表格</button>
          <button type="button" onClick={() => format('**', '**')}>粗体</button>
          <button type="button" onClick={() => format('## ')}>标题</button>
          <button type="button" onClick={() => format('- ')}>列表</button>
          <button type="button" onClick={() => format('- [ ] ')}>待办</button>
          <button type="button" onClick={() => format('```\n', '\n```')}>代码块</button>
        </>}
      </div>
      {imagesOpen&&!preview&&<div className="sa-inspector"><span>选择当前文件的图片附件（先在文件菜单上传）</span>{attachments.filter(a=>a.content_type?.startsWith('image/')&&attachments.filter(b=>b.name===a.name).length===1).map(a=><button type="button" className="sa-action" key={a.id} onClick={()=>{format("!["+a.name.replace(/[\[\]\\]/g,"")+"](attachment:"+encodeURIComponent(a.name).replace(/\(/g,"%28").replace(/\)/g,"%29")+")");setImagesOpen(false)}}>{a.name}</button>)}{!attachments.some(a=>a.content_type?.startsWith('image/'))&&<span>{attachmentError||"暂无图片附件"}</span>}{attachments.some(a=>attachments.filter(b=>b.name===a.name).length>1)&&<span>重名附件暂不支持内嵌。</span>}</div>}
      {outline&&<div className="sa-outline">{headings.map(({text,index})=><button type="button" key={index} onClick={()=>goTo(index)}>{text}</button>)}{!headings.length&&"暂无标题"}</div>}
      {searchOpen&&!preview&&<div className="sa-inspector"><label>查找 <input value={find} onChange={e=>setFind(e.target.value)}/></label><label>替换为 <input value={replacement} onChange={e=>setReplacement(e.target.value)}/></label><button type="button" className="sa-action" onClick={findNext}>下一处</button><button type="button" className="sa-action" onClick={replaceSelected}>替换当前</button></div>}
      <div className="sa-scroll">
        <div className={`sa-document${split?" sa-split":""}`}>
          <div hidden={preview} ref={host} />
          {(preview||split) && (
            <article className="sa-markdown">
              <ReactMarkdown skipHtml remarkPlugins={[remarkGfm, remarkStudioMath]} urlTransform={(url,key)=>key==="src"&&url.startsWith("attachment:")?url:defaultUrlTransform(url)} components={{
                a: ({ children }) => <span>{children}</span>,
                img: ({ alt,src }) => {const path=imagePath(src);return path?<img src={path} alt={alt||"附件图片"} loading="lazy"/>:<span className="sa-image-placeholder">[图片：{alt||"附件不可用"}]</span>},
                span: ({className,children})=>className?.split(" ").includes("studio-math-source")?<MathPreview display={className.includes("studio-math-block")}>{children}</MathPreview>:<span>{children}</span>,
              }}>{value}</ReactMarkdown>
            </article>
          )}
        </div>
      </div>
    </>
  );
}
