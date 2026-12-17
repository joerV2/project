import {describe,it,expect} from 'vitest';
import {pack,packPlainText,packRecognized,splitText,nextHistory,MAX_IMAGES} from './batches';
import {generationMessages,composePrompt} from './generationPrompt';
describe('OCR and generation queue',()=>{
 it('splits 11 standalone photos into 5/5/1 without dropping images',()=>{const imgs=Array.from({length:11},(_,i)=>'data:image/jpeg;base64,'+i);const raw=[...pack(imgs.map(image=>({text:'',image})),'Фотографии',true)];expect(raw.map(b=>b.units.length)).toEqual([5,5,1]);expect(raw.flatMap(b=>b.units.map(u=>u.image))).toEqual(imgs);});
 it('preserves every character including unicode',()=>{const text='abc  русский 😀\n'.repeat(5000);const parts=splitText(text,1000);expect(parts.join('')).toBe(text);expect(parts.every(t=>t.length<=1000)).toBe(true);});
 it('uses OCR text but never sends images in OCR mode',()=>{const raw={units:[{text:'',image:'abc',label:'photo 1'},{text:'',image:'def',label:'photo 2'}],label:'photos',photo:true};const r=[...packRecognized(raw,['Привет','English'],'ocr')];expect(r[0].images).toEqual([]);expect(r[0].ocr_text).toContain('Привет');expect(r[0].ocr_text).toContain('English');expect(r[0].mode).toBe('ocr');});
 it('preserves image associations and limits VLM requests',()=>{const raw={units:Array.from({length:5},(_,i)=>({text:'x'.repeat(5000),image:'image'+i,label:'page'+i})),label:'pdf',photo:false};const r=[...packRecognized(raw,raw.units.map((_,i)=>'y'.repeat(6500)+i),'vlm')];expect(r.length>1).toBe(true);expect(r.every(p=>p.images.length<=MAX_IMAGES&&p.text.length+p.ocr_text.length<=15000)).toBe(true);expect(new Set(r.flatMap(p=>p.images)).size).toBe(5);expect(r.map(p=>p.ocr_text).join('')).toContain('y'.repeat(6500));});
 it('bounded textual dialogue without previous images or broken JSON',()=>{let h:ReturnType<typeof nextHistory>=[];for(let i=0;i<10;i++)h=nextHistory(h,'photo'+i+'x'.repeat(4000),JSON.stringify({cards:[{front:'q'+i,back:'a'}]}));expect(h.length<=2).toBe(true);expect(h.reduce((n,t)=>n+t.user.length+t.assistant.length,0)<=12000).toBe(true);const m=generationMessages('system','Подробно',{text:'',ocr_text:'check',mode:'vlm',images:['current'],history:h},{ocr:'OCR',vlm:'VLM'});expect(m[0].role).toBe('system');expect(m.at(-1)?.content).toEqual([{type:'text',text:'Подробно\n\n<material>\n\n</material>\n<ocr>\ncheck\n</ocr>'},{type:'image_url',image_url:{url:'current'}}]);expect(m.slice(1,-1).every(x=>typeof x.content==='string')).toBe(true);});
});

describe('Conditional prompt modules',()=>{
 const a={ocr:'OCR MODULE',vlm:'VLM MODULE'};
 it('does not append visual instructions to plain text',()=>{const p=composePrompt('BASE',{text:'text',images:[],mode:'text'},a);expect(p).not.toContain(a.ocr);expect(p).not.toContain(a.vlm);});
 it('loads only OCR for text-only recognition',()=>{const p=composePrompt('BASE',{text:'',images:[],mode:'ocr',ocr_text:'text'},a);expect(p).toContain(a.ocr);expect(p).not.toContain(a.vlm);});
 it('loads OCR then VLM for images',()=>{const p=composePrompt('BASE',{text:'',images:['image'],mode:'vlm',ocr_text:'text'},a);expect(p.endsWith('OCR MODULE\n\nVLM MODULE')).toBe(true);});
 it('only adds history instructions for continued requests',()=>{const p=composePrompt('BASE',{text:'text',images:[],history:[{user:'previous',assistant:'{"cards":[]}'}]},a);expect(p).toContain('История предыдущих фотографий');});
});

describe('Text-only document regression',()=>{
 it('keeps 48000 characters in one request through both batching stages',()=>{const text='abc '.repeat(12000);const raw=[...packPlainText(text,'docx')];expect(raw.length).toBe(1);const prepared=[...packRecognized(raw[0],[],'ocr')];expect(prepared).toEqual([{text,images:[],ocr_text:'',mode:'text'}]);});
 it('splits only beyond original API limit without dropping characters',()=>{const text='abc русский 😀\n'.repeat(20000);const raw=[...packPlainText(text,'pdf')];const prepared=raw.flatMap(b=>[...packRecognized(b,[],'vlm')]);expect(prepared.length).toBeGreaterThan(1);expect(prepared.every(b=>b.text.length<=180000)).toBe(true);expect(prepared.map(b=>b.text).join('')).toBe(text);});
});
