import {describe,it,expect} from 'vitest';
import katex from 'katex';
import {protectMath} from './mathMarkup';
const math=(source:string)=>Array.from(protectMath(source).formulas.values());
describe('formula rendering',()=>{
 it('renders the reported formulas and escaped subscript',()=>{
  const source=String.raw`$W_1(s) = \frac{Y}{X}$

$W_0(s) = \frac{Y}{X - W_k \cdot Y}$.

**Какие параметры получаются с $T_0$ и $k_0$?**
Скорректированное звено: $k_1 = \frac{1}{1+k\_{oc}}$ и $T_1 = \frac{T_0}{1+k\_{oc}}$`;
  const result=protectMath(source);const formulas=[...result.formulas.values()];
  expect(formulas).toHaveLength(6);expect(formulas[4].tex).toContain('k_{oc}');
  expect(result.markdown).toContain('**Какие параметры');
  for(const f of formulas)expect(katex.renderToString(f.tex,{throwOnError:true,trust:false})).toContain('class="katex"');
 });
 it('supports all four delimiter styles and escaped imports',()=>{
  const expressions=math(String.raw`$a$ $$b$$ \(c\) \[d\] \$e\$ \\(f\\) \\[g\\]`);
  expect(expressions.map(x=>x.tex)).toEqual(['a','b','c','d','e','f','g']);
  expect(expressions.map(x=>x.display)).toEqual([false,true,false,true,false,false,true]);
 });
 it('preserves code and currency',()=>{
  const text='`$x$`\n```python\nprint("$y$")\n```\n~~~\n$z$\n~~~\nЦена $5 или $10.';
  const result=protectMath(text);expect(result.markdown).toBe(text);expect(result.formulas.size).toBe(0);
 });
 it('repairs extra command escape without modifying matrix row breaks',()=>{
  expect(math(String.raw`$\\frac{a}{b}$`)[0].tex).toBe(String.raw`\frac{a}{b}`);
  const matrix=String.raw`\begin{matrix} a & b \\ c & d \end{matrix}`;
  expect(math('$$'+matrix+'$$')[0].tex).toBe(matrix);
 });
 it('does not swallow incomplete math or change original source',()=>{
  const input='Текст $x без окончания';expect(protectMath(input).markdown).toBe(input);
  const f=math(String.raw`$k\_{oc}$`)[0];expect(f.source).toBe(String.raw`$k\_{oc}$`);
 });
});
