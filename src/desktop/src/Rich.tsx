import React from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import katex from 'katex';
import 'katex/dist/katex.min.css';
import {protectMath,type Formula} from './mathMarkup';

function MathExpression({formula,inline}:{formula:Formula;inline:boolean}) {
  const display=formula.display&&!inline;
  try {
    const html=katex.renderToString(formula.tex,{displayMode:display,throwOnError:true,trust:false,strict:'ignore',maxExpand:500,maxSize:20});
    return <span className={display?'card-math card-math-display':'card-math'} dangerouslySetInnerHTML={{__html:html}}/>;
  } catch {
    return <span className="card-math-error" title="Не удалось отобразить формулу">{formula.source}</span>;
  }
}

export function Rich({text,inline=false}:{text:string;inline?:boolean}){
  const {markdown,formulas}=React.useMemo(()=>protectMath(text),[text]);
  const Tag=inline?'span':'div';
  return <Tag className="rich"><Markdown remarkPlugins={[remarkGfm]} components={{
    ...(inline?{p:({children}:{children?:React.ReactNode})=><span>{children}</span>}:{}),
    code:({node,children,...props})=>{
      const formula=typeof children==='string'?formulas.get(children):undefined;
      return formula?<MathExpression formula={formula} inline={inline}/>:<code {...props}>{children}</code>;
    },
    img:()=>null,a:({children})=><span>{children}</span>
  }}>{markdown}</Markdown></Tag>;
}
