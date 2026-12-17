"""Outbound-only LM Studio worker. No inbound port, no SSH, no remote tool execution."""
import argparse, asyncio, json, os, sys, time, threading, uuid, re, ipaddress
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
import httpx

class Cancelled(Exception): pass
class StreamReader:
    def __init__(self,phase): self.phase=phase; self.parts=[]; self.size=0; self.finish=None; self.tools=False; self.mode='generating'; self.last=None; self.head=''; self.completion_tokens=None; self.reasoning_tokens=None; self.prompt_tokens=None
    def status(self,p):
        if p!=self.last:self.phase(p);self.last=p
    def feed(self,data):
        if data.get('error'):
            if is_context_error(data['error']): raise RuntimeError('Недостаточно контекста модели (context_length_exceeded)')
            raise RuntimeError('LLM вернула ошибку потока')
        usage=data.get('usage')
        if isinstance(usage,dict):
            prompt=usage.get('prompt_tokens')
            if type(prompt) is int and prompt>=0: self.prompt_tokens=prompt
            n=usage.get('completion_tokens')
            if type(n) is int and n>=0: self.completion_tokens=n
            details=usage.get('completion_tokens_details')
            if isinstance(details,dict):
                reasoning=details.get('reasoning_tokens')
                if type(reasoning) is int and reasoning>=0: self.reasoning_tokens=reasoning
        for choice in data.get('choices',[])[:1]:
            d=choice.get('delta') or choice.get('message') or {}; self.finish=choice.get('finish_reason') or self.finish
            if d.get('tool_calls') or d.get('function_call'):
                self.tools=True; self.status('preparing')
            if d.get('reasoning_content') or d.get('reasoning') or d.get('thinking'): self.status('thinking')
            content=d.get('content') or ''
            if isinstance(content,list):
                content=''.join(x.get('text','') for x in content if isinstance(x,dict) and x.get('type') in ('text','output_text'))
            if not isinstance(content,str):return
            if content:
                self.size+=len(content)
                if self.size>2_000_000:raise RuntimeError('Ответ слишком большой')
                self.parts.append(content)
                # In-band legacy thought markers can be split between chunks.
                self.head=(self.head+content)[-256:]
                if re.search(r'<(?:think|analysis|reasoning)>|<\|channel>thought|<\|channel\|>analysis',self.head,re.I) and not re.search(r'</(?:think|analysis|reasoning)>|<channel\|>|<\|channel\|>final',self.head,re.I):self.mode='thinking'
                if re.search(r'</(?:think|analysis|reasoning)>|<channel\|>|<\|channel\|>final',self.head,re.I):self.mode='generating'
                self.status(self.mode)
    def result(self):
        if self.finish=='length': raise RuntimeError('Модель достигла лимита генерации (finish_reason=length)')
        if self.finish in ('content_filter','tool_calls','function_call') or self.tools: raise RuntimeError('Модель остановилась до готового JSON (лимит или вызов неподдерживаемого инструмента).')
        if self.finish is None: raise RuntimeError('Поток оборвался до завершения генерации')
        return ''.join(self.parts)

def is_context_error(value):
    v=str(value).lower()
    return any(x in v for x in ('context_length_exceeded','context window','context length','context size','context overflow','n_ctx','too many tokens','prompt is too long','exceeds the available context'))

def effective_context(item, role, settings):
    if item.get('instances'):
        # execute() uses the first loaded instance, not the architecture maximum.
        n=(item['instances'][0].get('config') or {}).get('context_length')
        return n if type(n) is int and 1024<=n<=1048576 else None
    n=49152 if role=='smart' else int(settings.get('context_length',32768))
    maximum=(item.get('native') or {}).get('max_context_length')
    return min(n,maximum) if type(maximum) is int and maximum>=1024 else n

