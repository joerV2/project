"""Single-process bounded job broker. Worker credentials are separate from user JWTs."""
import os, json, time, threading, hmac, hashlib, re, logging
from pathlib import Path
from uuid import uuid4
from typing import Literal
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict

from .context_budget import MAX_IMAGES, overhead, input_budget, output_limit, context_error

LOG=logging.getLogger('uvicorn.error')
JSON_RULE=r'Верни ровно один JSON-объект {"cards":[{"front":"...","back":"..."}]}. Не добавляй текст вне объекта. В front и back заключай формулы в парные $...$ или $$...$$. В строках JSON экранируй обратный слеш LaTeX дважды, например \\frac, \\beta, \\theta и \\cdot. Для переноса строки в матрице LaTeX записывай четыре обратных слеша в JSON.'
HISTORY_RULE='История предыдущих фотографий дана для контекста, а не как независимый источник фактов. Извлекай новые знания из текущего пакета; не повторяй прежние карточки без существенного дополнения.'

def compose_prompt(base, *, mode='text', ocr_text='', images=False, history=False, load_addon):
    parts=[base,JSON_RULE]
    if mode in ('ocr','vlm') or ocr_text.strip(): parts.append(load_addon('ocr'))
    if images: parts.append(load_addon('vlm'))
    if history: parts.append(HISTORY_RULE)
    return '\n\n'.join(parts)

TERMINAL={'done','failed','cancelled'}
DETAIL={'short':'Кратко','balanced':'Сбалансированно','full':'Подробно'}
INVALID='Модель вернула некорректный JSON. Повторите генерацию или выберите другую модель.'


# Repair only known, singly escaped LaTeX commands inside closed math spans,
# before JSON decoding can turn e.g. \frac into a form-feed character.
_LATEX_COMMANDS = frozenset('alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega frac dfrac tfrac sqrt binom dbinom tbinom cdot times div pm mp neq ne le leq ge geq approx sim simeq equiv propto in notin ni subset subseteq supset supseteq cup cap setminus emptyset varnothing forall exists nexists land lor neg implies iff to mapsto rightarrow leftarrow leftrightarrow Rightarrow Leftarrow Leftrightarrow longrightarrow longleftarrow longleftrightarrow infty partial nabla sum prod int iint iiint oint lim log ln exp sin cos tan cot arcsin arccos arctan sinh cosh min max sup inf det dim ker deg gcd mod pmod bmod text textrm textbf textit mathrm mathbf mathit mathbb mathcal mathsf mathtt operatorname left right middle big Big bigg Bigg bigl bigr Bigl Bigr biggl biggr Biggl Biggr begin end overline underline bar hat widehat tilde widetilde vec dot ddot overrightarrow overleftarrow overset underset stackrel ldots cdots vdots ddots dots quad qquad hspace vspace displaystyle textstyle scriptstyle scriptscriptstyle perp parallel angle circ bullet ast star oplus otimes lvert rvert lVert rVert vert Vert lbrace rbrace langle rangle lceil rceil lfloor rfloor not colon cases matrix pmatrix bmatrix vmatrix Vmatrix aligned boldsymbol pmb boxed underbrace overbrace therefore because Re Im bm bf boldsymbol bmatrix bmod backslash backprime blacksquare blacktriangle fbox fcolorbox footnotesize bigcap bigcup bigoplus bigotimes bigvee bigwedge bot flat frown'.split())
_LATEX_SYMBOLS = frozenset('{}_%&#$!,;: ')
_JSON_STRING = re.compile(r'"(?:[^"\\]|\\[\s\S])*"')

# A single JSON \b / \f (or an equivalent Unicode escape) is forbidden
# in a card. Restore only when the exact suffix identifies a known LaTeX command.
_CONTROL_ESCAPE = re.compile(r'\\(?:u[0-9a-fA-F]{4}|[\s\S])|[\x08\x0c]|`+')

