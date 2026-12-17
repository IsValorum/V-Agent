import base64,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'agent'))
import pc_mcp
import mcp_prompt
from pc_mcp import _format_browser_snapshot,_clean_snapshot_href
import browser_mcp
from access_policy import AccessDenied,AccessPolicy

class BrowserSnapshotFormatTests(unittest.TestCase):
    def test_snapshot_keeps_selectors_inside_result_limit(self):
        items=[{'selector':'[data-val-ref="r-%d"]'%i,'tag':'a','type':'','text':'Element %d'%i,'href':'https://example.com/%d'%i} for i in range(100)]
        result={'ok':True,'title':'Test','url':'https://example.com/','text':'x'*20000,'items':items}
        output=_format_browser_snapshot(result,12000)
        self.assertLessEqual(len(output),7800)
        self.assertIn('Interactive elements:',output)
        self.assertIn('[data-val-ref="r-1"]',output)
        self.assertIn('text truncated',output)
    def test_text_only_uses_budget(self):
        result={'ok':True,'title':'Long','url':'https://example.com/','text':'y'*20000,'items':[]}
        output=_format_browser_snapshot(result,12000)
        self.assertLessEqual(len(output),7800)
        self.assertIn('y'*1000,output)
    def test_error_is_readable(self):
        output=_format_browser_snapshot({'ok':False,'error':'no window'},12000)
        self.assertIn('no window',output)
    def test_cleans_bing_tracking_redirects_and_utm_params(self):
        encoded='a1'+base64.urlsafe_b64encode(b'https://example.org/docs?utm_source=bing&id=7').decode().rstrip('=')
        bing_url=f'https://www.bing.com/ck/a?!&&p=123&u={encoded}&ntb=1'
        self.assertEqual(_clean_snapshot_href(bing_url),'https://example.org/docs?id=7')
    def test_cleans_google_and_duckduckgo_result_redirects_and_hides_opaque_google_tokens(self):
        google_old=('https://www.google.com/url?sa=t&source=web&rct=j&url='
                    'https%3A%2F%2Fexample.org%2Fdocs%3Futm_source%3Dgoogle%26id%3D7&ved=123')
        self.assertEqual(_clean_snapshot_href(google_old),'https://example.org/docs?id=7')
        ddg=('https://duckduckgo.com/l/?uddg='
             'https%3A%2F%2Fexample.org%2Fdocs%3Futm_source%3Dddg%26id%3D7&rut=abc')
        self.assertEqual(_clean_snapshot_href(ddg),'https://example.org/docs?id=7')
        opaque='https://www.google.com/goto?url=CAESTOKEN-that-would-be-truncated'
        self.assertEqual(_clean_snapshot_href(opaque),'https://www.google.com/goto')
    def test_snapshot_tells_the_model_to_click_search_redirects(self):
        result={'ok':True,'title':'Google','url':'https://www.google.com/search?q=x','text':'hit',
                'items':[{'selector':'[data-val-ref="r-1"]','tag':'a','text':'Example',
                          'href':'https://www.google.com/goto?url=CAESTOKEN'}]}
        output=_format_browser_snapshot(result,12000)
        self.assertIn('action="click"',output)
        self.assertIn('final url',output)
        self.assertNotIn('CAESTOKEN',output)
        direct={'ok':True,'text':'hit','items':[{'selector':'[data-val-ref="r-1"]','tag':'a',
                                                'href':'https://example.org/doc'}]}
        self.assertNotIn('Search-result links can be redirects',_format_browser_snapshot(direct,12000))
    def test_browser_search_schema_has_google_default(self):
        browser=next(tool for tool in pc_mcp.TOOLS if tool['name']=='browser')
        props=browser['inputSchema']['properties']
        self.assertIn('search',props['action']['enum'])
        self.assertEqual(props['engine']['default'],'google')
        self.assertEqual(set(props['engine']['enum']),{'google','bing','duckduckgo'})
        self.assertIn('query',props)
    def test_browser_search_calls_google_by_default_and_returns_snapshot(self):
        bodies=[]
        def fake_local_json(path,body=None,timeout=15):
            bodies.append(body)
            if body['action']=='navigate':
                return {'result':{'open':True,'url':body['args']['url']}}
            return {'result':{'ok':True,'title':'x - Google','url':body.get('url') or 'https://google.test',
                              'text':'Python 3.13 released','items':[]}}
        with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
            output=pc_mcp._browser_tool({'action':'search','query':'python 3.13'})
        self.assertEqual(bodies[0]['action'],'navigate')
        self.assertEqual(bodies[0]['args']['url'],'https://www.google.com/search?q=python+3.13')
        self.assertEqual(bodies[1]['action'],'snapshot')
        self.assertIn('search: google',output)
        self.assertIn('Python 3.13 released',output)
    def test_browser_search_can_select_bing_or_duckduckgo(self):
        bodies=[]
        def fake_local_json(path,body=None,timeout=15):
            bodies.append(body)
            return {'result':{'ok':True,'text':'hit','items':[]} if body['action']=='snapshot'
                               else {'open':True,'url':body['args']['url']}}
        for engine,url in [('bing','https://www.bing.com/search?q=x+y'),
                           ('duckduckgo','https://duckduckgo.com/?q=x+y')]:
            bodies.clear()
            with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
                pc_mcp._browser_tool({'action':'search','query':'x y','engine':engine})
            self.assertEqual(bodies[0]['args']['url'],url)
    def test_autobrowser_snapshot_trims_to_budget_and_caps_items(self):
        fake_page=MagicMock()
        fake_page.evaluate.return_value={
            'ok':True,'title':'T','url':'https://example.org','text':'hello',
            'items':[{'selector':f'[data-val-ref="v-{i}"]','tag':'a','text':'Item '*15,'href':'https://example.org/'+'x'*120} for i in range(80)]
        }
        with patch.object(browser_mcp,'_page',return_value=fake_page):
            raw=browser_mcp.snapshot(max_chars=1200,max_items=60)
        data=json.loads(raw)
        self.assertLess(len(data['items']),80)
        self.assertGreater(data['more_items'],0)
        self.assertLessEqual(len(json.dumps(data['items'])),6000)
        with patch.object(Path,'is_file',return_value=False),patch.dict('os.environ',{'VAL_BROWSER_PATH':'','VAL_EDGE_PATH':''}):
            with self.assertRaises(browser_mcp.CdpError) as err:
                browser_mcp._edge_path()
        self.assertIn('Edge',str(err.exception))
    def test_autobrowser_click_reports_new_tab_and_press_reports_navigation_submit(self):
        old_page=MagicMock();new_page=MagicMock()
        old_page.evaluate.side_effect=[
            'https://www.bing.com/search?q=a',
            {'ok':True,'tag':'a','text':'Result'},
            'https://www.bing.com/search?q=b',
            {'ok':True,'pressed':'Enter','submitted':False},
            'https://www.bing.com/search?q=b&form=QBRE',
        ]
        new_page.evaluate.side_effect=['complete','https://www.idealo.es/','Idealo','Idealo normal text']
        pages_calls=[
            [{'id':'t0','url':'https://www.bing.com/search?q=a'}],
            [{'id':'t0','url':'https://www.bing.com/search?q=a'},{'id':'t1','url':'https://www.idealo.es/'}],
            [{'id':'t0','url':'https://www.bing.com/search?q=a'},{'id':'t1','url':'https://www.idealo.es/'}],
            [{'id':'t0','url':'https://www.bing.com/search?q=a'},{'id':'t1','url':'https://www.idealo.es/'}],
            [{'id':'t0','url':'https://www.bing.com/search?q=b'}],
            [{'id':'t0','url':'https://www.bing.com/search?q=b'}],
        ]
        with patch.object(browser_mcp,'_page',return_value=old_page),patch.object(browser_mcp,'_list_pages',side_effect=pages_calls),patch.object(browser_mcp,'_connect_target',return_value=new_page):
            clicked=json.loads(browser_mcp.click('[data-val-ref="r1"]'))
        self.assertTrue(clicked['new_tab']);self.assertEqual(clicked['url'],'https://www.idealo.es/');self.assertEqual(clicked['tab_index'],1);self.assertEqual(clicked['active_index'],1);self.assertEqual(clicked['tab_count'],2)
        # First evaluate: press checks that the named selector exists before sending the key.
        old_page.evaluate.side_effect=[True,'https://www.bing.com/search?q=b',{'ok':True,'pressed':'Enter','submitted':False},'https://www.bing.com/search?q=new','complete','https://www.bing.com/search?q=new','Bing','Bing results']
        with patch.object(browser_mcp,'_page',return_value=old_page),patch.object(browser_mcp,'_list_pages',return_value=[{'id':'t0'}]):
            pressed=json.loads(browser_mcp.press('Enter','input[name=q]'))
        self.assertTrue(pressed['submitted']);self.assertTrue(pressed['navigated']);self.assertEqual(pressed['url'],'https://www.bing.com/search?q=new')
    def test_autobrowser_cookies_summarizes_by_default(self):
        fake_page=MagicMock()
        fake_page.send.return_value={'cookies':[{'name':'OParams','value':'x'*2000,'domain':'.bing.com','path':'/','secure':True,'httpOnly':True,'session':False}]}
        with patch.object(browser_mcp,'_page',return_value=fake_page):
            summary=json.loads(browser_mcp.cookies())
            full=json.loads(browser_mcp.cookies(include_values=True))
        self.assertEqual(summary['count'],1);self.assertEqual(summary['domains'],{'.bing.com':1})
        self.assertNotIn('value',summary['cookies'][0]);self.assertEqual(summary['cookies'][0]['value_len'],2000)
        self.assertEqual(full['cookies'][0]['value'],'x'*2000)
    def test_autobrowser_tabs_new_reports_active_index_and_server_gate_alternatives(self):
        fake_page=MagicMock();fake_page.evaluate.return_value='https://example.org/'
        pages=[{'id':'p0','url':'https://a.test','title':'A'},{'id':'p1','url':'https://example.org/','title':'B'}]
        with patch.dict(browser_mcp.STATE,{'port':9222,'target':pages[1]}),patch.object(browser_mcp,'_start'),patch.object(browser_mcp,'_http_json',return_value=pages[1]),patch.object(browser_mcp,'_connect_target',return_value=fake_page),patch.object(browser_mcp,'_navigate',return_value=fake_page),patch.object(browser_mcp,'_list_pages',return_value=pages):
            opened=json.loads(browser_mcp.tabs('new','https://example.org/'))
            listed=json.loads(browser_mcp.tabs('list'))
        self.assertEqual(opened['active_index'],1);self.assertTrue(opened['switched']);self.assertEqual(opened['tab_count'],2)
        self.assertEqual(listed['active_index'],1);self.assertTrue(listed['tabs'][1]['active'])
        hint=browser_mcp._server_gate_hint('https://duckduckgo.com/static-pages/home-error/418.html','DuckDuckGo - Protection. Privacy. Peace of mind.')
        self.assertTrue(hint['server_blocked']);self.assertIn('pc__browser',hint['alternatives'][0])
    def test_press_retries_when_autocomplete_consumes_first_enter(self):
        page=MagicMock()
        url=['https://www.bing.com/']
        calls=[]
        def eval_fn(expr):
            if expr=='location.href':return url[0]
            if expr=='document.readyState':return 'complete'
            if expr=='document.title':return 'Bing'
            if 'document.body.innerText' in expr:return 'Search results'
            calls.append(expr)
            if len(calls)==1:return {'ok':True,'pressed':'Enter','submitted':False}
            url[0]='https://www.bing.com/search?q=test'
            return {'ok':True,'pressed':'Enter','submitted':True}
        page.evaluate.side_effect=eval_fn
        with patch.object(browser_mcp,'_page',return_value=page),patch.object(browser_mcp,'_list_pages',return_value=[{'id':'t0'}]):
            out=json.loads(browser_mcp.press('Enter','input[name=q]'))
        self.assertTrue(out['submitted']);self.assertTrue(out['navigated']);self.assertEqual(len(calls),2)

    def test_snapshot_links_keep_long_hrefs_and_explain_how_to_follow_them(self):
        long_url='https://example.org/docs/'+'section-'*10+'detail?view=full'
        result={'ok':True,'title':'Docs','url':'https://example.org/start',
                'text':'Start','items':[{'selector':'[data-val-ref="r-1"]','tag':'a',
                                           'text':'Long link','href':long_url}]}
        output=_format_browser_snapshot(result,12000)
        self.assertIn(long_url,output)
        self.assertIn('To follow a link, use action="click"',output)
        self.assertIn('action="open" with a full http(s) URL',output)
        self.assertIn('Call action="snapshot" after navigating',output)

    def test_snapshot_reports_the_final_url_after_a_redirect(self):
        result={'ok':True,'title':'Final','url':'https://example.org/final/',
                'text':'Arrived','items':[{'selector':'[data-val-ref="r-1"]','tag':'a',
                                            'text':'Next','href':'https://example.org/next/'}]}
        output=_format_browser_snapshot(result,12000)
        self.assertIn('url: https://example.org/final/',output)
        self.assertIn('https://example.org/next/',output)
        self.assertNotIn('https://example.org/start',output)

    def test_browser_release_is_a_supported_action_and_reaches_the_bridge(self):
        browser=next(tool for tool in pc_mcp.TOOLS if tool['name']=='browser')
        self.assertIn('release',browser['inputSchema']['properties']['action']['enum'])
        bodies=[]
        def fake_local_json(path,body=None,timeout=15):
            bodies.append(body)
            return {'result':{'released':True}}
        with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
            result=json.loads(pc_mcp._browser_tool({'action':'release'}))
        self.assertEqual(bodies[0]['action'],'release')
        self.assertTrue(result['released'])
    def test_browser_upload_validates_paths_inside_the_workspace_and_sends_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'notes.txt').write_text('hola',encoding='utf-8'); outside=root.parent/'outside-upload.txt'
            bodies=[]
            def fake_local_json(path,body=None,timeout=15):
                bodies.append(body)
                return {'result':{'ok':True,'uploaded':True,'files':[{'name':'notes.txt','size':4}]}}
            with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
                result=json.loads(pc_mcp._browser_tool({'action':'upload','selector':'[data-val-ref="r1"]','paths':['notes.txt']},policy=AccessPolicy(root)))
            self.assertEqual(bodies[0]['action'],'upload')
            self.assertEqual(bodies[0]['args']['selector'],'[data-val-ref="r1"]')
            sent=bodies[0]['args']['files'][0]
            self.assertEqual(sent['name'],'notes.txt')
            self.assertEqual(base64.b64decode(sent['data']),b'hola')
            self.assertTrue(result['uploaded'])
            with self.assertRaises(AccessDenied):
                with patch.object(pc_mcp,'_local_json',return_value={'result':{}}):
                    pc_mcp._browser_tool({'action':'upload','selector':'x','paths':[str(outside)]},policy=AccessPolicy(root))
    def test_browser_upload_needs_selector_and_paths_and_is_in_the_schema(self):
        browser=next(tool for tool in pc_mcp.TOOLS if tool['name']=='browser')
        self.assertIn('upload',browser['inputSchema']['properties']['action']['enum'])
        self.assertIn('paths',browser['inputSchema']['properties'])
        with self.assertRaises(ValueError): pc_mcp._browser_tool({'action':'upload','paths':['x']})
        with self.assertRaises(ValueError): pc_mcp._browser_tool({'action':'upload','selector':'x','paths':[]})
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'one.txt').write_text('x',encoding='utf-8')
            with patch.object(pc_mcp,'_local_json',return_value={'result':{}}),patch.object(pc_mcp,'BROWSER_UPLOAD_MAX_FILES',0):
                with self.assertRaises(ValueError): pc_mcp._browser_tool({'action':'upload','selector':'x','paths':['one.txt']},policy=AccessPolicy(Path(tmp)))
    def test_browser_open_accepts_workspace_files_and_blocks_outside_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'workspace'; root.mkdir(); page=root/'mi página.html'; page.write_text('<h1>local</h1>',encoding='utf-8')
            outside=Path(tmp)/'outside.html'; outside.write_text('<h1>outside</h1>',encoding='utf-8')
            bodies=[]
            def fake_local_json(path,body=None,timeout=15):
                bodies.append(body);return {'result':{'open':True}}
            policy=AccessPolicy(root)
            with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
                pc_mcp._browser_tool({'action':'open','url':'mi página.html'},policy=policy)
                pc_mcp._browser_tool({'action':'navigate','url':page.resolve().as_uri()},full_access=True,policy=policy)
                pc_mcp._browser_tool({'action':'open','url':'https://example.org/page'},policy=policy)
            self.assertEqual(bodies[0]['args']['url'],page.resolve().as_uri())
            self.assertEqual(bodies[1]['args']['url'],page.resolve().as_uri())
            self.assertEqual(bodies[2]['args']['url'],'https://example.org/page')
            with self.assertRaises(AccessDenied):
                pc_mcp._browser_tool({'action':'open','url':str(outside)},policy=policy)
            with self.assertRaises(ValueError):
                pc_mcp._browser_tool({'action':'open','url':'./missing.html'},policy=policy)
            with self.assertRaises(ValueError):
                pc_mcp._browser_tool({'action':'open','url':'file://server/share/a.html'},policy=policy)
    def test_browser_instructions_are_compact_without_losing_requirements(self):
        text=mcp_prompt.DESCRIPTIONS['pc__browser']
        self.assertLess(len(text),1000)
        for phrase in ('works with panel closed','search (query; google|bing|duckduckgo)','absolute link URLs','then snapshot',
                       'Search results may redirect','final url in reply','never decode redirects with eval',
                       'keeps control until turn end','closing panel does not release it','release (panel stays)',
                       'close (hides and releases)','eval only for specific advanced extraction','upload (selector, paths)',
                       'auto-handled JS dialogs'):
            self.assertIn(phrase,text)
        self.assertEqual(next(t for t in pc_mcp.TOOLS if t['name']=='browser')['description'],text)
    def test_browser_file_picker_accepts_any_local_file(self):
        import pick_model_file
        self.assertEqual(pick_model_file._title('browser'),'Abrir archivo local')
        self.assertIn(('Todos los archivos','*.*'),pick_model_file._filetypes('browser'))
    def test_autobrowser_open_flags_google_sorry_and_cloudflare_challenge(self):
        for target_url,title,body in [
            ('https://www.google.com/sorry/index?continue=x','https://www.google.com/sorry/index','Our systems have detected unusual traffic from your computer network.'),
            ('https://example.com/cdn-cgi/challenge-platform','Just a moment...','Enable JavaScript and cookies to continue challenge-platform'),
            ('https://search.marginalia.nu/search?query=test','agent harness - Marginalia Search','Wait A Moment — The search engine is currently seeing a lot of fairly aggressive bot activity. Please wait for 1 seconds before proceeding.'),
            ('https://example.org/app','App','Checking your browser before accessing this site...'),
        ]:
            fake_page=MagicMock()
            fake_page.evaluate.side_effect=[target_url,title,body]
            with patch.object(browser_mcp,'_navigate',return_value=fake_page),patch.object(browser_mcp,'_list_pages',return_value=[{'id':'p0'}]):
                opened=json.loads(browser_mcp.open(target_url))
            self.assertTrue(opened.get('server_blocked'),msg=target_url)
            self.assertIn('user_suggestion',opened)
        snap_js=browser_mcp._snapshot_js(12000,50)
        self.assertIn('shadowRoot',snap_js);self.assertIn('contentDocument',snap_js)
        self.assertIn('shadowRoot',browser_mcp._FIND_EL_JS);self.assertIn('contentDocument',browser_mcp._FIND_EL_JS)
    def test_autobrowser_marginalia_real_results_and_empty_results_not_blocked(self):
        real_page=MagicMock()
        real_page.evaluate.side_effect=[
            'https://search.marginalia.nu/search?query=agent+harness',
            'agent harness - Marginalia Search',
            {'head':'Wait A Moment hidden banner\nAgent Harness | Atomic CRM','len':2500,'links':5},
        ]
        with patch.object(browser_mcp,'_navigate',return_value=real_page),patch.object(browser_mcp,'_list_pages',return_value=[{'id':'p0'}]):
            opened=json.loads(browser_mcp.open('https://search.marginalia.nu/search?query=agent+harness'))
        self.assertFalse(opened.get('server_blocked',False))
        self.assertFalse(opened.get('empty_results',False))
        empty_page=MagicMock()
        empty_page.evaluate.side_effect=[
            'https://search.marginalia.nu/search?query=agente',
            'agente - Marginalia Search',
            {'head':'No search results found. Marginalia Search only supports queries in the English language.','len':120,'links':0},
        ]
        with patch.object(browser_mcp,'_navigate',return_value=empty_page),patch.object(browser_mcp,'_list_pages',return_value=[{'id':'p0'}]):
            opened_empty=json.loads(browser_mcp.open('https://search.marginalia.nu/search?query=agente'))
        self.assertFalse(opened_empty.get('server_blocked',False))
        self.assertTrue(opened_empty.get('empty_results'))
        wait_page=MagicMock()
        wait_page.evaluate.side_effect=[
            'https://search.marginalia.nu/search?query=test',
            'test - Marginalia Search',
            {'head':'Wait A Moment - seeing a lot of fairly aggressive bot activity.','len':90,'links':0},
        ]
        with patch.object(browser_mcp,'_navigate',return_value=wait_page),patch.object(browser_mcp,'_list_pages',return_value=[{'id':'p0'}]):
            opened_wait=json.loads(browser_mcp.open('https://search.marginalia.nu/search?query=test'))
        self.assertTrue(opened_wait.get('server_blocked'))
        self.assertEqual(opened_wait.get('gate_kind'),'interstitial')

if __name__=='__main__':unittest.main()
