import type { ReactNode } from 'react';
import { renderToString } from 'katex';
import 'katex/dist/katex.min.css';

type MarkdownNode={type:string;value?:string;children?:MarkdownNode[];data?:Record<string,unknown>};

// Transform only ordinary markdown text, never code blocks or inline code.
// No raw HTML, external macros or trusted TeX commands are accepted.
export function remarkStudioMath(){
  return (root:unknown)=>{
    const tree=root as MarkdownNode;
    let budget=100;
    const visit=(node:MarkdownNode)=>{
      if(!node.children||['code','inlineCode','link','image','html'].includes(node.type))return;
      node.children=node.children.flatMap(child=>{
        if(child.type!=='text'||!child.value||budget<=0){visit(child);return [child]}
        const value=child.value;
        const pattern=/(?<!\\)\$\$([\s\S]{1,2000}?)\$\$|(?<![\\$])\$([^\s$\n](?:[^$\n]{0,998}[^\s$\n])?)\$(?![\d$])/g;
        let match:RegExpExecArray|null,last=0;
        const result:MarkdownNode[]=[];
        while(budget>0&&(match=pattern.exec(value))){
          // Avoid interpreting ordinary "$5 and $10" as math.
          if(match[2]&&/^\d+(?:[.,]\d+)?$/.test(match[2]))continue;
          if(match.index>last)result.push({type:'text',value:value.slice(last,match.index)});
          result.push({type:'studioMath',data:{hName:'span',hProperties:{className:['studio-math-source',...(match[1]!==undefined?['studio-math-block']:[])]}},children:[{type:'text',value:match[1]??match[2]}]});
          last=pattern.lastIndex;budget--;
        }
        if(!result.length)return [child];
        if(last<value.length)result.push({type:'text',value:value.slice(last)});
        return result;
      });
    };
    visit(tree);
  };
}

export function MathPreview({children,display=false}:{children:ReactNode;display?:boolean}){
  const tex=typeof children==='string'?children:Array.isArray(children)&&children.every(x=>typeof x==='string')?children.join(''):'';
  if(!tex||tex.length>2000)return <span>{children}</span>;
  try{
    const rendered=renderToString(tex,{displayMode:display,throwOnError:true,trust:false,strict:'error',maxExpand:100,maxSize:10,output:'htmlAndMathml'});
    return <span className={display?'sa-math-display':'sa-math-inline'} dangerouslySetInnerHTML={{__html:rendered}}/>;
  }catch{return <code className="sa-math-error" title="无法渲染此公式">{display?'$$':'$'}{tex}{display?'$$':'$'}</code>}
}