def repair_control_commands(s):
    out=[]; pos=0; changed=False; ticks=0
    while True:
        m=_CONTROL_ESCAPE.search(s,pos)
        if not m:
            out.append(s[pos:]);break
        out.append(s[pos:m.start()]); esc=m.group(); end=m.end()
        if esc.startswith('`'):
            ticks=0 if ticks==len(esc) else len(esc) if not ticks else ticks
        prefix='b' if esc in ('\\b','\x08') or esc.lower()=='\\u0008' else 'f' if esc in ('\\f','\x0c') or esc.lower()=='\\u000c' else None
        tail=re.match(r'[A-Za-z]+',s[end:]) if prefix else None
        if not ticks and tail and prefix+tail.group() in _LATEX_COMMANDS:
            out.append('\\\\'+prefix+tail.group());end+=len(tail.group());changed=True
        else: out.append(esc)
        pos=end
    return ''.join(out),changed

def repair_math_escapes(raw):
    def repair_string(match):
        s,control_repaired=repair_control_commands(match.group(0)); out=[]; math=None; start=0; original=0; ticks=0; i=1
        while i<len(s)-1:
            ch=s[i]
            if ch=='\\':
                double=s[i:i+2]=='\\\\'; n=2 if double else 1
                following=s[i+n:i+n+1]
                if not ticks and following and following in '()[]':
                    if math is None and following in '([':
                        start=len(out); original=i; math=')' if following=='(' else ']'
                        out.append('\\\\'+following); i+=n+1; continue
                    if math==following and following in ')]':
                        out.append('\\\\'+following); math=None; i+=n+1; continue
                if not double and (math is not None or (control_repaired and not ticks and following not in 'bfnrtu\"/')):
                    word=re.match(r'[A-Za-z]+',s[i+1:])
                    if word and word.group(0) in _LATEX_COMMANDS:
                        out.append('\\\\'+word.group(0)); i+=1+len(word.group(0)); continue
                    if math is not None and following in _LATEX_SYMBOLS:
                        out.append('\\\\'+following); i+=2; continue
                # Preserve all existing JSON escapes, including correctly doubled slashes.
                # Consume the full Unicode escape to avoid seeing its hex digits as markup.
                size=6 if not double and following=='u' and re.fullmatch(r'[0-9a-fA-F]{4}',s[i+2:i+6]) else 2
                # A correctly escaped LaTeX dollar is literal, not a math delimiter.
                if double and following=='$': size=3
                out.append(s[i:i+size]); i+=size; continue
            if ch=='`' and math is None:
                n=len(re.match(r'`+',s[i:]).group(0)); ticks=0 if ticks==n else n if not ticks else ticks
                out.append(s[i:i+n]); i+=n; continue
            if ch=='$' and not ticks:
                marker='$$' if s[i:i+2]=='$$' else '$'
                if math is None: start=len(out); original=i; math=marker
                elif math==marker: math=None
                out.append(marker); i+=len(marker); continue
            out.append(ch); i+=1
        if math is not None: out[start:]=[s[original:-1]] # no guessing about an unclosed expression
        return '"'+''.join(out)+'"'
    return _JSON_STRING.sub(repair_string,raw)

