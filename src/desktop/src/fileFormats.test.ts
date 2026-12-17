import {describe,it,expect} from 'vitest';
import {parseCardFile,formatCardExport} from './fileFormats';
const pair={front:'Граф $x_1$',back:'**Вершины**\nРёбра; "пример"'};
describe('Card file compatibility',()=>{
 for(const format of ['csv','tsv','json','md'] as const)it(`round-trips ${format}`,()=>{const out=formatCardExport([pair],format);expect(parseCardFile(out.data,out.extension).pairs).toEqual([pair]);});
 it('reads Anki headers and HTML with extra tags',()=>{expect(parseCardFile('#separator:tab\n#html:true\n#tags column:3\nA\t"<b>B</b><br>строка"\ttag','txt').pairs).toEqual([{front:'A',back:'**B**\nстрока'}]);});
 it('ignores executable foreign HTML',()=>{expect(parseCardFile('#separator:tab\n#html:true\nQ\t<script>alert(1)</script><b>safe</b>','txt').pairs[0].back).toBe('**safe**');});
 it('maps more than two columns',()=>{const r=parseCardFile('term;definition;example\nQ;A;E','csv');expect(r.table?.remap(0,2).pairs).toEqual([{front:'Q',back:'E'}]);});
 it('reads Quizlet text',()=>{for(const t of ['apple\tяблоко\npear\tгруша','apple/////яблоко\npear/////груша','apple - яблоко;pear - груша'])expect(parseCardFile(t,'txt').pairs).toEqual([{front:'apple',back:'яблоко'},{front:'pear',back:'груша'}]);});
 it('produces Anki text with MathJax delimiters',()=>{const r=formatCardExport([pair],'anki');expect(r.data).toContain('#html:true');expect(r.data).toContain('\\(x_1\\)');expect(parseCardFile(r.data,'txt').pairs[0].back).toBe(pair.back);});
 it('flattens newlines for Quizlet only',()=>{expect(formatCardExport([pair],'quizlet').data).not.toContain('\n');});
 it('exports paths and identifiers',()=>{expect(formatCardExport([{...pair,collection:'Root / Child',collectionId:'id1'}],'csv-tree').data).toContain('"Root / Child";"id1"');expect(formatCardExport([{front:'',back:'',name:'Child',collection:'Root / Child',collectionId:'id1',parentId:'root'}],'collections').data).toContain('"id1";"root";"Child";"Root / Child"');});
 it('does not import ordinary notes or Word as finished cards',()=>{expect(parseCardFile('Обычный конспект без пар','txt').pairs).toHaveLength(0);expect(()=>parseCardFile('x','docx')).toThrow();});
 it('accepts known alternative JSON field names',()=>{expect(parseCardFile('[{"term":"A","definition":"B"}]','json').pairs).toEqual([{front:'A',back:'B'}]);});
 it('recognises question headings',()=>{expect(parseCardFile('### A?\nB\n### C?\nD','md').pairs).toHaveLength(2);});
});