def validate_url(value, *, local=False):
    value=value.strip().rstrip('/')
    if local and value.endswith('/api/v1'): value=value[:-7]
    elif local and value.endswith('/v1'): value=value[:-3]
    u=urlsplit(value)
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise ValueError('Некорректный адрес сервера')
    if local:
        # LM Studio must be reachable on this PC. Never send local credentials to a public host.
        try: loop=ipaddress.ip_address(u.hostname).is_loopback
        except ValueError: loop=u.hostname=='localhost'
        if not loop or u.path: raise ValueError('LM Studio: укажите локальный адрес, например http://127.0.0.1:1234')
    elif u.scheme!='https' and u.hostname not in ('127.0.0.1','localhost','::1'):
        raise ValueError('Публичный API должен использовать HTTPS')
    if not local and u.path.rstrip('/')!='/api': raise ValueError('Адрес API проекта должен оканчиваться на /api')
    return value


def select_models(models, configured):
    result={}
    for role in ('fast','smart'):
        wanted=str(configured.get(role) or '').strip()
        if not wanted or len(wanted)>512: continue
        matches=[]
        for m in models:
            if not isinstance(m,dict) or m.get('type')!='llm': continue
            instances=[i for i in (m.get('loaded_instances') or []) if isinstance(i,dict) and isinstance(i.get('id'),str)]
            variants=[v for v in (m.get('variants') or []) if isinstance(v,str)]
            key=m.get('key'); variant=m.get('selected_variant')
            exact=[i for i in instances if i['id']==wanted]
            if wanted not in [key,variant,*variants] and not exact: continue
            if wanted in variants or wanted==variant:
                loaded=instances if wanted==variant else []
                load_id=wanted
            elif wanted==key:
                loaded=instances; load_id=key
            else:
                loaded=exact; load_id=variant or key
            if not isinstance(load_id,str) or not load_id: continue
            matches.append({'id':wanted,'load_id':load_id,'loaded':bool(loaded),'vision':bool((m.get('capabilities') or {}).get('vision')),'instances':loaded,'native':m})
        if len(matches)==1: result[role]=matches[0]
    return result


def list_models(client, lm):
    r=client.get(lm+'/api/v1/models',timeout=5); r.raise_for_status()
    data=r.json(); models=data.get('models') if isinstance(data,dict) else None
    if not isinstance(models,list): raise RuntimeError('LM Studio вернул неожиданный список моделей; требуется REST API v1')
    return models


def check_api(client, api):
    # Existing API 0.2.4 has no auth-only route. The report endpoint authenticates
    # before checking a job; a random nonexistent ID cannot claim a job or register a worker.
    r=client.post(api+'/bridge/jobs/'+str(uuid.uuid4())+'/report',json={'session':uuid.uuid4().hex,'lease':uuid.uuid4().hex,'phase':'preparing'})
    if r.status_code==404:
        try:
            if r.json().get('detail')=='Задание не принадлежит мосту': return
        except (ValueError,AttributeError): pass
    if r.status_code in (401,403): raise RuntimeError('API: неверное имя ИИ-сервера или ключ, либо сервер отключён')
    raise RuntimeError(f'API: проверка протокола не прошла (HTTP {r.status_code})')


def safe_error(e):
    if isinstance(e,httpx.HTTPStatusError): return f'HTTP {e.response.status_code}'
    if isinstance(e,httpx.TimeoutException): return 'Тайм-аут соединения'
    if isinstance(e,httpx.RequestError): return f'Ошибка соединения ({type(e).__name__})'
    if isinstance(e,(ValueError,RuntimeError)): return str(e)[:300]
    return type(e).__name__


