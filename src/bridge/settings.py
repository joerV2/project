"""Per-user settings; Windows secrets are protected by DPAPI (current Windows user)."""
import base64
import ctypes
import json
import os
import tempfile
from pathlib import Path

DEFAULTS={
    'api_url':'https://bogushproject.punchcollective.xyz/api', 'username':'', 'key':'',
    'lm_url':'http://127.0.0.1:1234','lm_api_key':'',
    'models':{'fast':'','smart':''}, 'capacity':1,'context_length':32768,
    'unload_other_managed_models':False,
}


def settings_path():
    if os.name=='nt':
        base=Path(os.environ.get('LOCALAPPDATA', str(Path.home()/'AppData'/'Local')))
        return base/'BogushLLMBridge'/'settings.json'
    return Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home()/'.config')))/'BogushLLMBridge'/'settings.json'


def _dpapi(data, decrypt=False):
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_=[('cbData',wintypes.DWORD),('pbData',ctypes.POINTER(ctypes.c_ubyte))]
    crypt=ctypes.WinDLL('crypt32',use_last_error=True)
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    args=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    fn=crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes=args;fn.restype=wintypes.BOOL
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    buf=(ctypes.c_ubyte*len(data)).from_buffer_copy(data)
    source=Blob(len(data),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)));out=Blob()
    if not fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(out)):
        raise OSError('Не удалось обработать защищённый токен Windows (DPAPI)')
    try:return ctypes.string_at(out.pbData,out.cbData)
    finally:kernel.LocalFree(ctypes.cast(out.pbData,ctypes.c_void_p))


def _protect(text):
    if not text:return ''
    if os.name=='nt':return 'dpapi:'+base64.b64encode(_dpapi(text.encode())).decode('ascii')
    # Development on other OSes: this file is readable only by the current user.
    return text


def _unprotect(text):
    if text.startswith('dpapi:'):
        if os.name!='nt':raise ValueError('Токен привязан к пользователю Windows')
        return _dpapi(base64.b64decode(text[6:],validate=True),True).decode()
    return text


def normalize(raw):
    import copy
    c=copy.deepcopy(DEFAULTS)
    for key in ('api_url','username','key','lm_url','lm_api_key'):
        if isinstance(raw.get(key),str):c[key]=raw[key]
    models=raw.get('models')
    if isinstance(models,dict):
        for role in c['models']:
            if isinstance(models.get(role),str):c['models'][role]=models[role]
    for key,lo,hi in [('capacity',1,4),('context_length',1024,262144)]:
        try:c[key]=max(lo,min(hi,int(raw.get(key,c[key]))))
        except (ValueError,TypeError):pass
    c['unload_other_managed_models']=raw.get('unload_other_managed_models') is True
    return c


def read_settings(path=None, legacy=None):
    path=Path(path or settings_path());warn=''
    if path.is_file():
        try:
            raw=json.loads(path.read_text(encoding='utf-8-sig'))
            c=normalize(raw)
            for k in ('key','lm_api_key'):
                try:c[k]=_unprotect(c[k])
                except Exception:c[k]='';warn='Не удалось прочитать сохранённый токен. Введите его заново.'
            return c,warn
        except (OSError,ValueError,AttributeError):
            return normalize({}),'Не удалось прочитать настройки. Проверьте поля и сохраните их заново.'
    if legacy and Path(legacy).is_file():
        try:
            c=normalize(json.loads(Path(legacy).read_text(encoding='utf-8-sig')))
            if c['key'].startswith('REPLACE'):c['key']=''
            return c,'Импортированы старые настройки bridge.json. После проверки удалите старый файл с открытыми токенами.'
        except (OSError,ValueError,AttributeError):pass
    return normalize({}),''


def save_settings(c,path=None):
    path=Path(path or settings_path());path.parent.mkdir(parents=True,exist_ok=True)
    data=normalize(c)
    for k in ('key','lm_api_key'):data[k]=_protect(data[k])
    # Atomic replacement prevents corruption if the app stops while writing.
    fd,tmp=tempfile.mkstemp(prefix='settings-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
        if os.name!='nt':os.chmod(tmp,0o600)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