def validate_cards(raw):
    def fail(reason): raise ValueError(f'Некорректный ответ модели: {reason}')
    if not isinstance(raw,str) or len(raw)>2_000_000: fail('ответ отсутствует или слишком большой')
    raw=raw.strip().lstrip('\ufeff').strip()
    # Strip only explicit protocol markers, never guess or reconstruct JSON.
    raw=re.sub(r'^<start_of_turn>model\s*','',raw)
    raw=re.sub(r'\s*<end_of_turn>\s*$','',raw)
    for _ in range(8):
        prev=raw
        raw=re.sub(r'^\s*<(think|analysis|reasoning)>[\s\S]*?</\1>\s*','',raw,flags=re.I)
        raw=re.sub(r'^\s*<\|channel>thought[\s\S]*?<channel\|>\s*','',raw,flags=re.I)
        raw=re.sub(r'^\s*(?:<\|start\|>assistant)?<\|channel\|>analysis<\|message\|>[\s\S]*?<\|end\|>\s*','',raw,flags=re.I)
        if raw==prev: break
    if re.match(r'^\s*(?:<\|start\|>assistant)?<\|channel\|>final<\|message\|>',raw):
        raw=re.sub(r'^\s*(?:<\|start\|>assistant)?<\|channel\|>final<\|message\|>\s*','',raw)
        raw=re.sub(r'\s*<\|(?:return|end)\|>\s*$','',raw)
    raw=re.sub(r'^\s*<\|channel>final\s*','',raw)
    raw=re.sub(r'\s*<channel\|>\s*$','',raw)
    fence=re.fullmatch(r'```(?:json)?\s*([\s\S]*?)\s*```',raw,re.I)
    if fence: raw=fence.group(1).strip()
    if not raw: fail('пустое итоговое сообщение (возможно, модель вернула только рассуждение)')
    def unique(pairs):
        d={}
        for k,v in pairs:
            if k in d: fail('повторяющийся ключ JSON')
            d[k]=v
        return d
    try: obj=json.loads(repair_math_escapes(raw),object_pairs_hook=unique,parse_constant=lambda _: fail('недопустимая числовая константа'))
    except json.JSONDecodeError as e:
        hint='; проверьте экранирование LaTeX' if 'escape' in e.msg.lower() or 'control character' in e.msg.lower() else ''
        fail(f'синтаксис JSON, строка {e.lineno}, столбец {e.colno} ({e.msg}){hint}')
    except RecursionError: fail('слишком глубокая вложенность JSON')
    if not isinstance(obj,dict) or set(obj)!={'cards'} or not isinstance(obj['cards'],list): fail('ожидается объект с единственным массивом cards')
    if len(obj['cards'])>10000: fail('слишком много карточек')
    for i,c in enumerate(obj['cards'],1):
        if not isinstance(c,dict) or set(c)!={'front','back'}: fail(f'карточка {i}: ожидаются только front и back')
        for k in ('front','back'):
            if not isinstance(c[k],str) or not c[k].strip() or len(c[k])>20000: fail(f'карточка {i}, {k}: пустая, слишком длинная строка или неверный тип')
            bad=next((ord(ch) for ch in c[k] if (ord(ch)<32 and ch not in '\n\r\t') or 0xD800<=ord(ch)<=0xDFFF),None)
            if bad is not None: fail(f'карточка {i}, {k}: недопустимый символ U+{bad:04X}; проверьте экранирование LaTeX')
    return obj

class Strict(BaseModel): model_config=ConfigDict(extra='forbid')
class HistoryTurn(Strict):
    user:str=Field(max_length=5000)
    assistant:str=Field(max_length=6000)
class JobInput(Strict):
    text:str=Field(default='',max_length=180000)
    images:list[str]=Field(default_factory=list,max_length=MAX_IMAGES)
    ocr_text:str=Field(default='',max_length=180000)
    mode:Literal['text','ocr','vlm']='text'
    history:list[HistoryTurn]=Field(default_factory=list,max_length=2)
    batch_id:str|None=Field(default=None,max_length=64)
    file_id:str|None=Field(default=None,max_length=64)
    adaptive:bool=False
    vision_required:bool=False
    output_limit:int|None=Field(default=None,ge=1,le=32768)
    detail:Literal['short','balanced','full']='balanced' 
    model:Literal['fast','smart','smart_long']='fast'
