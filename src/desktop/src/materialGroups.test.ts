import {describe,it,expect} from 'vitest';
import {materialGroups,groupNames,packetLabel} from './materialGroups';
import {recognizedUnits} from './material';
import {vlmSize,MAX_VLM_PIXELS} from './imageSizing';
import {adaptivePackets,packet,splitUnits,type ContextProfile,type PreparedUnit} from './contextBudget';
import type {SelectedFile} from './material';
const f=(name:string):SelectedFile=>({file:{name} as File,visual:false});
const photos=Array.from({length:22},(_,i)=>f(`photo_${i+1}.jpg`));
const p:ContextProfile={context_length:49152,max_output:32768,reasoning_budget:2048,overhead:{text:4000,ocr:5000,vlm:5000,vlm_history:5000,ocr_history:5000}};
async function pack(units:PreparedUnit[],profile=p){async function* source(){yield*units;}const out:PreparedUnit[][]=[];for await(const u of adaptivePackets(source(),profile,()=>[],()=>1))out.push(u);return out;}
describe('Photo and document grouping',()=>{
 it('groups 22 adjacent photos in five groups, preserving original order and names',()=>{const groups=materialGroups(photos,'');expect(groups.map(g=>g.files.length)).toEqual([5,5,5,5,2]);expect(groupNames(groups)).toEqual(photos.map(x=>x.file.name));});
 it('never groups adjacent documents or photos across a document',()=>{const groups=materialGroups([f('a.jpg'),f('x.pdf'),f('b.jpg'),f('c.png'),f('y.docx'),f('z.pdf')],'');expect(groups.map(g=>g.files.map(x=>x.file.name))).toEqual([['a.jpg'],['x.pdf'],['b.jpg','c.png'],['y.docx'],['z.pdf']]);expect(groupNames(groups.slice(2))).toEqual(['b.jpg','c.png','y.docx','z.pdf']);});
 it('treats typed text as its own material',()=>{expect(materialGroups(photos,'text')).toEqual([{files:[],text:'text',label:'Текст'}]);});
 it('uses the real source names in split packets and only one name for a multipage PDF',()=>{const units=[{text:'abc',ocr_text:'',recognized:false,sourceName:'p.pdf'},{text:'def',ocr_text:'',recognized:false,sourceName:'p.pdf'}];expect(packetLabel(units,'fallback')).toBe('p.pdf');expect(packetLabel(splitUnits([{...units[0],sourceName:'a.jpg'},{...units[1],sourceName:'b.png'}])![1],'fallback')).toBe('b.png');});
 it('forwards only the resized VLM image, not the OCR original',()=>{const raw={photo:true,label:'a.jpg',units:[{text:'',image:'ORIGINAL',vlmImage:'RESIZED',label:'a.jpg',sourceName:'a.jpg'}]};const v=recognizedUnits(raw,['recognized'],'vlm');expect(packet(v)).toEqual({text:'',ocr_text:'[a.jpg]\nrecognized',images:['RESIZED'],mode:'vlm'});expect(packet(recognizedUnits(raw,['recognized'],'ocr')).images).toEqual([]);expect(v[0].sourceName).toBe('a.jpg');});
 it('keeps extracted PDF text and OCR text with its page image',()=>{const raw={photo:false,label:'a.pdf',units:[{text:'[Страница 1]\ntext layer',image:'OCR_ORIGINAL',vlmImage:'PAGE',label:'a.pdf, страница 1',sourceName:'a.pdf'}]};expect(packet(recognizedUnits(raw,['OCR text'],'vlm'))).toEqual({text:'[Страница 1]\ntext layer',ocr_text:'[a.pdf, страница 1]\nOCR text',images:['PAGE'],mode:'vlm'});});
 it('does not silently drop a photo with no OCR text',()=>{const raw={photo:true,label:'a.jpg',units:[{text:'',image:'OCR',vlmImage:'VLM',sourceName:'a.jpg'}]};expect(()=>recognizedUnits(raw,[''],'ocr')).toThrow('a.jpg');expect(packet(recognizedUnits(raw,[''],'vlm')).images).toEqual(['VLM']);});
 it('respects context, splitting a five-photo group if necessary',async()=>{const units=photos.slice(0,5).map(x=>({text:'',ocr_text:'short recognized text',image:'data:'+x.file.name,recognized:true,sourceName:x.file.name}));const roomy=await pack(units);expect(roomy.map(u=>u.length)).toEqual([5]);const tight=await pack(units,{...p,context_length:16384});expect(tight.length).toBeGreaterThan(1);expect(tight.flat().map(u=>u.sourceName)).toEqual(units.map(u=>u.sourceName));expect(tight.every(u=>u.length<=5)).toBe(true);});
 it('keeps OCR-only documents independent of the five-image VLM cap',async()=>{const units=Array.from({length:12},(_,i)=>({text:'',ocr_text:`page ${i}`,recognized:true,sourceName:'a.pdf'}));const r=await pack(units);expect(r).toHaveLength(1);expect(packet(r[0]).images).toEqual([]);expect(packetLabel(r[0],'fallback')).toBe('a.pdf');});
});
describe('VLM image sizes',()=>{
 it('downscales landscape and portrait photos to at most 2MP',()=>{for(const [w,h] of [[4000,3000],[3000,4000],[6000,4000],[5000,5000]]){const s=vlmSize(w,h);expect(s.width*s.height).toBeLessThanOrEqual(MAX_VLM_PIXELS);expect(Math.abs(s.width/s.height-w/h)).toBeLessThan(.005);}});
 it('upscales a small image, preserving aspect ratio',()=>{expect(vlmSize(320,240)).toEqual({width:1024,height:768});expect(vlmSize(500,1000)).toEqual({width:768,height:1536});});
 it('does not resize an already suitable image',()=>{expect(vlmSize(1200,1000)).toEqual({width:1200,height:1000});});
 it('bounds panoramic or extreme inputs',()=>{const s=vlmSize(16000,200);expect(Math.max(s.width,s.height)).toBeLessThanOrEqual(4096);expect(s.width*s.height).toBeLessThanOrEqual(MAX_VLM_PIXELS);expect(s.height).toBeGreaterThan(0);});
});
