import type {Pair} from './parser';
export const invalid='Некорректный ответ модели';

// Normalize known single-backslash LaTeX commands in closed math spans BEFORE JSON.parse.
const latexCommands=new Set('alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega frac dfrac tfrac sqrt binom dbinom tbinom cdot times div pm mp neq ne le leq ge geq approx sim simeq equiv propto in notin ni subset subseteq supset supseteq cup cap setminus emptyset varnothing forall exists nexists land lor neg implies iff to mapsto rightarrow leftarrow leftrightarrow Rightarrow Leftarrow Leftrightarrow longrightarrow longleftarrow longleftrightarrow infty partial nabla sum prod int iint iiint oint lim log ln exp sin cos tan cot arcsin arccos arctan sinh cosh min max sup inf det dim ker deg gcd mod pmod bmod text textrm textbf textit mathrm mathbf mathit mathbb mathcal mathsf mathtt operatorname left right middle big Big bigg Bigg bigl bigr Bigl Bigr biggl biggr Biggl Biggr begin end overline underline bar hat widehat tilde widetilde vec dot ddot overrightarrow overleftarrow overset underset stackrel ldots cdots vdots ddots dots quad qquad hspace vspace displaystyle textstyle scriptstyle scriptscriptstyle perp parallel angle circ bullet ast star oplus otimes lvert rvert lVert rVert vert Vert lbrace rbrace langle rangle lceil rceil lfloor rfloor not colon cases matrix pmatrix bmatrix vmatrix Vmatrix aligned boldsymbol pmb boxed underbrace overbrace therefore because Re Im bm bf boldsymbol bmatrix bmod backslash backprime blacksquare blacktriangle fbox fcolorbox footnotesize bigcap bigcup bigoplus bigotimes bigvee bigwedge bot flat frown'.split(' '));
const latexSymbols=new Set('{}_%&#$!,;: '.split(''));
// Backspace/form-feed cannot be valid card content. Recover exact known
// command suffixes even if the model omitted the math delimiters.
function repairControlCommands(s:string):{s:string;changed:boolean}{
 const re=/\\(?:u[0-9a-fA-F]{4}|[\s\S])|[\x08\x0c]|`+/g;const out:string[]=[];let pos=0,changed=false,ticks=0;
 for(let m=re.exec(s);m;m=re.exec(s)){
  const esc=m[0];let end=re.lastIndex;out.push(s.slice(pos,m.index));
  if(esc.startsWith('`'))ticks=ticks===esc.length?0:!ticks?esc.length:ticks;
  const prefix=esc==='\\b'||esc==='\x08'||esc.toLowerCase()==='\\u0008'?'b':esc==='\\f'||esc==='\x0c'||esc.toLowerCase()==='\\u000c'?'f':null;
  const tail=prefix?s.slice(end).match(/^[A-Za-z]+/)?.[0]:undefined;
  if(!ticks&&prefix&&tail&&latexCommands.has(prefix+tail)){out.push('\\\\'+prefix+tail);end+=tail.length;changed=true;}else out.push(esc);
  pos=end;re.lastIndex=end;
 }
 out.push(s.slice(pos));return {s:out.join(''),changed};
}
export function repairMathEscapes(raw:string):string{
 return raw.replace(/"(?:[^"\\]|\\[\s\S])*"/g,source=>{
  const {s,changed:controlRepaired}=repairControlCommands(source);
  const out:string[]=[];let math:string|null=null,start=0,original=0,ticks=0,i=1;
  while(i<s.length-1){
   const ch=s[i];
   if(ch==='\\'){
    const double=s.slice(i,i+2)==='\\\\',n=double?2:1,following=s.slice(i+n,i+n+1);
    if(!ticks&&following&&'()[]'.includes(following)){
     if(math===null&&'(['.includes(following)){start=out.length;original=i;math=following==='('?')':']';out.push('\\\\'+following);i+=n+1;continue;}
     if(math===following&&')]'.includes(following)){out.push('\\\\'+following);math=null;i+=n+1;continue;}
    }
    if(!double&&(math!==null||(controlRepaired&&!ticks&&!'bfnrtu"/'.includes(following)))){
     const word=s.slice(i+1).match(/^[A-Za-z]+/)?.[0];
     if(word&&latexCommands.has(word)){out.push('\\\\'+word);i+=1+word.length;continue;}
     if(math!==null&&latexSymbols.has(following)){out.push('\\\\'+following);i+=2;continue;}
    }
    let size=!double&&following==='u'&&/^[0-9a-fA-F]{4}$/.test(s.slice(i+2,i+6))?6:2;
    if(double&&following==='$')size=3;
    out.push(s.slice(i,i+size));i+=size;continue;
   }
   if(ch==='`'&&math===null){const n=s.slice(i).match(/^`+/)![0].length;ticks=ticks===n?0:!ticks?n:ticks;out.push(s.slice(i,i+n));i+=n;continue;}
   if(ch==='$'&&!ticks){const marker=s.slice(i,i+2)==='$$'?'$$':'$';if(math===null){start=out.length;original=i;math=marker;}else if(math===marker)math=null;out.push(marker);i+=marker.length;continue;}
   out.push(ch);i++;
  }
  if(math!==null)out.splice(start,out.length-start,s.slice(original,-1));
  return '"'+out.join('')+'"';
 });
}
export function parseCards(raw:string):Pair[]{
 const fail=(reason:string):never=>{throw Error(`${invalid}: ${reason}`);};
 if(typeof raw!=='string'||raw.length>2000000)fail('ответ отсутствует или слишком большой');
 let value:unknown;let s=raw.trim().replace(/^\uFEFF/,'').trim().replace(/^<start_of_turn>model\s*/,'').replace(/\s*<end_of_turn>\s*$/,'');
 for(let i=0;i<8;i++){const prev=s;s=s.replace(/^\s*<(think|analysis|reasoning)>[\s\S]*?<\/\1>\s*/i,'').replace(/^\s*<\|channel>thought[\s\S]*?<channel\|>\s*/i,'').replace(/^\s*(?:<\|start\|>assistant)?<\|channel\|>analysis<\|message\|>[\s\S]*?<\|end\|>\s*/i,'');if(s===prev)break;}
 if(/^\s*(?:<\|start\|>assistant)?<\|channel\|>final<\|message\|>/.test(s))s=s.replace(/^\s*(?:<\|start\|>assistant)?<\|channel\|>final<\|message\|>\s*/,'').replace(/\s*<\|(?:return|end)\|>\s*$/,'');
 s=s.replace(/^\s*<\|channel>final\s*/,'').replace(/\s*<channel\|>\s*$/,'');
 const fence=s.match(/^```(?:json)?\s*([\s\S]*?)\s*```$/i);if(fence)s=fence[1].trim();
 if(!s)fail('пустое итоговое сообщение (возможно, модель вернула только рассуждение)');
 try{value=JSON.parse(repairMathEscapes(s));}catch(e){const msg=e instanceof Error?e.message:'';const pos=msg.match(/position\s+(\d+)/i)?.[1];const hint=/escape|control character/i.test(msg)?'; проверьте экранирование LaTeX':'';return fail(`синтаксис JSON${pos?`, позиция ${pos}`:''}${hint}`);}
 if(!value||typeof value!=='object'||Object.keys(value).length!==1||!('cards' in value)||!Array.isArray(value.cards))return fail('ожидается объект с единственным массивом cards');
 if(value.cards.length>10000)return fail('слишком много карточек');
 return value.cards.map((c,i)=>{if(!c||typeof c!=='object'||Object.keys(c).length!==2||!('front' in c)||!('back' in c))return fail(`карточка ${i+1}: ожидаются только front и back`);for(const k of ['front','back']){if(typeof c[k]!=='string'||!c[k].trim()||c[k].length>20000)return fail(`карточка ${i+1}, ${k}: пустая, слишком длинная строка или неверный тип`);const bad=Array.from(c[k] as string).find(ch=>/[\x00-\x08\x0B\x0C\x0E-\x1F]/.test(ch)||(ch.length===1&&ch.charCodeAt(0)>=0xD800&&ch.charCodeAt(0)<=0xDFFF));if(bad)return fail(`карточка ${i+1}, ${k}: недопустимый символ U+${bad.charCodeAt(0).toString(16).toUpperCase().padStart(4,'0')}; проверьте экранирование LaTeX`);}return {front:c.front,back:c.back};});
}