def inspect_connections(c):
    result={'lm_ok':False,'api_ok':False,'lm_message':'','api_message':'','models':{},'choices':[]}
    try:
        lm=validate_url(c['lm_url'],local=True)
        headers={'Authorization':'Bearer '+c['lm_api_key']} if c.get('lm_api_key') else {}
        with httpx.Client(headers=headers,timeout=8,trust_env=False) as client: rows=list_models(client,lm)
        result['models']=select_models(rows,c['models'])
        result['choices']=sorted({v for m in rows if isinstance(m,dict) and m.get('type')=='llm' for v in [m.get('key'),*(m.get('variants') or []),*[i.get('id') for i in (m.get('loaded_instances') or []) if isinstance(i,dict)]] if isinstance(v,str) and v})
        result['lm_ok']=True; result['lm_message']='REST API v1 доступен'
    except Exception as e: result['lm_message']=safe_error(e)
    try:
        api=validate_url(c['api_url'])
        if not c.get('username') or not c.get('key'): raise ValueError('Укажите имя ИИ-сервера и ключ API')
        with httpx.Client(headers={'X-Bridge-User':c['username'],'Authorization':'Bearer '+c['key']},timeout=10,trust_env=False) as client: check_api(client,api)
        result['api_ok']=True;result['api_message']='Ключ принят, API доступен'
    except Exception as e: result['api_message']=safe_error(e)
    return result


