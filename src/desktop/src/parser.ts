export interface Pair {front:string;back:string}
export interface ParseResult {pairs:Pair[]; warnings:string[];table?:{options:{index:number;label:string}[];front:number;back:number;remap:(front:number,back:number)=>ParseResult}}
// Explicit markers only. Markdown headings may prefix markers; multiline answers are preserved.
export function parseQA(text:string):ParseResult{
  const pairs:Pair[]=[],warnings:string[]=[];let front:string[]=[],back:string[]=[],mode:'front'|'back'|null=null,start=0,fence='';
  function flush(){
    const q=front.join('\n').trim(),a=back.join('\n').trim();
    if(q&&a){if(q.length>20000||a.length>20000)warnings.push(`Строка ${start}: карточка длиннее 20 000 символов`);else pairs.push({front:q,back:a});}
    else if(mode)warnings.push(`Строка ${start}: неполная пара вопрос — ответ`);
    front=[];back=[];mode=null;
  }
  text.replace(/^\uFEFF/,'').replace(/\r\n?/g,'\n').split('\n').forEach((raw,i)=>{
    const code=raw.match(/^ {0,3}(`{3,}|~{3,})/);if(code||fence){if(code){if(!fence)fence=code[1][0];else if(fence===code[1][0])fence='';}if(mode==='front')front.push(raw);else if(mode==='back')back.push(raw);return;}
    let line=raw.trim();
    line=line.replace(/^#{1,6}\s+/,'').replace(/^[-*+]\s+/,'').replace(/^\d+[.)]\s+/,'');
    const m=line.match(/^(?:\*\*|__)?(вопрос|question|q|ответ|answer|a)\s*(?:\*\*|__)?\s*[:：]\s*(.*)$/i);
    // Also accept standalone headings e.g. ## Вопрос / ## Ответ.
    const h=!m&&/^\s*#{1,6}\s+/.test(raw)?line.match(/^(вопрос|question|q|ответ|answer|a)\s*$/i):null;
    const marker=m||h;
    let value=marker?.[2]||'';if(m&&/^(?:\*\*|__)/.test(line)){if(/^(?:\*\*|__)/.test(value))value=value.slice(2).trimStart();else value=value.replace(/(?:\*\*|__)$/,'').trimEnd();}
    if(marker){
      if(/^(вопрос|question|q)$/i.test(marker[1])){flush();start=i+1;mode='front';front.push(value);}
      else if(mode==='front'){mode='back';back.push(value);}
      else {warnings.push(`Строка ${i+1}: ответ без нового вопроса`);}
    }else if(mode==='front')front.push(raw);else if(mode==='back')back.push(raw);
    else if(line)warnings.push(`Строка ${i+1}: текст вне пары пропущен`);
  });flush();return {pairs,warnings};
}
