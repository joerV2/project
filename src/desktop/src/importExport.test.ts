import {describe,it,expect} from 'vitest';
import {parseCSV,exportCards} from './importExport';
import type {LocalRecord} from './types';
describe('CSV import/export',()=>{
 it('reads semicolon CSV including multiline quoted fields',()=>{expect(parseCSV('\uFEFF"Вопрос";"Ответ"\r\n"A; B";"Line 1\r\nLine ""2"""')).toEqual([{front:'A; B',back:'Line 1\r\nLine "2"'}]);});
 it('reads comma CSV',()=>{expect(parseCSV('front,back\n"Q, A","B"')).toEqual([{front:'Q, A',back:'B'}]);expect(parseCSV('"Q; A","B"')).toEqual([{front:'Q; A',back:'B'}]);});
 it('round-trips an exported card',()=>{const a={front:'Что такое граф?',back:'Вершины; рёбра\n"Пример"'} as LocalRecord;expect(parseCSV(exportCards([a],'csv').data)).toEqual([{front:a.front,back:a.back}]);});
 it('rejects malformed or incomplete fields',()=>{for(const t of ['"Q;A','Q;','"Q"x;A'])expect(()=>parseCSV(t)).toThrow();});
 it('supports multi-column import with explicit mapping',()=>{expect(parseCSV('term;definition;example\nQ;A;E')).toEqual([{front:'Q',back:'A'}]);});
});
