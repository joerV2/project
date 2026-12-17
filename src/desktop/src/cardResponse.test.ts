import {describe,it,expect} from 'vitest';
import {parseCards} from './cardResponse';
const cards=[{front:'Формула?',back:String.raw`$\frac{a}{b}\cdot x$`}];
const raw=JSON.stringify({cards});
describe('model response',()=>{
 for(const wrapped of [raw,'```json\n'+raw+'\n```','<think>reason</think>'+raw,'<|channel>thought\nreason<channel|>\n<|channel>final\n'+raw+'<channel|>','<start_of_turn>model\n'+raw+'<end_of_turn>'])it('accepts explicit wrapper '+wrapped.slice(0,20),()=>expect(parseCards(wrapped)).toEqual(cards));
 for(const [s,re] of [['',/пустое итоговое/],['{"cards":[',/синтаксис JSON/],[String.raw`{"cards":[{"front":"Q","back":"\b"}]}`,/недопустимый символ/],[String.raw`{"cards":[{"front":"Q","back":"\cdot"}]}`,/синтаксис JSON/],['{"cards":[{"front":"Q","back":""}]}',/карточка 1, back/],['{}',/массивом cards/]] as const)it('rejects '+s,()=>expect(()=>parseCards(s)).toThrow(re));
});

describe('LaTeX escapes before JSON decoding',()=>{
 const pairs:[string,string][]=[
  [String.raw`$\frac{a}{b}$`,String.raw`$\frac{a}{b}$`],
  [String.raw`$\beta+\theta+\nabla+\right)$`,String.raw`$\beta+\theta+\nabla+\right)$`],
  [String.raw`$$\begin{pmatrix}a&b\\\\c&d\end{pmatrix}$$`,String.raw`$$\begin{pmatrix}a&b\\c&d\end{pmatrix}$$`],
  [String.raw`$\cdot\neq\in\alpha\_\{x\}$`,String.raw`$\cdot\neq\in\alpha\_\{x\}$`],
  [String.raw`\(\frac{1}{2}\)`,String.raw`\(\frac{1}{2}\)`],
  [String.raw`Первая строка\nВторая строка\tX $\frac{a}{b}$`,'Первая строка\nВторая строка\tX '+String.raw`$\frac{a}{b}$`],
  [String.raw`$x=\u03b1$`,'$x=α$'],
  [String.raw`C:\\test\\new; $\\frac{a}{b}$`,String.raw`C:\test\new; $\frac{a}{b}$`],
 ];
 for(const [bad,expected] of pairs)it('repairs '+bad,()=>expect(parseCards('{"cards":[{"front":"Q","back":"'+bad+'"}]}')).toEqual([{front:'Q',back:expected}]));
 it('preserves all 15 cards',()=>{
  const raw='{"cards":['+Array(14).fill('{"front":"Q","back":"A"}').concat(String.raw`{"front":"Q15","back":"$\frac{m}{n}$"}`).join(',')+']}';
  expect(parseCards(raw)).toHaveLength(15);expect(parseCards(raw)[14].back).toBe(String.raw`$\frac{m}{n}$`);
 });
 for(const bad of [String.raw`$\unrecognizedcommand$`,String.raw`$\unknown{a}{b}`,String.raw`$\u000c$`,String.raw`\u0000`,'`'+String.raw`$\frac{a}{b}$`+'`'])it('rejects '+bad,()=>expect(()=>parseCards('{"cards":[{"front":"Q","back":"'+bad+'"}]}')).toThrow());
});

describe('Backspace repair without math delimiters',()=>{
 for(const [bad,expected] of [
  [String.raw`Что такое \beta?`,String.raw`Что такое \beta?`],
  [String.raw`Что такое $\beta?`,String.raw`Что такое $\beta?`],
  [String.raw`\begin{pmatrix}a&b\end{pmatrix}`,String.raw`\begin{pmatrix}a&b\end{pmatrix}`],
  [String.raw`\u0008eta`,String.raw`\beta`],
  ['\x08eta',String.raw`\beta`],
  [String.raw`$\u000crac{a}{b}$`,String.raw`$\frac{a}{b}$`],
  [String.raw`C:\\beta\\foo`,String.raw`C:\beta\foo`],
 ])it('repairs '+bad,()=>expect(parseCards('{"cards":[{"front":"'+bad+'","back":"A"}]}')[0].front).toBe(expected));
 it('keeps 32 cards',()=>{const raw='{"cards":['+Array(31).fill('{"front":"Q","back":"A"}').concat(String.raw`{"front":"Что означает \beta?","back":"A"}`).join(',')+']}';expect(parseCards(raw)).toHaveLength(32);expect(parseCards(raw)[31].front).toBe(String.raw`Что означает \beta?`);});
 for(const bad of [String.raw`\b`,String.raw`\u0008xyz`,String.raw`\u000c`,String.raw`\u0000`,'`'+String.raw`\beta`+'`'])it('rejects '+bad,()=>expect(()=>parseCards('{"cards":[{"front":"'+bad+'","back":"A"}]}')).toThrow());
});
