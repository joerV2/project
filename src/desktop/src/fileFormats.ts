import {parseQA,type Pair,type ParseResult} from './parser';
import {protectMath} from './mathMarkup';
export type ExportFormat='csv'|'json'|'tsv'|'md'|'anki'|'quizlet'|'csv-tree'|'collections';
export type ExportPair=Pair & {collection?:string;collectionId?:string;parentId?:string;name?:string};
const MAX=10000,FIELD=20000;
const normalized=(s:string)=>s.trim().toLowerCase();
const FRONT=['front','question','вопрос','term','термин','word','слово','prompt'];
const BACK=['back','answer','ответ','definition','определение','translation','перевод','meaning','french'];
const entities:Record<string,string>={amp:'&',lt:'<',gt:'>',quot:'"',apos:"'",nbsp:' ',ndash:'–',mdash:'—',hellip:'…'};
function decodeEntities(s:string){return s.replace(/&(#x[\da-f]+|#\d+|[a-z]+);/gi,(all,key:string)=>{if(key[0]==='#'){const n=key[1].toLowerCase()==='x'?parseInt(key.slice(2),16):parseInt(key.slice(1),10);return n>0&&n<=0x10ffff&&!(n>=0xd800&&n<=0xdfff)?String.fromCodePoint(n):all;}return entities[key.toLowerCase()]??all;});}
// Do not insert or execute foreign HTML. Convert a small set of formatting tags to Markdown.
export function htmlToCard(s:string){return decodeEntities(s.replace(/<!--[\s\S]*?-->/g,'').replace(/<(script|style|iframe|object|svg)\b[^>]*>[\s\S]*?<\/\1\s*>/gi,'').replace(/<img\b[^>]*>/gi,'[изображение не перенесено]').replace(/\[sound:[^\]]+\]/gi,'[аудио не перенесено]').replace(/<br\s*\/?\s*>/gi,'\n').replace(/<\/(?:div|p|tr|li|h[1-6])\s*>/gi,'\n').replace(/<li\b[^>]*>/gi,'- ').replace(/<\/?(?:b|strong)\b[^>]*>/gi,'**').replace(/<\/?(?:i|em)\b[^>]*>/gi,'*').replace(/<\/?code\b[^>]*>/gi,'`').replace(/<[^>]*>/g,'')).replace(/\u00a0/g,' ').trim();}
function valid(front:string,back:string){return !!front.trim()&&!!back.trim()&&front.length<=FIELD&&back.length<=FIELD;}
export function parseDelimitedRows(text:string,sep:string,strict=sep===','||sep===';'):string[][]{
 const rows:string[][]=[];let row:string[]=[],cell='',quoted=false,closed=false;
 const endCell=()=>{row.push(cell);cell='';closed=false;};const endRow=()=>{endCell();if(row.some(v=>v.trim()))rows.push(row);row=[];if(rows.length>MAX+1)throw Error('Допустимо не более 10 000 карточек');};
 for(let i=0;i<text.length;i++){const c=text[i];if(quoted){if(c==='"'){if(text[i+1]==='"'){cell+='"';i++;}else{quoted=false;closed=true;}}else cell+=c;continue;}
 if(text.startsWith(sep,i)){endCell();i+=sep.length-1;continue;}if(c==='\n'||c==='\r'){if(c==='\r'&&text[i+1]==='\n')i++;endRow();continue;}
 if(closed)throw Error('Некорректное поле: символ после закрывающей кавычки');if(c==='"'&&!cell){quoted=true;}else {if(strict&&c==='"')throw Error('Кавычка внутри неэкранированного поля');cell+=c;}}
 if(quoted)throw Error('Некорректное поле: незакрытая кавычка');if(row.length||cell||closed)endRow();return rows;
}
function metadata(raw:string){let body=raw.replace(/^\uFEFF/,'');const headers:Record<string,string>={};let anki=false;while(/^\s*#(?:separator|html|tags column|deck column|notetype column|guid column|columns|deck|notetype|tags)\s*:/i.test(body)){const end=body.indexOf('\n');const line=end<0?body:body.slice(0,end);const match=line.trimStart().match(/^#([^:]+):(.*)$/);if(!match)break;headers[normalized(match[1])]=match[2].replace(/\r$/,'');anki=true;body=end<0?'':body.slice(end+1);}return {body,headers,anki};}
function headerSeparator(s:string){const map:Record<string,string>={tab:'\t',comma:',',semicolon:';',space:' ',pipe:'|',colon:':'};return map[normalized(s)]??s;}
function chooseRows(body:string,ext:string,forced?:string){if(forced){if(!forced||forced.length>20)throw Error('Неподдерживаемый разделитель');return parseDelimitedRows(body,forced);}
 const candidates=ext==='tsv'?['\t']:ext==='csv'?[',',';','\t']:['\t','/////',' - ',';','|',','];let best:string[][]|undefined,bestScore=-Infinity;
 for(const sep of candidates){try{let rows:string[][];try{rows=parseDelimitedRows(body,sep);}catch(e){if(ext!=='txt'||(sep!=='\t'&&sep!=='/////'))throw e;rows=body.split(/\r?\n/).filter(l=>l.trim()).map(l=>l.split(sep));}if(!rows.length||rows[0].length<2||rows[0].length>100)continue;const width=rows[0].length;const good=rows.filter(r=>r.length===width).length;if(good!==rows.length)continue;if(ext==='txt'&&rows.length<2&&sep!=='\t'&&sep!=='/////')continue;const score=(sep==='\t'?100:sep==='/////'?90:0)+(width===2?20:5)+Math.min(rows.length,10);if(score>bestScore){best=rows;bestScore=score;}}catch{/* Try other separators. */}}
 if(ext==='txt'&&!/[\r\n]/.test(body.trim())&&body.includes(';')){for(const sep of ['\t',' - ', ',']){try{const rows=body.trim().split(';').filter(v=>v.trim()).map(v=>parseDelimitedRows(v,sep));if(rows.length>1&&rows.every(r=>r.length===1&&r[0].length===2&&r[0].every(v=>v.trim())))return rows.map(r=>r[0]);}catch{/* not Quizlet */}}}
 if(!best)throw Error('Не удалось определить разделитель или число столбцов непостоянно');return best;}
export function parseTable(raw:string,ext='csv',mapping?:{front:number;back:number}):ParseResult{
 const {body,headers,anki}=metadata(raw);const sep=headers.separator!==undefined?headerSeparator(headers.separator):undefined;
 const rows=chooseRows(anki?body.replace(/^(?:#[^\r\n]*\r?\n)+/,''):body,ext,sep);if(!rows.length)return {pairs:[],warnings:[]};const irregular=rows.some(r=>r.length!==rows[0].length);if(irregular&&!anki)throw Error('Число столбцов непостоянно');if(!anki&&ext==='txt'&&rows[0].length===3&&rows.every(r=>/^\d+$/.test(r[2].trim())&&r[1].includes(';')))throw Error('Это тест с вариантами ответа и индексом правильного ответа, а не набор готовых карточек.');
 let names=headers.columns!==undefined?parseDelimitedRows(headers.columns,sep||'\t')[0]||[]:[];
 const special=new Set(['tags column','deck column','notetype column','guid column'].map(k=>Number(headers[k])-1).filter(n=>Number.isInteger(n)&&n>=0));
 let start=0;if(!names.length&&rows[0].some(v=>FRONT.includes(normalized(v)))&&rows[0].some(v=>BACK.includes(normalized(v)))){names=rows[0];start=1;}
 let f=names.findIndex((v,i)=>!special.has(i)&&FRONT.includes(normalized(v))),b=names.findIndex((v,i)=>!special.has(i)&&BACK.includes(normalized(v)));
 const regular=Array.from({length:rows[0].length},(_,i)=>i).filter(i=>!special.has(i));if(f<0)f=regular[0]??-1;if(b<0||b===f)b=regular.find(i=>i!==f)??-1;
 if(mapping){f=mapping.front;b=mapping.back;}
 if(f===b||!regular.includes(f)||!regular.includes(b))throw Error('Выберите два разных поля вопроса и ответа');
 const warnings:string[]=[];if(irregular)warnings.push('Anki: число полей в записях отличается; отсутствующие поля считаются пустыми, лишние не используются.');if(rows[0].length>2||special.size)warnings.push(`Используются столбцы ${f+1} и ${b+1}; остальные поля, теги и коллекции не импортируются.`);
 if(rows.length-start>MAX)throw Error('Допустимо не более 10 000 карточек');
 const pairs:Pair[]=[];let media=false,cloze=false;
 for(let i=start;i<rows.length;i++){const r=rows[i];let front=r[f]??'',back=r[b]??'';cloze ||= /\{\{c\d+::/i.test(front+' '+back);const plain=(front+' '+back).replace(/```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`]*`/g,'');const html=normalized(headers.html||'')==='true'||(headers.html===undefined&&start===0&&ext!=='csv'&&/<(?:br\b|\/?(?:b|strong|i|em|div|p|a|span|img)\b)/i.test(plain));if(html){media ||= /<img\b|\[sound:/i.test(front+' '+back);front=htmlToCard(front);back=htmlToCard(back);}else{media ||= /\[sound:/i.test(front+' '+back);front=front.replace(/\[sound:[^\]]+\]/gi,'[аудио не перенесено]');back=back.replace(/\[sound:[^\]]+\]/gi,'[аудио не перенесено]');}
 if(!valid(front,back)){if(ext==='csv'&&!anki&&rows[0].length===2)throw Error(`Некорректная запись ${i+1}: нужны два непустых поля`);warnings.push(`Запись ${i+1}: пустое или слишком длинное поле, пропущено`);continue;}pairs.push({front,back});}
 if(media)warnings.push('Изображения и аудио из Anki не переносятся.');if(cloze)warnings.push('Cloze: шаблоны с пропусками не преобразуются в специальные карточки.');if(!pairs.length)throw Error('Нет полных пар вопрос — ответ');return {pairs,warnings,...(regular.length>2?{table:{options:regular.map(index=>({index,label:names[index]||`Столбец ${index+1}`})),front:f,back:b,remap:(front:number,back:number)=>parseTable(raw,ext,{front,back})}}:{})};
}
export function parseJsonCards(raw:string):Pair[]{const data=JSON.parse(raw.replace(/^\uFEFF/,''));const list=Array.isArray(data)?data:data?.cards;if(!Array.isArray(list)||list.length>MAX)throw Error('Ожидается список карточек (до 10 000)');return list.map((c,i)=>{const front=c?.front??c?.question??c?.term,back=c?.back??c?.answer??c?.definition;if(typeof front!=='string'||typeof back!=='string'||!valid(front,back))throw Error(`Некорректная карточка №${i+1}`);return {front:front.trim(),back:back.trim()};});}
function parseHeadingCards(raw:string):ParseResult{
 const lines=raw.replace(/^\uFEFF/,'').replace(/\r\n?/g,'\n').split('\n');const candidates:{i:number;level:number;front:string}[]=[];let fence='';
 for(let i=0;i<lines.length;i++){const fm=lines[i].match(/^ {0,3}(`{3,}|~{3,})/);if(fm){if(!fence)fence=fm[1][0];else if(fm[1][0]===fence)fence='';continue;}if(fence)continue;const m=lines[i].match(/^ {0,3}(#{2,6})\s+(.+?)\s*#*\s*$/);if(m&&(/\?\s*$/.test(m[2])||/^\d+[.)]\s+/.test(m[2])))candidates.push({i,level:m[1].length,front:m[2].replace(/^\d+[.)]\s+/,'')});}
 if(candidates.length<2)return {pairs:[],warnings:[]};const counts=new Map<number,number>();for(const c of candidates)counts.set(c.level,(counts.get(c.level)||0)+1);const level=[...counts].sort((a,b)=>b[1]-a[1])[0][0];const pairs:Pair[]=[],warnings:string[]=['Markdown: вопросы определены по заголовкам. Проверьте предпросмотр.'];
 for(const c of candidates.filter(x=>x.level===level)){let j=c.i+1;while(j<lines.length&&!new RegExp(`^ {0,3}#{1,${level}}\\s+`).test(lines[j]))j++;const back=lines.slice(c.i+1,j).join('\n').trim();if(valid(c.front,back))pairs.push({front:c.front,back});else warnings.push(`Строка ${c.i+1}: вопрос без полного ответа пропущен`);}
 if(pairs.length>MAX)throw Error('Допустимо не более 10 000 карточек');return {pairs,warnings};
}
export function parseCardFile(raw:string,ext:string):ParseResult{
 ext=ext.toLowerCase();if(ext==='json')return {pairs:parseJsonCards(raw),warnings:[]};if(ext==='csv'||ext==='tsv'||/^\uFEFF?\s*#(?:separator|html|columns|deck|notetype|tags column|deck column|notetype column|guid column):/i.test(raw)||/^\s*#(?:separator|html|columns|deck|notetype|tags column|deck column|notetype column|guid column):/i.test(raw))return parseTable(raw,ext);
 if(!['txt','md','markdown'].includes(ext))throw Error('Импорт готовых карточек: TXT, MD, CSV, TSV, JSON. Документы Word используйте в генерации через ИИ.');
 const qa=parseQA(raw);if(qa.pairs.length){if(qa.pairs.length>MAX)throw Error('Допустимо не более 10 000 карточек');return qa;}
 if(ext==='md'||ext==='markdown'){const h=parseHeadingCards(raw);if(h.pairs.length)return h;}
 if(ext==='txt'){try{return parseTable(raw,ext);}catch{/* No recognised structured format. */}}return {...qa,warnings:[...qa.warnings.slice(0,100),'Нет распознаваемой структуры карточек. Для конспектов используйте генерацию через ИИ.']};
}
const quote=(s:string)=>'"'+s.replace(/"/g,'""')+'"';
function spreadsheet(s:string){return quote(/^[\s\uFEFF]*[=+\-@]/.test(s)?"'"+s:s);}
function escapeHTML(s:string){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');}
// Preserve LaTeX delimiters and basic Markdown formatting in Anki's HTML text export.
function ankiField(s:string){const {markdown,formulas}=protectMath(s);let t=escapeHTML(markdown);const fragments:string[]=[];let prefix='CARDSCODEPLACE';while(t.includes(prefix))prefix+='X';const stash=(value:string)=>prefix+(fragments.push(value)-1)+'END';
 t=t.replace(/(`{3,}|~{3,})[^\n]*\n([\s\S]*?)\n\1(?=\s|$)/g,(_m,_f,v)=>stash('<pre><code>'+v+'</code></pre>')).replace(/`([^`\n]+)`/g,(_m,v)=>{const formula=formulas.get(v);return stash(formula?(formula.display?'\\[':'\\(')+escapeHTML(formula.tex)+(formula.display?'\\]':'\\)'):'<code>'+v+'</code>');});
 t=t.replace(/\*\*([^*\n]+)\*\*/g,'<b>$1</b>').replace(/(^|[^*])\*([^*\n]+)\*/g,'$1<i>$2</i>').replace(/\r\n?|\n/g,'<br>').replace(/\t/g,'&#9;');return t.replace(new RegExp(prefix+'(\\d+)END','g'),(_m,i)=>fragments[Number(i)]).replace(/\r\n?|\n/g,'<br>').replace(/\t/g,'&#9;');}

export function formatCardExport(cards:ExportPair[],format:ExportFormat){const pairs=cards.map(({front,back})=>({front,back}));
 if(format==='json')return {data:JSON.stringify({cards:pairs},null,2),mime:'application/json',extension:'json'};
 if(format==='md')return {data:pairs.map(p=>'## Вопрос: '+p.front+'\n## Ответ: '+p.back).join('\n\n'),mime:'text/markdown',extension:'md'};
 if(format==='anki')return {data:['#separator:tab','#html:true','#columns:Front\tBack',...pairs.map(p=>[p.front,p.back].map(s=>quote(ankiField(s))).join('\t'))].join('\n'),mime:'text/plain',extension:'txt'};
 if(format==='quizlet'||format==='tsv')return {data:pairs.map(p=>[p.front,p.back].map(s=>format==='quizlet'?s.replace(/[\t\r\n]+/g,' '):quote(s)).join('\t')).join('\n'),mime:'text/tab-separated-values',extension:format==='quizlet'?'txt':'tsv'};
 if(format==='collections')return {data:'\uFEFF'+['"ID";"ID родителя";"Название";"Путь"',...cards.map(p=>[p.collectionId||'',p.parentId||'',p.name||'',p.collection||''].map(spreadsheet).join(';'))].join('\r\n'),mime:'text/csv',extension:'csv'};
 const tree=format==='csv-tree';return {data:'\uFEFF'+[tree?'"Вопрос";"Ответ";"Коллекция";"ID коллекции"':'"Вопрос";"Ответ"',...cards.map(p=>[p.front,p.back,...(tree?[p.collection||'',p.collectionId||'']:[])].map(spreadsheet).join(';'))].join('\r\n'),mime:'text/csv',extension:'csv'};
}
