export type Kind = 'deck' | 'card';
export interface RecordData {
  id: string; kind: Kind; name: string; parent_id: string | null; deck_id: string | null;
  front: string; back: string; deleted: boolean; version: number; revision: number;
  created_at: string; updated_at: string;
}
export interface LocalRecord extends RecordData { dirty: boolean; stamp: string; conflict?: { reason: string; record: RecordData | null } }
export interface Snapshot { cursor: number; records: LocalRecord[] }
export interface Account { user_id: string; email: string; token: string; subscription?: string; subscription_expires_at?: string|null; display_name?: string; avatar?: string|null; card_count?:number; collection_count?:number; deletion_at?:string|null; is_admin?: boolean; created_at?: string | null; last_login_at?: string | null }
export const empty = (): Snapshot => ({cursor:0,records:[]});
export function fresh(kind: Kind, data: Partial<RecordData>): LocalRecord {
  const t = new Date().toISOString();
  return {id:crypto.randomUUID(),kind,name:'',parent_id:null,deck_id:null,front:'',back:'',deleted:false,version:0,revision:0,created_at:t,updated_at:t,dirty:true,stamp:crypto.randomUUID(),...data};
}
export function edit(r: LocalRecord, data: Partial<RecordData>): LocalRecord {
  return {...r,...data,dirty:true,updated_at:new Date().toISOString(),stamp:crypto.randomUUID()};
}
