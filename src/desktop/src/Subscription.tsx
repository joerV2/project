import {useEffect,useRef,useState} from 'react';
import {get} from './api';
import {Modal} from './Modal';
import type {Account} from './types';

type Plan='free'|'plus'|'pro';
type Period={plan:Plan;starts_at:string|null;expires_at:string;active:boolean};
type Status={subscription:Plan;subscription_expires_at:string|null;subscription_periods:Period[];daily_limit:number;remaining_tokens:number;reset_at:string;reserved_tokens:number;available_tokens:number;debt_tokens?:number;next_day_tokens?:number};
const label=(p:Plan)=>({free:'FREE',plus:'Plus',pro:'Pro'})[p];
const date=(s:string)=>new Date(s).toLocaleString('ru-RU');
const fmt=(n:number)=>n.toLocaleString('ru-RU');
function durationText(start:string|number,end:string){
 const a=new Date(start),b=new Date(end);if(!Number.isFinite(+a)||!Number.isFinite(+b)||b<=a)return '0 минут';
 const unit=(n:number,forms:string[])=>n+' '+forms[n%100>=11&&n%100<=14?2:n%10===1?0:n%10>=2&&n%10<=4?1:2];
 const addMonths=(n:number)=>{const d=new Date(+a),day=d.getUTCDate();d.setUTCDate(1);d.setUTCMonth(d.getUTCMonth()+n);const last=new Date(+d);last.setUTCMonth(last.getUTCMonth()+1,0);d.setUTCDate(Math.min(day,last.getUTCDate()));return d;};
 let months=(b.getUTCFullYear()-a.getUTCFullYear())*12+b.getUTCMonth()-a.getUTCMonth();if(addMonths(months)>b)months--;
 let minutes=Math.floor((+b-+addMonths(months))/60000),days=Math.floor(minutes/1440),hours=Math.floor(minutes%1440/60);minutes%=60;
 const join=(x:string,y:string)=>[x,y].filter(Boolean).join(' ');
 if(months>=12)return join(unit(Math.floor(months/12),['год','года','лет']),months%12?unit(months%12,['месяц','месяца','месяцев']):'');
 if(months)return join(unit(months,['месяц','месяца','месяцев']),days?unit(days,['день','дня','дней']):'');
 if(days)return join(unit(days,['день','дня','дней']),hours?unit(hours,['час','часа','часов']):'');
 if(hours)return join(unit(hours,['час','часа','часов']),minutes?unit(minutes,['минута','минуты','минут']):'');
 return minutes?unit(minutes,['минута','минуты','минут']):'Меньше минуты';
}
export function Subscription({account,onClose,onAccount}:{account:Account;onClose:()=>void;onAccount:(a:Account)=>void}){
 const [status,setStatus]=useState<Status|null>(null),[error,setError]=useState('');
 const callback=useRef(onAccount);callback.current=onAccount;const accountRef=useRef(account);accountRef.current=account;
 useEffect(()=>{let active=true,running=false;async function refresh(){if(running)return;running=true;try{const s=await get<Status>('/subscriptions/me?include_purchases=false',account.token);if(!active)return;setStatus(s);setError('');if(accountRef.current.subscription!==s.subscription||accountRef.current.subscription_expires_at!==s.subscription_expires_at)callback.current({...accountRef.current,subscription:s.subscription,subscription_expires_at:s.subscription_expires_at});}catch(e){if(active)setError(e instanceof Error?e.message:String(e));}finally{running=false;}}void refresh();const timer=setInterval(()=>void refresh(),15000);return()=>{active=false;clearInterval(timer);};},[account.token]);
 return <Modal title="Подписка" onClose={onClose} wide>
 {error&&<p className="error-box" role="alert">{error}</p>}
 {status?<><h3>Текущий тариф: {label(status.subscription)}</h3>{(status.subscription_periods||[]).map(p=><div key={p.plan}><strong>{label(p.plan)}: {durationText(p.active?Date.now():p.starts_at||Date.now(),p.expires_at)}</strong><p className="muted">{p.active?'Действует до '+date(p.expires_at):'Начнётся '+date(p.starts_at||p.expires_at)}</p></div>)}
 {status.subscription!=='free'?<><strong>{status.subscription==='pro'?'Лимит долгого размышления':'Дневной лимит токенов'}</strong><p>Осталось: {fmt(status.remaining_tokens)} / {fmt(status.daily_limit)} токенов</p><progress aria-label="Оставшиеся токены" style={{width:'100%'}} value={Math.max(0,status.remaining_tokens)} max={status.daily_limit||1}/>{status.reserved_tokens>0&&<p className="muted">Зарезервировано: {fmt(status.reserved_tokens)} · Доступно: {fmt(status.available_tokens)}</p>}<p className="muted">Пополнение: {date(status.reset_at)}</p></>:<p>Облачный ИИ недоступен.</p>}</>:!error&&<p>Загрузка сведений о подписке…</p>}
 </Modal>;
}
