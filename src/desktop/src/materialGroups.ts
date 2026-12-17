import {MAX_IMAGES} from './batches';
import type {SelectedFile} from './material';
export const extOf=(f:File)=>f.name.split('.').pop()?.toLowerCase()||'';
export const isPhoto=(f:File)=>['jpg','jpeg','png','webp'].includes(extOf(f));
export type MaterialGroup={files:SelectedFile[];text:string;label:string};
// Identical for cloud and direct providers. A photo group is also the cloud quota unit.
export function materialGroups(files:SelectedFile[],text:string):MaterialGroup[]{
 if(text.trim())return [{files:[],text,label:'Текст'}];
 const groups:MaterialGroup[]=[];
 for(const f of files){const last=groups.at(-1);
  if(isPhoto(f.file)&&last&&last.files.length<MAX_IMAGES&&last.files.every(x=>isPhoto(x.file))){last.files.push(f);last.label=last.files.map(x=>x.file.name).join(', ');}
  else groups.push({files:[f],text:'',label:f.file.name});
 }
 return groups;
}
export function groupNames(groups:MaterialGroup[]):string[]{return groups.flatMap(g=>g.files.length?g.files.map(f=>f.file.name):[g.label]);}
export function packetLabel(units:{sourceName?:string}[],fallback:string){const names=[...new Set(units.flatMap(u=>u.sourceName?[u.sourceName]:[]))];return names.length?names.join(', '):fallback;}
