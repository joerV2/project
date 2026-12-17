import {describe,it,expect} from 'vitest';
import {parseQA} from './parser';
describe('Q&A parser',()=>{
 it('reads Russian, English, multiline and BOM',()=>{expect(parseQA('\uFEFFВопрос: A\r\nОтвет: B\r\nC\r\nQ: D\r\nA: E').pairs).toEqual([{front:'A',back:'B\nC'},{front:'D',back:'E'}]);});
 it('accepts Markdown',()=>{expect(parseQA('## Вопрос\nЧто такое API?\n## Ответ\nИнтерфейс.\n**Вопрос:** DNS?\n**Ответ:** Система имён.').pairs).toHaveLength(2);});
 it('reports incomplete pairs',()=>{const r=parseQA('Текст\nОтвет: сирота\nВопрос: без ответа');expect(r.pairs).toHaveLength(0);expect(r.warnings).toHaveLength(3);});
});
