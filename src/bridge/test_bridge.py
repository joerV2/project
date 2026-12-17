import json, tempfile, unittest, threading
from pathlib import Path
from unittest.mock import patch, Mock
import httpx
from bridge import Bridge, select_models, validate_url, check_api, inspect_connections, StreamReader, effective_context, is_context_error
from settings import save_settings, read_settings, normalize

ROWS=[{'type':'llm','key':'gemma','variants':['gemma@q4','gemma@q8'],'selected_variant':'gemma@q4','loaded_instances':[{'id':'gemma','config':{'parallel':2}}],'capabilities':{'vision':True}}, {'type':'llm','key':'bonsai','loaded_instances':[],'capabilities':{'vision':False}}, {'type':'embedding','key':'embed','loaded_instances':[]}]
class BridgeTests(unittest.TestCase):
    def test_only_valid_roles(self):
        self.assertEqual(set(select_models(ROWS,{'fast':'gemma','smart':'missing'})),{'fast'})
        self.assertEqual(select_models(ROWS,{'fast':'','smart':'embed'}),{})
        self.assertTrue(select_models(ROWS,{'fast':'gemma@q4'})['fast']['loaded'])
        self.assertFalse(select_models(ROWS,{'fast':'gemma@q8'})['fast']['loaded'])
        self.assertEqual(select_models(ROWS,{'fast':'gemma@q8'})['fast']['load_id'],'gemma@q8')
        self.assertFalse(select_models(ROWS,{'smart':'bonsai'})['smart']['vision'])
    def test_probe_does_not_poll(self):
        seen=[]
        def handler(req):
            seen.append(req.url.path)
            if req.headers.get('authorization')=='Bearer good':return httpx.Response(404,json={'detail':'Задание не принадлежит мосту'})
            return httpx.Response(401,json={'detail':'Неверный ключ моста'})
        with httpx.Client(transport=httpx.MockTransport(handler),headers={'Authorization':'Bearer good'}) as c:check_api(c,'https://example.test/api')
        with httpx.Client(transport=httpx.MockTransport(handler)) as c:
            with self.assertRaises(RuntimeError):check_api(c,'https://example.test/api')
        self.assertTrue(all('/bridge/jobs/' in v and v.endswith('/report') for v in seen))
    def test_missing_route_not_valid(self):
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(404,json={'detail':'Not Found'}))) as c:
            with self.assertRaises(RuntimeError):check_api(c,'https://example.test/api')
    def test_check_both_independent(self):
        real=httpx.Client
        def factory(**kw):
            def handler(r):
                if r.url.host=='localhost':return httpx.Response(401)
                return httpx.Response(404,json={'detail':'Задание не принадлежит мосту'})
            return real(transport=httpx.MockTransport(handler),**kw)
        with patch('bridge.httpx.Client',side_effect=factory):
            c=normalize({'lm_url':'http://localhost:1234','username':'home-pc','key':'good'})
            r=inspect_connections(c)
        self.assertFalse(r['lm_ok']);self.assertTrue(r['api_ok']);self.assertEqual(r['models'],{})
    def test_settings(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'settings.json';c=normalize({'key':'token','lm_api_key':'secret','models':{'fast':'gemma','smart':''}})
            save_settings(c,p);self.assertEqual(read_settings(p)[0],c)
            self.assertFalse(list(Path(d).glob('*.tmp')))
            p.write_text('{');self.assertTrue(read_settings(p)[1])
    def test_url(self):
        self.assertEqual(validate_url('http://127.0.0.1:1234/v1/',local=True),'http://127.0.0.1:1234')
        self.assertEqual(validate_url('http://localhost:1234/api/v1',local=True),'http://localhost:1234')
        for u in ['http://example.test/api','https://foo:bar@example.test/api','https://example.test/api?x=1']:
            with self.assertRaises(ValueError):validate_url(u)
    def test_effective_context_for_adaptive_jobs(self):
        self.assertEqual(effective_context({'instances':[{'id':'one','config':{'context_length':16384}}],'native':{'max_context_length':131072}},'smart',{}),16384)
        self.assertIsNone(effective_context({'instances':[{'id':'one'}]},'smart',{}))
        self.assertEqual(effective_context({'instances':[],'native':{'max_context_length':32768}},'smart',{}),32768)
        self.assertEqual(effective_context({'instances':[]},'smart',{}),49152)
        self.assertTrue(is_context_error('context_length_exceeded'))
        self.assertFalse(is_context_error('HTTP 401 Unauthorized'))
    def test_adaptive_usage_report(self):
        real_client=httpx.AsyncClient
        bridge=Bridge.__new__(Bridge); bridge.stop=threading.Event();bridge.load_lock=threading.Lock()
        bridge.c={};bridge.lm='http://localhost:1234';bridge.local_headers={};bridge.emit=Mock();bridge.report=Mock(return_value=False)
        bridge.inventory=Mock(return_value={'smart':{'instances':[{'id':'already-loaded','config':{'context_length':49152}}]}})
        def handler(request):
            return httpx.Response(200,json={'choices':[{'message':{'content':'{"cards":[]}'},'finish_reason':'stop'}],'usage':{'prompt_tokens':10000,'completion_tokens':7159,'completion_tokens_details':{'reasoning_tokens':2048}}})
        def factory(**kw):return real_client(transport=httpx.MockTransport(handler),**kw)
        job={'id':'test','model':'smart','payload':{'thinking_budget_tokens':2048},'context_required':30000}
        with patch('bridge.httpx.AsyncClient',side_effect=factory):bridge.execute(job,threading.Event())
        bridge.report.assert_called_with(job,'done',content='{"cards":[]}',completion_tokens=7159,prompt_tokens=10000,reasoning_tokens=2048)
    def test_role_specific_context_on_new_load(self):
        for role,expected in [('fast',32768),('smart',49152)]:
            bridge=Bridge.__new__(Bridge); bridge.stop=threading.Event();bridge.load_lock=threading.Lock()
            bridge.c={'context_length':32768};bridge.lm='http://localhost:1234';bridge.emit=Mock();bridge.report=Mock(return_value=False)
            bridge.inventory=Mock(return_value={role:{'instances':[],'load_id':'test-model'}});bridge.lm_client=Mock()
            # Stop at load so the test cannot invoke a real inference server.
            bridge.lm_client.post.side_effect=RuntimeError('test stop')
            bridge.execute({'id':'test','model':role,'payload':{}},threading.Event())
            bridge.lm_client.post.assert_called_once_with('http://localhost:1234/api/v1/models/load',json={'model':'test-model','context_length':expected,'offload_kv_cache_to_gpu':True,'echo_load_config':True})
    def test_already_loaded_model_not_reloaded(self):
        bridge=Bridge.__new__(Bridge); bridge.stop=threading.Event();bridge.load_lock=threading.Lock()
        bridge.c={'context_length':32768};bridge.lm='http://localhost:1234';bridge.emit=Mock();bridge.report=Mock(return_value=False)
        bridge.lm_client=Mock()
        def inventory():
            bridge.stop.set()  # Stop before inference, after selecting the loaded instance.
            return {'smart':{'instances':[{'id':'already-loaded'}],'load_id':'test-model'}}
        bridge.inventory=inventory
        bridge.execute({'id':'test','model':'smart','payload':{}},threading.Event())
        bridge.lm_client.post.assert_not_called()
    def test_budget_sent_to_lm_studio(self):
        real_client=httpx.AsyncClient
        for role,original,expected in [('fast',{'thinking_budget_tokens':2048},2048),('smart',{'thinking_budget_tokens':2048},2048),('smart',{'thinking_budget_tokens':4096},4096),('smart',{'reasoning_budget_tokens':1024},1024),('smart',{'reasoning_budget_tokens':1024,'thinking_budget_tokens':4096},4096),('fast',{},None)]:
            bridge=Bridge.__new__(Bridge); bridge.stop=threading.Event();bridge.load_lock=threading.Lock()
            bridge.c={};bridge.lm='http://localhost:1234';bridge.local_headers={};bridge.emit=Mock();bridge.report=Mock(return_value=False)
            bridge.inventory=Mock(return_value={role:{'instances':[{'id':'already-loaded'}]}})
            seen=[]
            def handler(request):
                seen.append(json.loads(request.content))
                return httpx.Response(200,json={'choices':[{'message':{'content':'{"cards":[]}'},'finish_reason':'stop'}],'usage':{'completion_tokens':149,'completion_tokens_details':{'reasoning_tokens':127}}})
            def factory(**kw):return real_client(transport=httpx.MockTransport(handler),**kw)
            with patch('bridge.httpx.AsyncClient',side_effect=factory):
                bridge.execute({'id':'test','model':role,'payload':original},threading.Event())
            self.assertEqual(len(seen),1)
            self.assertNotIn('reasoning_budget_tokens',seen[0])
            self.assertEqual(seen[0].get('thinking_budget_tokens'),expected)
            bridge.report.assert_called_with({'id':'test','model':role,'payload':original},'done',content='{"cards":[]}',completion_tokens=149)

    def test_reasoning_usage(self):
        r=StreamReader(lambda _:None)
        r.feed({'choices':[],'usage':{'completion_tokens':5000,'completion_tokens_details':{'reasoning_tokens':1024}}})
        self.assertEqual(r.reasoning_tokens,1024);self.assertEqual(r.completion_tokens,5000)
    def test_usage_after_finish(self):
        r=StreamReader(lambda _:None)
        r.feed({'choices':[{'delta':{'content':'{"cards":[]}'},'finish_reason':'stop'}]})
        r.feed({'choices':[],'usage':{'prompt_tokens':2000,'completion_tokens':4521,'total_tokens':6521}})
        self.assertEqual(r.completion_tokens,4521)
        self.assertEqual(r.result(),'{"cards":[]}')
    def test_stream(self):
        events=[];r=StreamReader(events.append)
        r.feed({'choices':[{'delta':{'reasoning_content':'analysis'}}]})
        r.feed({'choices':[{'delta':{'content':'{"cards":[]}'},'finish_reason':'stop'}]})
        self.assertEqual(r.result(),'{"cards":[]}');self.assertEqual(events,['thinking','generating'])
        r=StreamReader(events.append);r.feed({'choices':[{'delta':{},'finish_reason':'length'}]})
        with self.assertRaises(RuntimeError):r.result()

if __name__=='__main__':unittest.main()