class Bridge:
    def __init__(self,c,*,session=None,notify=None):
        self.c=c; self.api=validate_url(c['api_url']); self.lm=validate_url(c['lm_url'],local=True)
        self.session=session or uuid.uuid4().hex; self.capacity=max(1,min(4,int(c.get('capacity',1))))
        self.headers={'X-Bridge-User':c['username'],'Authorization':'Bearer '+c['key']}; self.local_headers={'Authorization':'Bearer '+c['lm_api_key']} if c.get('lm_api_key') else {}
        self.api_client=httpx.Client(headers=self.headers,timeout=15,trust_env=False); self.lm_client=httpx.Client(headers=self.local_headers,timeout=httpx.Timeout(120,read=300),trust_env=False)
        self.jobs={}; self.stop=threading.Event(); self.pool=ThreadPoolExecutor(max_workers=self.capacity); self.inventory_lock=threading.Lock(); self.load_lock=threading.Lock()
        self.notify=notify
    def emit(self,event,value):
        if self.notify: self.notify(event,value)
        elif event=='log': print(value,flush=True)
    def inventory(self):
        return select_models(list_models(self.lm_client,self.lm),self.c['models'])
    def report(self,j,phase,content='',error='',completion_tokens=None,prompt_tokens=None,reasoning_tokens=None):
        data={'session':self.session,'lease':j['lease'],'phase':phase,'content':content,'error':error[:1000]}
        if completion_tokens is not None: data['completion_tokens']=completion_tokens
        if prompt_tokens is not None: data['prompt_tokens']=prompt_tokens
        if reasoning_tokens is not None: data['reasoning_tokens']=reasoning_tokens
        # Retry brief transport interruptions; never print request contents or API keys.
        for attempt in range(3):
            try:
                r=self.api_client.post(self.api+'/bridge/jobs/'+j['id']+'/report',json=data);r.raise_for_status();return bool(r.json().get('cancel'))
            except httpx.HTTPError:
                if attempt==2:raise
                time.sleep(1)
    def execute(self,j,cancel):
        def check():
            if cancel.is_set() or self.stop.is_set():raise Cancelled()
        def phase(p):
            check()
            if self.report(j,p):raise Cancelled()
        try:
            phase('preparing')
            with self.load_lock:
                check(); item=self.inventory().get(j['model'])
                if not item:raise RuntimeError('Назначенная модель не установлена')
                ctx=effective_context(item,j['model'],self.c)
                if j.get('context_required') and (ctx is None or ctx<j['context_required']): raise RuntimeError('Недостаточно контекста модели (context_length_exceeded)')
                if item['instances']:
                    model=item['instances'][0]['id']
                else:
                    if self.c.get('unload_other_managed_models',False):
                        # Opt-in: only explicitly configured models, never arbitrary downloads.
                        for k,other in self.inventory().items():
                            if k==j['model']:continue
                            for inst in other['instances']:
                                r=self.lm_client.post(self.lm+'/api/v1/models/unload',json={'instance_id':inst['id']});r.raise_for_status()
                    r=self.lm_client.post(self.lm+'/api/v1/models/load',json={'model':item['load_id'],'context_length':ctx,'offload_kv_cache_to_gpu':True,'echo_load_config':True});r.raise_for_status();loaded=r.json();model=loaded['instance_id']
                    actual=(loaded.get('load_config') or loaded.get('config') or {}).get('context_length')
                    if j.get('context_required') and type(actual) is int and actual<j['context_required']:raise RuntimeError('Недостаточно контекста модели (context_length_exceeded)')
            check(); payload={**j['payload'],'model':model}; reader=StreamReader(phase)
            # Accept legacy API jobs, but always use the LM Studio/llama.cpp field.
            legacy_budget=payload.pop('reasoning_budget_tokens',None)
            if legacy_budget is not None:
                payload.setdefault('thinking_budget_tokens',legacy_budget)
            budget=payload.get('thinking_budget_tokens')
            if budget is not None: self.emit('log',f'Лимит размышлений запрошен: {budget} токенов')
            async def inference():
                async with httpx.AsyncClient(headers=self.local_headers,timeout=httpx.Timeout(120,read=300),trust_env=False) as client:
                    async with client.stream('POST',self.lm+'/v1/chat/completions',json=payload) as resp:
                        if resp.status_code>=400:
                            detail=bytearray()
                            async for chunk in resp.aiter_bytes():
                                detail.extend(chunk[:max(0,8192-len(detail))])
                                if len(detail)>=8192:break
                            if is_context_error(detail.decode(errors='replace')): raise RuntimeError('Недостаточно контекста модели (context_length_exceeded)')
                            raise RuntimeError(f'LM Studio HTTP {resp.status_code}: проверьте модель, контекст и поддержку Structured Output')
                        if 'application/json' in resp.headers.get('content-type',''):
                            reader.feed(json.loads(await resp.aread()));check()
                        else:
                            async for line in resp.aiter_lines():
                                check()
                                if not line.startswith('data:'):continue
                                value=line[5:].strip()
                                if value=='[DONE]':break
                                if value:reader.feed(json.loads(value))
            async def cancellable():
                task=asyncio.create_task(inference())
                try:
                    while not task.done():
                        check();await asyncio.wait({task},timeout=.25)
                    await task
                finally:
                    if not task.done():
                        task.cancel();await asyncio.gather(task,return_exceptions=True)
            asyncio.run(cancellable())
            check();
            if budget is not None and reader.reasoning_tokens is not None:
                self.emit('log',f'Токенов размышления: {reader.reasoning_tokens} / {budget}')
                if reader.reasoning_tokens>budget: self.emit('log','Предупреждение: LM Studio превысила запрошенный бюджет размышлений')
            stats={}
            if reader.prompt_tokens is not None and j.get('context_required'): stats['prompt_tokens']=reader.prompt_tokens
            if reader.reasoning_tokens is not None and j.get('context_required'): stats['reasoning_tokens']=reader.reasoning_tokens
            self.report(j,'done',content=reader.result(),completion_tokens=reader.completion_tokens,**stats); self.emit('log','Готово: '+j['id'])
        except Cancelled:
            try:self.report(j,'cancelled')
            except Exception:pass
            self.emit('log','Отменено: '+j['id'])
        except Exception as e:
            # Do not expose provider response bodies containing user material.
            msg=str(e) if isinstance(e,RuntimeError) else f'Ошибка связи/загрузки LM Studio ({type(e).__name__})'
            try:self.report(j,'failed',error=msg)
            except Exception:pass
            self.emit('log','Ошибка: '+j['id']+' — '+msg)
    def run(self):
        self.emit('log','Мост: '+self.c['username']+' → '+self.api)
        last=None; inventory={}; refreshed=-100; registered=False; reported=None
        try:
            while not self.stop.is_set():
                for i,(f,c) in list(self.jobs.items()):
                    if f.done():del self.jobs[i]
                if time.monotonic()-refreshed>=4:
                    try:
                        inventory=self.inventory(); self.emit('inventory',(True,inventory,'REST API v1 доступен'))
                    except Exception as e:
                        inventory={}; self.emit('inventory',(False,{},safe_error(e)))
                    refreshed=time.monotonic()
                models={k:{**{x:m[x] for x in ('id','loaded','vision')},'context_length':effective_context(m,k,self.c)} for k,m in inventory.items()}
                capacity=self.capacity
                if self.jobs:
                    active=[m['instances'][0].get('config',{}).get('parallel',1) for m in inventory.values() if m['instances']]
                    capacity=min(capacity,min(active,default=1))
                try:
                    r=self.api_client.post(self.api+'/bridge/poll',json={'session':self.session,'models':models,'capacity':max(1,capacity),'running':list(self.jobs),'reports_usage':True});r.raise_for_status();reply=r.json()
                    if not isinstance(reply,dict) or 'job' not in reply or 'cancel' not in reply: raise RuntimeError('API вернул неожиданный ответ')
                    registered=True
                    self.emit('state',('connected','Подключено к API'))
                    reported=None
                    for i in reply.get('cancel',[]):
                        if i in self.jobs:self.jobs[i][1].set()
                    j=reply.get('job')
                    if j and j['id'] not in self.jobs:
                        c=threading.Event();self.jobs[j['id']]=(self.pool.submit(self.execute,j,c),c);self.emit('log','Задание '+j['id']+' · '+j['model'])
                    self.emit('busy',len(self.jobs))
                    state=json.dumps(models,ensure_ascii=False,sort_keys=True)
                    if state!=last: self.emit('log','Доступные роли: '+(', '.join(models) or 'нет'));last=state
                except Exception as e:
                    code=getattr(getattr(e,'response',None),'status_code',None)
                    msg=('Имя моста уже используется. Отключите другой экземпляр или дождитесь истечения его сессии (до 45 с).' if code==409 else 'Имя/ключ моста отклонены или аккаунт отключён.' if code in (401,403) else 'API недоступен: '+safe_error(e))
                    if msg!=reported:self.emit('log',msg);reported=msg
                    if not registered or code in (401,403,409):raise RuntimeError(msg) from None
                    self.emit('state',('reconnecting',msg))
                self.stop.wait(2)
        except KeyboardInterrupt:pass
        finally:
            self.stop.set()
            for f,c in self.jobs.values():c.set()
            self.pool.shutdown(wait=True,cancel_futures=True)
            if registered:
                # Immediately withdraw model availability; broker expires the empty worker after 15s.
                try:self.api_client.post(self.api+'/bridge/poll',json={'session':self.session,'models':{},'capacity':1,'running':[],'reports_usage':True},timeout=5)
                except Exception:pass
            self.api_client.close();self.lm_client.close()
            self.emit('busy',0)

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',default='bridge.json');p.add_argument('--list-models',action='store_true');a=p.parse_args();c=json.loads(Path(a.config).read_text(encoding='utf-8-sig'))
    if a.list_models:
        headers={'Authorization':'Bearer '+c['lm_api_key']} if c.get('lm_api_key') else {};r=httpx.get(c['lm_url'].rstrip('/')+'/api/v1/models',headers=headers,timeout=10,trust_env=False);r.raise_for_status()
        for m in r.json()['models']:
            if m.get('type')=='llm': print(m.get('key'),m.get('variants'), 'loaded:',[i['id'] for i in m.get('loaded_instances',[])])
    else:
        if not c.get('key') or c['key'].startswith('REPLACE'):raise ValueError('Укажите ключ моста в bridge.json')
        Bridge(c).run()
if __name__=='__main__':main()
