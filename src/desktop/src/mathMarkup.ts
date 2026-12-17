export interface Formula { source:string; tex:string; display:boolean }

// Repair common Markdown/export escapes only within mathematical expressions.
export function normalizeFormula(tex:string):string {
  let value=tex.trim().replace(/\\_(?=\{)/g,'_');
  // Some exporters leave an extra JSON escape before commands. Do not touch
  // double backslashes in environments, where they are legitimate row breaks.
  if(!/\\+begin\s*\{|\\+end\s*\{|\\\\\s*\n/.test(value)) {
    value=value.replace(/(^|[^\\])\\\\(?=(?:frac|dfrac|tfrac|sqrt|cdot|times|div|sum|prod|int|lim|left|right|alpha|beta|gamma|delta|epsilon|theta|lambda|mu|pi|sigma|omega|infty|text|mathrm|mathbf|operatorname|leq|geq|neq|approx|pm|sin|cos|tan|log|ln)\b)/g,'$1\\');
  }
  return value;
}

// Protect formulas from Markdown's escapes/emphasis, but leave literal code intact.
// Tokens are private to the current render and cannot collide with original text.
export function protectMath(input:string):{markdown:string;formulas:Map<string,Formula>} {
  let prefix='CARDSMATHTOKEN';while(input.includes(prefix))prefix+='X';
  const formulas=new Map<string,Formula>();
  const delimiters=[['\\\\[','\\\\]',true],['\\\\(','\\\\)',false],['\\[','\\]',true],['\\(','\\)',false],['\\$\\$','\\$\\$',true],['\\$','\\$',false],['$$','$$',true],['$','$',false]] as const;
  let markdown='',i=0;
  function escaped(pos:number){let n=0;while(pos>0&&input[--pos]==='\\')n++;return n%2===1;}
  while(i<input.length){
    // Fenced Markdown code, including tilde fences and longer backtick runs.
    if(i===0||input[i-1]==='\n'){
      const fence=/^ {0,3}(`{3,}|~{3,})[^\n]*(?:\n|$)/.exec(input.slice(i));
      if(fence){const start=i+fence[0].length;const close=new RegExp(`^ {0,3}${fence[1][0]}{${fence[1].length},}[ \\t]*(?:\\r?$)`,'m');const match=close.exec(input.slice(start));const end=match?start+match.index+match[0].length:input.length;markdown+=input.slice(i,end);i=end;continue;}
    }
    if(input[i]==='`'&&!escaped(i)){
      const run=/^`+/.exec(input.slice(i))![0];let end=i+run.length;
      while((end=input.indexOf(run,end))!==-1){if(input[end-1]!=='`'&&input[end+run.length]!=='`')break;end+=run.length;}
      if(end!==-1){end+=run.length;markdown+=input.slice(i,end);i=end;continue;}
      markdown+=run;i+=run.length;continue;
    }
    const delimiter=delimiters.find(([open])=>input.startsWith(open,i)&&!escaped(i));
    if(delimiter){
      const [open,close,block]=delimiter;const start=i+open.length;let end=start;
      while((end=input.indexOf(close,end))!==-1){
        if(!escaped(end)&&(close!=='$'||(input[end-1]!=='$'&&input[end+1]!=='$')))break;
        end+=close.length;
      }
      if(end!==-1){
        const body=input.slice(start,end);const after=end+close.length;
        // Single-dollar math must not consume multiple paragraphs or currency pairs.
        const currency=open==='$'&&/^\d/.test(body)&&/\d/.test(input[after]||'');
        if(body.trim()&&!currency&&(block||!(/\n\s*\n/.test(body)))){
          const beforeLine=input.slice(input.lastIndexOf('\n',i-1)+1,i);
          const nextLine=input.indexOf('\n',after);
          const afterLine=input.slice(after,nextLine<0?undefined:nextLine);
          const key=prefix+formulas.size+'END';
          formulas.set(key,{source:input.slice(i,after),tex:normalizeFormula(body),display:block||(!beforeLine.trim()&&!afterLine.trim())});
          markdown+='`'+key+'`';i=after;continue;
        }
      }
      markdown+=open;i=start;continue;
    }
    markdown+=input[i++];
  }
  return {markdown,formulas};
}
