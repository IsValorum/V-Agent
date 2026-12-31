import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'agent'),str(ROOT/'web_mcp')]
from mcp_options import MCPOptions,defaults

class MCPOptionsTests(unittest.TestCase):
    def test_persistence_and_workers_reload(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'options.json';writer=MCPOptions(path);worker=MCPOptions(path)
            self.assertEqual(worker.get(),defaults())
            writer.save({'duckduckgo':{'count':3,'visit_tokens':256},'pc':{'command_timeout':25}})
            self.assertEqual(worker.get()['search']['count'],3)
            writer.save({'search':{'count':7}})
            self.assertEqual(worker.get()['search']['count'],7)
            self.assertEqual(worker.get()['search']['visit_tokens'],256)
            self.assertEqual(worker.get()['pc']['command_timeout'],25)
    def test_validation_is_atomic(self):
        with tempfile.TemporaryDirectory() as folder:
            store=MCPOptions(Path(folder)/'options.json');before=store.save({'pc':{'command_timeout':45}})
            for body in ({'pc':{'command_timeout':True}},{'duckduckgo':{'visit_tokens':-1}},{'documents':{'max_pages':-1}},{'documents':{'extract_mode':'pdf'}},{'pc':{'root':'C:\\'}},{'unknown':{}},{'duckduckgo':{'count':1.5}}):
                with self.assertRaises(ValueError):store.save(body)
                self.assertEqual(store.get(),before)
    def test_browser_page_cleaning_option_defaults_on_and_can_be_turned_off(self):
        with tempfile.TemporaryDirectory() as folder:
            store=MCPOptions(Path(folder)/'options.json')
            self.assertIs(store.get()['pc']['browser_clean'], True)
            saved=store.save({'pc':{'browser_clean':False}})
            self.assertIs(saved['pc']['browser_clean'], False)
            self.assertIs(store.get()['pc']['browser_clean'], False)
            with self.assertRaises(ValueError):
                store.save({'pc':{'browser_clean':'yes'}})
    def test_visit_supports_unlimited_and_high_budgets(self):
        import buscador_mcp as web
        long_text='palabra larga '*3000  # ~42000 chars (> 11500 old cap)
        settings_30k={**defaults()['search'],'visit_tokens':30000,'max_result_chars':0}
        with patch.object(web,'options',return_value=settings_30k),patch.object(web,'read_public_page',return_value=long_text):
            data=json.loads(web.web_visit('https://example.com/big'))
            self.assertEqual(data['content'],long_text)
            self.assertFalse(data['has_more'])
        settings_inf={**defaults()['search'],'visit_tokens':0,'max_result_chars':0}
        with patch.object(web,'options',return_value=settings_inf),patch.object(web,'read_public_page',return_value=long_text):
            data=json.loads(web.web_visit('https://example.com/inf'))
            self.assertEqual(data['content'],long_text)
            self.assertFalse(data['has_more'])
    def test_visit_preserves_json_and_continuation(self):
        import buscador_mcp as web
        settings={**defaults()['search'],'visit_tokens':256,'max_result_chars':1000}
        with patch.object(web,'options',return_value=settings),patch.object(web,'read_public_page',return_value='quoted "text"\n'*1000):
            first=web.web_visit('https://example.com')
            data=json.loads(first);self.assertLessEqual(len(first),1000);self.assertTrue(data['has_more'])
            second=json.loads(web.web_visit('https://example.com',offset=data['next_offset'],page_id=data['page_id']))
            self.assertEqual(second['offset'],len(data['content']))
            self.assertEqual(data['content']+second['content'],('quoted "text"\n'*1000)[:second['next_offset']])
    def test_search_uses_user_settings_only_and_never_exposes_overrides_to_model(self):
        import inspect
        import buscador_mcp as web
        params = set(inspect.signature(web.web_search).parameters)
        self.assertNotIn('region', params)
        self.assertNotIn('timelimit', params)
        self.assertNotIn('count', params)
        self.assertNotIn('language', params)
        self.assertNotIn('provider', params)
        settings={**defaults()['search'],'count':7,'region':'de-de','timelimit':'w','language':'en','provider':'yandex'}
        with patch.object(web,'options',return_value=settings),patch.object(web,'search',return_value=[]) as search:
            web.web_search('docs')
            self.assertEqual(search.call_args.kwargs['count'],7)
            self.assertEqual(search.call_args.kwargs['region'],'us-en')
            self.assertEqual(search.call_args.kwargs['timelimit'],'w')
            self.assertEqual(search.call_args.kwargs['provider'],'yandex')
    def test_search_tops_up_to_requested_count_and_ignores_unsupported_timelimit(self):
        import busqueda_local as local
        calls = []
        class Client:
            def __init__(self,**kwargs):pass
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def text(self, query, **kwargs):
                calls.append((kwargs.get('backend'), kwargs.get('timelimit')))
                b = kwargs.get('backend')
                if b == 'yahoo':
                    return [{'title':'R1','href':'https://a.example/1','body':'one'}]
                return [
                    {'title':'R1','href':'https://a.example/1','body':'dup'},
                    {'title':'R2','href':'https://b.example/2','body':'two'},
                    {'title':'R3','href':'https://c.example/3','body':'three'},
                    {'title':'R4','href':'https://d.example/4','body':'four'},
                ]
        with patch('ddgs.DDGS', Client):
            out = local.search('test', count=4, timelimit='m')
            self.assertEqual(len(out), 4)
            self.assertEqual([r['link'] for r in out], ['https://a.example/1','https://b.example/2','https://c.example/3','https://d.example/4'])
    def test_search_filters_marked_ads(self):
        import busqueda_local as local
        results=[{'title':'Ad','href':'https://ads.example','sponsored':True},{'title':'Docs','href':'https://docs.python.org','body':'Python'}]
        class Client:
            def __init__(self,**kwargs):pass
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def text(self,*args,**kwargs):return results
        with patch('ddgs.DDGS',Client):
            self.assertEqual([x['title'] for x in local.search('Python',filter_ads=True)],['Docs'])
            self.assertEqual(len(local.search('Python',filter_ads=False)),2)

if __name__=='__main__':unittest.main()
