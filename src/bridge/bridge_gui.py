"""Windowed LLM Bridge. All network and GPU-facing work is off the Tk thread."""
import copy
import queue
import sys
import threading
import time
import uuid
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
from bridge import Bridge, inspect_connections, safe_error
from settings import read_settings, save_settings, settings_path

class Window:
    def __init__(self,root):
        self.root=root;self.events=queue.Queue();self.worker=None;self.bridge=None;self.mode='idle';self.closing=False;self.save_timer=None;self.session=uuid.uuid4().hex;self.session_identity=None;self.stop_requested=threading.Event();self.failure=''
        base=Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).parent
        self.c,warning=read_settings(legacy=base/'bridge.json')
        root.title('ConspectToCards — LLM Bridge');root.geometry('750x720');root.minsize(630,630)
        root.columnconfigure(0,weight=1);root.rowconfigure(0,weight=1)
        style=ttk.Style(root)
        if 'vista' in style.theme_names():style.theme_use('vista')
        elif 'clam' in style.theme_names():style.theme_use('clam')
        style.configure('Title.TLabel',font=('Segoe UI',19,'bold'))
        style.configure('Status.TLabel',font=('Segoe UI',10,'bold'))
        panel=ttk.Frame(root,padding=18);panel.grid(sticky='nsew');panel.columnconfigure(0,weight=1);panel.rowconfigure(5,weight=1)
        ttk.Label(panel,text='ConspectToCards — LLM Bridge',style='Title.TLabel').grid(row=0,column=0,sticky='w')
        ttk.Label(panel,text='Подключение локального LM Studio к облачному API проекта.').grid(row=1,column=0,sticky='w',pady=(2,14))
        self.vars={};self.fields=[];self.combos={};self.show_token=tk.BooleanVar(value=False)
        local=ttk.LabelFrame(panel,text='  LM Studio  ',padding=12);local.grid(row=2,column=0,sticky='ew',pady=(0,8));local.columnconfigure(1,weight=1)
        self.field(local,0,'lm_url','Адрес сервера',self.c['lm_url'])
        self.field(local,1,'lm_api_key','Токен (необязательно)',self.c['lm_api_key'],secret=True)
        self.field(local,2,'fast','Fast (необязательно)',self.c['models']['fast'],combo=True)
        self.field(local,3,'smart','Smart (необязательно)',self.c['models']['smart'],combo=True)
        remote=ttk.LabelFrame(panel,text='  API проекта  ',padding=12);remote.grid(row=3,column=0,sticky='ew',pady=(0,8));remote.columnconfigure(1,weight=1)
        self.field(remote,0,'api_url','Адрес API',self.c['api_url'])
        self.field(remote,1,'username','Имя ИИ-сервера',self.c['username'])
        self.field(remote,2,'key','Ключ API сайта',self.c['key'],secret=True)
        self.show=ttk.Checkbutton(remote,text='Показать токены',variable=self.show_token,command=self.toggle_secret);self.show.grid(row=3,column=1,sticky='w',pady=(5,0))
        status=ttk.LabelFrame(panel,text='  Состояние  ',padding=10);status.grid(row=4,column=0,sticky='ew',pady=(0,8));status.columnconfigure(1,weight=1)
        self.status={}
        for i,(k,title) in enumerate([('connection','Мост'),('lm','LM Studio'),('api','API проекта'),('fast','Fast'),('smart','Smart'),('busy','Активных заданий')]):
            ttk.Label(status,text=title+':').grid(row=i,column=0,sticky='nw',padx=(0,12),pady=2)
            label=ttk.Label(status,text='Не проверено' if k not in ('connection','busy') else ('Отключён' if k=='connection' else '0'),wraplength=430,justify='left');label.grid(row=i,column=1,sticky='w',pady=2);self.status[k]=label
        logframe=ttk.LabelFrame(panel,text='  Журнал  ',padding=6);logframe.grid(row=5,column=0,sticky='nsew');logframe.rowconfigure(0,weight=1);logframe.columnconfigure(0,weight=1)
        self.log=tk.Text(logframe,height=5,wrap='word',state='disabled',font=('Segoe UI',9),relief='flat',borderwidth=0);self.log.grid(row=0,column=0,sticky='nsew');scroll=ttk.Scrollbar(logframe,command=self.log.yview);scroll.grid(row=0,column=1,sticky='ns');self.log.configure(yscrollcommand=scroll.set)
        buttons=ttk.Frame(panel);buttons.grid(row=6,column=0,sticky='ew',pady=(12,0));buttons.columnconfigure(0,weight=1)
        self.saved=ttk.Label(buttons,text='Настройки сохраняются автоматически');self.saved.grid(row=0,column=0,sticky='w')
        self.check_btn=ttk.Button(buttons,text='Проверить',command=self.check);self.check_btn.grid(row=0,column=1,padx=(6,6),ipadx=6)
        self.connect_btn=ttk.Button(buttons,text='Подключить',command=self.toggle_connect);self.connect_btn.grid(row=0,column=2,ipadx=6)
        for var in self.vars.values():var.trace_add('write',self.changed)
        if warning:self.write_log(warning)
        root.protocol('WM_DELETE_WINDOW',self.close);root.after(100,self.drain)
    def field(self,parent,row,key,label,value,secret=False,combo=False):
        ttk.Label(parent,text=label).grid(row=row,column=0,sticky='w',padx=(0,12),pady=4)
        var=tk.StringVar(value=value);self.vars[key]=var
        if combo:w=ttk.Combobox(parent,textvariable=var,state='normal');self.combos[key]=w
        else:w=ttk.Entry(parent,textvariable=var,show='•' if secret else '')
        w.grid(row=row,column=1,sticky='ew',pady=4);self.fields.append((key,w,secret))
    def toggle_secret(self):
        for _,w,s in self.fields:
            if s:w.configure(show='' if self.show_token.get() else '•')
    def snapshot(self):
        c=copy.deepcopy(self.c)
        for k in ('lm_url','lm_api_key','api_url','username','key'):c[k]=self.vars[k].get().strip()
        for k in ('fast','smart'):c['models'][k]=self.vars[k].get().strip()
        return c
    def changed(self,*_):
        if self.mode!='idle':return
        for k in ('api','lm','fast','smart'):self.set_status(k,'Требуется проверка')
        if self.save_timer:self.root.after_cancel(self.save_timer)
        self.save_timer=self.root.after(500,self.persist)
    def persist(self):
        if self.save_timer:
            try:self.root.after_cancel(self.save_timer)
            except tk.TclError:pass
            self.save_timer=None
        try:self.c=self.snapshot();save_settings(self.c);self.saved.configure(text='Настройки сохранены')
        except Exception as e:self.saved.configure(text='Ошибка сохранения настроек');self.write_log('Ошибка сохранения: '+type(e).__name__)
    def set_status(self,k,text,color=None):
        self.status[k].configure(text=text,foreground=color or '')
    def write_log(self,text):
        self.log.configure(state='normal');self.log.insert('end',time.strftime('%H:%M:%S')+'  '+text+'\n')
        lines=int(self.log.index('end-1c').split('.')[0]);
        if lines>300:self.log.delete('1.0',f'{lines-250}.0')
        self.log.see('end');self.log.configure(state='disabled')
    def set_mode(self,mode):
        self.mode=mode;idle=mode=='idle'
        for _,w,_ in self.fields:w.configure(state='normal' if idle else 'disabled')
        self.show.configure(state='normal' if idle else 'disabled')
        self.check_btn.configure(state='normal' if idle else 'disabled')
        self.connect_btn.configure(text='Подключить' if idle or mode=='checking' else 'Отключить',state='disabled' if mode in ('checking','stopping') else 'normal')
    def emit(self,event,value=None):self.events.put((event,value))
    def render_models(self,ok,items,message):
        self.set_status('lm',message,'#166534' if ok else '#b91c1c')
        for role in ('fast','smart'):
            name=self.vars[role].get().strip();m=items.get(role)
            if not name:self.set_status(role,'Не указана — недоступна','#6b7280')
            elif not ok:self.set_status(role,'LM Studio недоступен','#b91c1c')
            elif not m:self.set_status(role,'Не найдена или неоднозначна — недоступна','#b91c1c')
            else:self.set_status(role,('Загружена' if m['loaded'] else 'Установлена, загрузка по запросу')+(' · Vision' if m['vision'] else ' · текст'),'#166534')
    def render_check(self,r):
        self.render_models(r['lm_ok'],r['models'],r['lm_message'])
        self.set_status('api',r['api_message'],'#166534' if r['api_ok'] else '#b91c1c')
        for combo in self.combos.values():combo.configure(values=r['choices'])
        self.write_log('Проверка: LM Studio '+('OK' if r['lm_ok'] else 'ошибка')+'; API '+('OK' if r['api_ok'] else 'ошибка')+'; модели: '+(', '.join(r['models']) or 'нет'))
    def check(self):
        if self.mode!='idle':return
        self.failure='';self.persist();c=self.snapshot();self.set_mode('checking');self.set_status('connection','Проверка…')
        def task():
            try:self.emit('check',inspect_connections(c))
            except Exception as e:self.emit('log','Проверка: '+safe_error(e))
            finally:self.emit('finished')
        self.worker=threading.Thread(target=task,daemon=True);self.worker.start()
    def toggle_connect(self):
        if self.mode=='idle':self.connect()
        elif self.mode in ('connecting','connected','reconnecting'):self.disconnect()
    def connect(self):
        self.failure='';self.persist();c=self.snapshot();self.set_mode('connecting');self.set_status('connection','Проверка перед подключением…');self.stop_requested.clear()
        # Reuse a session only within this GUI and only for the same account.
        identity=(c['api_url'],c['username'],c['key'])
        if identity!=self.session_identity:self.session=uuid.uuid4().hex;self.session_identity=identity
        session=self.session
        def task():
            try:
                r=inspect_connections(c);self.emit('check',r)
                if self.stop_requested.is_set():return
                if not r['lm_ok'] or not r['api_ok']:raise RuntimeError('Подключение не выполнено: исправьте ошибки проверки')
                if not r['models']:self.emit('log','Нет валидных моделей. Мост подключится без доступных моделей.')
                b=Bridge(c,session=session,notify=self.emit);self.bridge=b
                if self.stop_requested.is_set():b.stop.set()
                b.run()
            except Exception as e:self.emit('failure',safe_error(e))
            finally:self.bridge=None;self.emit('finished')
        self.worker=threading.Thread(target=task,daemon=True);self.worker.start()
    def disconnect(self):
        self.stop_requested.set();self.set_mode('stopping');self.set_status('connection','Отключение…');self.write_log('Остановка приёма заданий и отмена активных запросов.')
        b=self.bridge
        if b:b.stop.set()
    def drain(self):
        while True:
            try:event,value=self.events.get_nowait()
            except queue.Empty:break
            if event=='log':self.write_log(value)
            elif event=='check':self.render_check(value)
            elif event=='inventory':self.render_models(*value)
            elif event=='state' and self.mode!='stopping':
                mode,message=value
                if self.mode!=mode:self.set_mode(mode)
                self.set_status('connection',message,'#166534' if mode=='connected' else '#b45309')
                self.set_status('api','Соединение установлено' if mode=='connected' else message,'#166534' if mode=='connected' else '#b91c1c')
            elif event=='busy':self.set_status('busy',str(value))
            elif event=='failure':self.failure=value;self.write_log(value)
            elif event=='finished':
                self.worker=None;self.set_mode('idle');self.set_status('connection',self.failure or 'Отключён','#b91c1c' if self.failure else None);self.set_status('busy','0')
                if self.closing:self.root.destroy();return
        self.root.after(100,self.drain)
    def close(self):
        self.persist()
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno('Закрыть мост?','Остановить подключение и активные задания?'):return
            self.closing=True;self.disconnect()
        else:self.root.destroy()


def main():
    root=tk.Tk();Window(root);root.mainloop()

if __name__=='__main__':main()