class FileStart(Strict):
    id:str=Field(min_length=36,max_length=36,pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    model:Literal['fast','smart','smart_long']='fast'
class ModelState(Strict):
    id:str=Field(min_length=1,max_length=512)
    loaded:bool=False
    vision:bool=False
    context_length:int|None=Field(default=None,ge=1024,le=1048576)
class Heartbeat(Strict):
    session:str=Field(min_length=16,max_length=100)
    models:dict[Literal['fast','smart'],ModelState]=Field(default_factory=dict)
    capacity:int=Field(default=1,ge=1,le=4)
    running:list[str]=Field(default_factory=list,max_length=4)
    reports_usage:bool=False
class Report(Strict):
    session:str=Field(min_length=16,max_length=100)
    lease:str=Field(min_length=16,max_length=100)
    phase:Literal['preparing','thinking','generating','done','failed','cancelled']
    content:str=Field(default='',max_length=2_000_000)
    error:str=Field(default='',max_length=1000)
    completion_tokens:int|None=Field(default=None,ge=0,le=1_000_000,strict=True)
    prompt_tokens:int|None=Field(default=None,ge=0,le=2_000_000,strict=True)
    reasoning_tokens:int|None=Field(default=None,ge=0,le=1_000_000,strict=True)

class Broker:
    def __init__(self, bridge_digest, plan_for, usage_total, record_delivery, utc_day, plus_limit, pro_long_limit=100000):
        self.lock=threading.RLock(); self.jobs={}; self.workers={}; self.file_runs={}
        self.config=Path(os.environ.get('LLM_CONFIG_DIR',str(Path(__file__).resolve().parents[2]/'config')))
        self.bridge_digest=bridge_digest
        self.plan_for=plan_for; self.usage_total=usage_total; self.record_delivery=record_delivery; self.utc_day=utc_day; self.plus_limit=plus_limit; self.pro_long_limit=pro_long_limit
    def auth(self,request):
        name=request.headers.get('X-Bridge-User',''); token=request.headers.get('Authorization','')
        digest=self.bridge_digest(name)
        if not token.startswith('Bearer ') or not isinstance(digest,str) or not digest or not hmac.compare_digest(hashlib.sha256(token[7:].encode()).hexdigest(),digest): raise HTTPException(401,'Неверный ключ моста')
        return name
    def configs(self):
        try:
            prompts={m:(self.config/f'prompt{n}.txt').read_text(encoding='utf-8-sig').strip() for m,n in [('fast','gemma'),('smart','bonsai')]}
            schema=json.loads((self.config/'jsonform.txt').read_text(encoding='utf-8-sig'))
            if not all(prompts.values()) or not isinstance(schema,dict) or schema.get('type')!='object': raise ValueError()
            return prompts,schema
        except (OSError,ValueError): raise HTTPException(503,'Промпты или JSON Schema на сервере не настроены')
    def addon(self,name):
        try:
            prompt=(self.config/f'prompt{name}.txt').read_text(encoding='utf-8-sig').strip()
            if not prompt: raise ValueError()
            return prompt
        except (OSError,ValueError): raise HTTPException(503,f'Дополнительный промпт prompt{name}.txt не настроен') from None
    def finish(self,j,phase,error='',result=None):
        j.update(status=phase,error=error,result=result,finished=time.monotonic(),payload=None)
    def cleanup(self):
        now=time.monotonic()
        for j in self.jobs.values():
            if j['status'] in TERMINAL: continue
            if now-j['created']>j.get('timeout',1800): self.finish(j,'failed','Превышено время ожидания/генерации')
            elif j.get('worker') and (now-j.get('seen',0)>45): self.finish(j,'failed','Соединение с мостом потеряно. Повторите генерацию.')
        for n in list(self.workers):
            if now-self.workers[n]['seen']>3600: del self.workers[n]
        for k in list(self.jobs):
            if self.jobs[k]['status'] in TERMINAL and now-self.jobs[k]['finished']>1800: del self.jobs[k]
        # A file permission is temporary, bounded and requires a fresh balance check after close.
        for uid,run in list(self.file_runs.items()):
            if now-run['created']>=86400 or (now-run['touched']>=1800 and not self.pending(uid)):
                del self.file_runs[uid]
    def pending(self,uid):
        return any(j['uid']==uid and (j['status'] not in TERMINAL or (j['status']=='done' and not j.get('delivered'))) for j in self.jobs.values())
    def check_plan(self,uid,model):
        plan=self.plan_for(uid)
        if plan=='free': raise HTTPException(403,'Облачный ИИ доступен по подписке Plus или Pro')
        if plan=='plus' and model!='fast': raise HTTPException(403,'Умная модель доступна по подписке Pro')
        return plan
    @staticmethod
    def bucket(plan,model):
        return 'plus' if plan=='plus' else 'pro_long' if model=='smart_long' else None
    def check_balance(self,uid,plan,model):
        bucket=self.bucket(plan,model)
        if bucket:
            day=self.utc_day();limit=self.plus_limit if bucket=='plus' else self.pro_long_limit
            if limit-self.usage_total(uid,day,bucket)-self.reserved(uid,day,bucket)<=0:
                raise HTTPException(402,'Дневной лимит выходных токенов исчерпан или зарезервирован другими заданиями')
    def active(self,name): return [j for j in self.jobs.values() if j.get('worker')==name and j['status'] not in TERMINAL]
    def live(self): return {n:w for n,w in self.workers.items() if time.monotonic()-w['seen']<15}
    def model_context(self,model,vision=False):
        rows=[m['context_length'] for w in self.live().values() if w.get('reports_usage') for m in [w['models'].get(model)] if m and m.get('context_length') and (not vision or m['vision'])]
        if not rows: raise HTTPException(503,'Нет подключённого обновлённого моста с подходящей моделью')
        return min(rows)
    def eligible(self,j):
        candidates=[]
        for n,w in self.live().items():
            m=w['models'].get(j['model']); a=self.active(n)
            if not w.get('reports_usage') or not m or (j['images'] and not m['vision']) or len(a)>=w['capacity'] or w.get('occupied',0)>=w['capacity']: continue
            if j.get('context_required') and (m.get('context_length') or 0)<j['context_required']: continue
            # No concurrent loading of two different models on one bridge.
            if a and any(x['model']!=j['model'] for x in a): continue
            if a and not m['loaded']: continue
            candidates.append((not m['loaded'],len(a),n))
        return sorted(candidates)
    @staticmethod
    def queue_key(j):
        return (j['created']-(120 if j.get('plan')=='pro' else 0),j['created'],j['id'])
    def reserved(self,uid,day,bucket='plus'):
        return sum(j.get('reserved',0) for j in self.jobs.values() if j['uid']==uid and j.get('quota_bucket')==bucket and (j['status'] not in TERMINAL or (j['status']=='done' and not j.get('delivered') and j.get('result',{}).get('cards'))))
    def view(self,j):
        return {k:j.get(k) for k in ('id','model','status','error','result','output_tokens','prompt_tokens','reasoning_tokens')}|{'model':j.get('mode',j['model'])}|{'queue_position':1+sum(x['status']=='queued' and self.queue_key(x)<self.queue_key(j) for x in self.jobs.values()) if j['status']=='queued' else None}

def install(app,current,bridge_digest,plan_for,usage_total,record_delivery,utc_day,plus_limit,pro_long_limit=100000):
    b=Broker(bridge_digest,plan_for,usage_total,record_delivery,utc_day,plus_limit,pro_long_limit); app.state.broker=b
    @app.get('/api/llm/config')
    def config():
        prompts,schema=b.configs(); return {'prompt':prompts['smart'],'schema':schema,'addons':{'ocr':b.addon('ocr'),'vlm':b.addon('vlm')}}
    @app.get('/api/llm/context')
    def context(model:Literal['fast','smart','smart_long']='fast',vision:bool=False,uid:str=Depends(current)):
        b.check_plan(uid,model)
        role='fast' if model=='fast' else 'smart'
        prompts,schema=b.configs()
        with b.lock:
            b.cleanup();ctx=b.model_context(role,vision)
            ids=sorted({w['models'][role]['id'] for w in b.live().values() if w.get('reports_usage') and role in w['models'] and w['models'][role].get('context_length') and (not vision or w['models'][role]['vision'])})
        costs={}
        for mode in ('text','ocr','vlm'):
            for history in (False,True):
                system=compose_prompt(prompts[role],mode=mode,images=mode=='vlm',history=history,load_addon=b.addon)
                costs[mode+('_history' if history else '')]=overhead(system,schema)+128
        return {'context_length':ctx,'overhead':costs,'reasoning_budget':4096 if model=='smart_long' else 2048,'max_output':32768,'model':model+':'+hashlib.sha256(json.dumps(ids,ensure_ascii=False).encode()).hexdigest()[:16]}
    @app.get('/api/llm/status')
    def status(uid:str=Depends(current)):
        with b.lock:
            b.cleanup(); live={n:w for n,w in b.live().items() if w.get('reports_usage')}; models={m:{'online':sum(m in w['models'] for w in live.values()),'loaded':sum(bool(w['models'].get(m,{}).get('loaded')) for w in live.values())} for m in ('fast','smart')}; models['smart_long']=dict(models['smart']); return {'models':models}
    @app.post('/api/llm/files',status_code=201)
    def begin_file(body:FileStart,uid:str=Depends(current)):
        with b.lock:
            b.cleanup();plan=b.check_plan(uid,body.model)
            run=b.file_runs.get(uid)
            if run:
                # Retry of an identical start request is safe if a response was lost.
                if run['id']==body.id and run['model']==body.model and run['plan']==plan:
                    run['touched']=time.monotonic();return {'id':run['id']}
                raise HTTPException(409,'Дождитесь завершения текущего файла')
            b.check_balance(uid,plan,body.model)
            if b.pending(uid): raise HTTPException(409,'Дождитесь получения результата предыдущего пакета')
            if len(b.file_runs)>=500: raise HTTPException(429,'Очередь заполнена')
            now=time.monotonic()
            b.file_runs[uid]={'id':body.id,'plan':plan,'model':body.model,'created':now,'touched':now,'packages':0}
            return {'id':body.id}
    @app.post('/api/llm/files/{id}/close')
    def close_file(id:str,uid:str=Depends(current)):
        with b.lock:
            run=b.file_runs.get(uid)
            if run and run['id']==id:
                for j in b.jobs.values():
                    if j['uid']==uid and j.get('file_id')==id and (j['status'] not in TERMINAL or (j['status']=='done' and not j.get('delivered'))):
                        b.finish(j,'cancelled','Обработка файла завершена')
                del b.file_runs[uid]
            return {'closed':True}
    @app.post('/api/llm/jobs',status_code=202)
    def create(body:JobInput,uid:str=Depends(current)):
        plan=b.plan_for(uid)
        if plan=='free': raise HTTPException(403,'Облачный ИИ доступен по подписке Plus или Pro')
        if plan=='plus' and body.model!='fast': raise HTTPException(403,'Умная модель доступна по подписке Pro')
        if not body.text.strip() and not body.images and not body.ocr_text.strip(): raise HTTPException(422,'Нет учебного материала')
        if not body.adaptive and len(body.images)>5: raise HTTPException(422,'Слишком много изображений')
        if sum(map(len,body.images))>12_000_000 or any(not re.fullmatch(r'data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+',i) for i in body.images): raise HTTPException(422,'Некорректные изображения или превышен лимит')
        if sum(len(t.user)+len(t.assistant) for t in body.history)>12000: raise HTTPException(422,'История слишком длинная')
        if body.mode=='ocr' and body.images: raise HTTPException(422,'Режим OCR не принимает изображения')
        for turn in body.history:
            try: validate_cards(turn.assistant)
            except ValueError: raise HTTPException(422,'Некорректная история') from None
        prompts,schema=b.configs()
        model='fast' if body.model=='fast' else 'smart'
        system_prompt=compose_prompt(prompts[model],mode=body.mode,ocr_text=body.ocr_text,images=bool(body.images),history=bool(body.history),load_addon=b.addon)
        with b.lock:
            b.cleanup()
            if len(b.jobs)>=500 or sum(j['status'] not in TERMINAL for j in b.jobs.values())>=20 or sum(len(json.dumps(j.get('payload'),ensure_ascii=False)) for j in b.jobs.values() if j.get('payload'))+sum(map(len,body.images))+len(body.text)+len(body.ocr_text)+sum(len(t.user)+len(t.assistant) for t in body.history)>64_000_000 or sum(j['uid']==uid and j['status'] not in TERMINAL for j in b.jobs.values())>=2: raise HTTPException(429,'Очередь заполнена')
            if any(j['uid']==uid and j['status'] not in TERMINAL and (body.batch_id or j.get('batch_id')) for j in b.jobs.values()): raise HTTPException(409,'Дождитесь окончания предыдущего пакета')
            plan=b.check_plan(uid,body.model)
            day=b.utc_day()
            maximum=8192 if (body.images or body.history or body.mode!='text' or body.ocr_text) else 16384
            required=0
            if body.adaptive:
                ctx=b.model_context(model,bool(body.images) or body.vision_required)
                estimated=input_budget(body,system_prompt,schema)
                maximum=min(output_limit(ctx,estimated),body.output_limit or 32768)
                reasoning=4096 if body.model=='smart_long' else 2048
                if maximum<reasoning+512: raise HTTPException(422,context_error())
                from .context_budget import safety
                required=estimated+maximum+safety(ctx)
            bucket=b.bucket(plan,body.model)
            run=b.file_runs.get(uid)
            if body.file_id:
                if not run or run['id']!=body.file_id: raise HTTPException(409,'Обработка файла не начата или разрешение истекло')
                if run['plan']!=plan or run['model']!=body.model: raise HTTPException(409,'Подписка или режим генерации изменились. Начните файл заново.')
                if run['packages']>=2048: raise HTTPException(409,'Превышено число запросов на обработку одного файла')
                if b.pending(uid): raise HTTPException(409,'Дождитесь получения результата предыдущего пакета')
                # Balance was checked when this file was opened, not on each package.
            else:
                if run: raise HTTPException(409,'Дождитесь завершения текущего файла')
                b.check_balance(uid,plan,body.model)
            if not any(w.get('reports_usage') and model in w['models'] and (not body.images or w['models'][model]['vision']) for w in b.live().values()): raise HTTPException(503,'Нет подключённого моста с подходящей моделью')
            id=str(uuid4()); text=DETAIL[body.detail]+'\n\n<material>\n'+body.text+'\n</material>'
            if body.mode!='text' or body.ocr_text: text+='\n<ocr>\n'+body.ocr_text+'\n</ocr>'
            content=[{'type':'text','text':text}]+[{'type':'image_url','image_url':{'url':i}} for i in body.images]
            messages=[{'role':'system','content':system_prompt}]
            for turn in body.history: messages.extend([{'role':'user','content':turn.user},{'role':'assistant','content':turn.assistant}])
            messages.append({'role':'user','content':content if body.images else text})
            j={'id':id,'uid':uid,'batch_id':body.batch_id,'file_id':body.file_id,'model':model,'mode':body.model,'quota_bucket':bucket,'plan':plan,'usage_day':day,'reserved':maximum,'context_required':required,'context_capacity':ctx if body.adaptive else None,'timeout':max(1800,min(7200,300+maximum/5)) if body.adaptive else 1800,'images':bool(body.images),'status':'queued','created':time.monotonic(),'error':'','result':None,'payload':{'messages':messages,'response_format':{'type':'json_schema','json_schema':{'name':'flashcards','strict':True,'schema':schema}},'temperature':0.3,'max_tokens':maximum,'stream':True,'stream_options':{'include_usage':True}}}
            j['payload']['thinking_budget_tokens']=4096 if body.model=='smart_long' else 2048
            b.jobs[id]=j
            if run: run['packages']+=1;run['touched']=time.monotonic()
            return b.view(j)
    def owned(id,uid):
        j=b.jobs.get(id)
        if not j or j['uid']!=uid: raise HTTPException(404,'Задание не найдено')
        return j
    @app.get('/api/llm/jobs/{id}')
    def get(id:str,uid:str=Depends(current)):
        with b.lock:
            b.cleanup(); j=owned(id,uid)
            run=b.file_runs.get(uid)
            if run and j.get('file_id')==run['id']: run['touched']=time.monotonic()
            if j['status']=='done' and not j.get('delivered'):
                b.record_delivery(j);j['delivered']=True
            return b.view(j)
    @app.post('/api/llm/jobs/{id}/cancel')
    def cancel(id:str,uid:str=Depends(current)):
        with b.lock:
            j=owned(id,uid)
            if j['status'] not in TERMINAL or (j['status']=='done' and not j.get('delivered')): b.finish(j,'cancelled')
            return b.view(j)
    @app.post('/api/bridge/poll')
    def poll(body:Heartbeat,request:Request):
        with b.lock:
            name=b.auth(request)
            b.cleanup(); old=b.workers.get(name); now=time.monotonic()
            if old and old['session']!=body.session and now-old['seen']<45: raise HTTPException(409,'Имя моста уже используется')
            w={'session':body.session,'seen':now,'capacity':body.capacity,'models':{k:v.model_dump() for k,v in body.models.items()},'occupied':len(body.running),'reports_usage':body.reports_usage}; b.workers[name]=w
            for j in b.active(name):
                if j['session']==body.session and j['id'] in body.running: j['seen']=now
            cancels=[i for i in body.running if i not in b.jobs or b.jobs[i]['status'] in TERMINAL or b.jobs[i].get('worker')!=name or b.jobs[i].get('session')!=body.session]
            assignment=None
            for j in sorted(b.jobs.values(),key=b.queue_key):
                if j['status']!='queued':continue
                if b.plan_for(j['uid'])!=j['plan']:
                    b.finish(j,'cancelled','Подписка изменилась. Запустите пакет повторно.');continue
                if j.get('context_required'):
                    matching=[m for w in b.live().values() if w.get('reports_usage') for m in [w['models'].get(j['model'])] if m and m.get('context_length') and (not j['images'] or m['vision'])]
                    if matching and max(m['context_length'] for m in matching)<j['context_required']:
                        b.finish(j,'failed',context_error());continue
                candidates=b.eligible(j)
                if candidates and candidates[0][2]==name:
                    j.update(status='preparing',worker=name,session=body.session,lease=uuid4().hex,seen=now)
                    assignment={'id':j['id'],'lease':j['lease'],'model':j['model'],'payload':j['payload']};
                    if j.get('context_required'): assignment['context_required']=j['context_required']
                    break
            return {'job':assignment,'cancel':cancels}
    @app.post('/api/bridge/jobs/{id}/report')
    def report(id:str,body:Report,request:Request):
        with b.lock:
            name=b.auth(request)
            b.cleanup(); j=b.jobs.get(id)
            if not j or j.get('worker')!=name or j.get('session')!=body.session or not hmac.compare_digest(j.get('lease',''),body.lease): raise HTTPException(404,'Задание не принадлежит мосту')
            if j['status'] in TERMINAL: return {'cancel':True}
            j['seen']=time.monotonic()
            if body.phase=='done':
                try:
                    result=validate_cards(body.content)
                    if result['cards'] and (body.completion_tokens is None or body.completion_tokens<=0 or body.completion_tokens>j['reserved']): raise ValueError('Мост не передал корректный счётчик выходных токенов. Обновите LLM Bridge.')
                    if j.get('context_capacity') and body.prompt_tokens is not None and body.completion_tokens is not None and body.prompt_tokens+body.completion_tokens>j['context_capacity']:
                        raise ValueError(context_error())
                    j['output_tokens']=body.completion_tokens or 0
                    j['prompt_tokens']=body.prompt_tokens
                    j['reasoning_tokens']=body.reasoning_tokens
                    if result['cards']: j['reserved']=j['output_tokens']
                    b.finish(j,'done',result=result)
                except ValueError as exc:
                    LOG.warning('LLM job %s (%s): %s; response_chars=%d',id,j['model'],str(exc),len(body.content))
                    b.finish(j,'failed',str(exc))
            elif body.phase in ('failed','cancelled'): b.finish(j,body.phase,body.error or 'Генерация не завершена')
            else:j['status']=body.phase
            return {'cancel':False}
