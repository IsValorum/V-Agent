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
        self.assertLessEqual(len(output),12000)
        self.assertIn('Interactive elements:',output)
        self.assertIn('[data-val-ref="r-1"]',output)
        self.assertIn('text truncated',output)
    def test_text_only_uses_budget(self):
        result={'ok':True,'title':'Long','url':'https://example.com/','text':'y'*20000,'items':[]}
        output=_format_browser_snapshot(result,12000)
        self.assertLessEqual(len(output),12000)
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
    def test_browser_search_empty_shell_note_only_applies_to_successful_snapshots(self):
        def fake_local_json(path,body=None,timeout=15):
            if body['action']=='navigate':
                return {'result':{'open':True,'url':body['args']['url']}}
            return {'result':fake_local_json.snapshot}
        with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
            fake_local_json.snapshot={'ok':True,'title':'Search','url':'https://google.test','text':'','items':[]}
            empty=pc_mcp._browser_tool({'action':'search','query':'x'})
            fake_local_json.snapshot={'ok':False,'error':'bridge went away'}
            failed=pc_mcp._browser_tool({'action':'search','query':'x'})
        self.assertIn('No readable results',empty)
        self.assertIn('bridge went away',failed)
        self.assertNotIn('No readable results',failed)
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
            raw=browser_mcp.snapshot(max_items=60)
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
        for phrase in ('works with panel closed','Local URLs follow workspace policy','tab_index for any tab',
                       'open_tabs, read_tabs and queries[] run in parallel','=== TAB === blocks','absolute link URLs',
                       'auto-handled JS dialogs','then snapshot','Search results may redirect','final url in reply',
                       'never decode redirects with eval','keeps control until turn end',
                       'Closing the panel does not release it','release (panel stays)','close (hides and releases)',
                       'eval only for specific advanced extraction'):
            self.assertIn(phrase,text)
        self.assertNotIn(';',text)
        self.assertNotIn(':',text)
        raw = next(t for t in pc_mcp.TOOLS if t['name']=='browser')
        compacted = mcp_prompt.compact_tools([{'type':'function','function':{'name':'pc__browser','description':raw['description'],'parameters':raw['inputSchema']}}])[0]['function']['description']
        self.assertIn(text, compacted)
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

    def test_browser_search_supports_tabs_and_scroll_action(self):
        browser=next(tool for tool in pc_mcp.TOOLS if tool['name']=='browser')
        props=browser['inputSchema']['properties']
        self.assertIn('scroll',props['action']['enum'])
        self.assertEqual(set(props['tab']['enum']),{'all','images','news','videos'})
        self.assertEqual(set(props['direction']['enum']),{'down','up','top','bottom'})
        bodies=[]
        def fake_local_json(path,body=None,timeout=15):
            bodies.append(body)
            if body['action']=='snapshot':
                return {'result':{'ok':True,'title':'News','url':bodies[0]['args']['url'],'text':'headline','items':[]}}
            if body['action']=='scroll':
                return {'result':{'ok':True,'scrolled':body['args']['direction'],'scrollY':600,'maxScrollY':1800}}
            return {'result':{'open':True,'url':body['args']['url']}}
        cases=[
            ('google','images','https://www.google.com/search?q=cat&udm=2'),
            ('google','news','https://www.google.com/search?q=cat&tbm=nws'),
            ('duckduckgo','images','https://duckduckgo.com/?q=cat&ia=images&iax=images'),
            ('duckduckgo','news','https://duckduckgo.com/?q=cat&ia=news&iar=news'),
            ('bing','videos','https://www.bing.com/videos/search?q=cat'),
        ]
        for engine,tab,expected_url in cases:
            bodies.clear()
            with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
                out=pc_mcp._browser_tool({'action':'search','query':'cat','engine':engine,'tab':tab})
            self.assertEqual(bodies[0]['args']['url'],expected_url)
            self.assertIn(f'search: {engine} ({tab})',out)
        bodies.clear()
        with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
            scrolled=json.loads(pc_mcp._browser_tool({'action':'scroll','direction':'down'}))
        self.assertEqual(bodies[0],{'action':'scroll','args':{'direction':'down'},'timeout':35})
        self.assertEqual(scrolled['scrolled'],'down')

    def test_snapshot_strips_noise_dedups_hrefs_handles_captcha_and_formats_images(self):
        # Case-insensitive tracking params and javascript: href removal
        self.assertEqual(_clean_snapshot_href('https://www.bing.com/news/search?q=python&FORM=HDRSC7&utm_source=x'),
                         'https://www.bing.com/news/search?q=python')
        self.assertEqual(_clean_snapshot_href('javascript:void(0)'),'')
        # Noise labels, duplicate URLs and Images section formatting
        result={
            'ok':True,'title':'Python Images','url':'https://duckduckgo.com/?q=python&ia=images',
            'text':'Python logo images',
            'images':[{'title':'Python Logo','size':'800x800','url':'https://python.org/logo','image':'https://python.org/logo.png'}],
            'items':[
                {'selector':'[data-val-ref="v1-1"]','tag':'button','type':'button','text':'Buscar con la voz'},
                {'selector':'[data-val-ref="v1-2"]','tag':'button','type':'button','text':'Menú'},
                {'selector':'[data-val-ref="v1-3"]','tag':'a','text':'Python.org','href':'https://www.python.org/'},
                {'selector':'[data-val-ref="v1-4"]','tag':'a','text':'Python.org duplicate','href':'https://www.python.org/'},
            ],
        }
        out=_format_browser_snapshot(result,12000)
        self.assertNotIn('Buscar con la voz',out)
        self.assertNotIn('Menú',out)
        self.assertEqual(out.count('https://www.python.org/'),1)
        self.assertIn('Images:',out)
        self.assertIn('img=https://python.org/logo.png',out)
        # CAPTCHA detection returns concise English guidance and hides opaque /sorry/ tokens
        cap=_format_browser_snapshot({
            'ok':True,'title':'Google','url':'https://www.google.com/sorry/index?continue=x&q=SECRETTOKEN',
            'text':'Our systems have detected unusual traffic. reCAPTCHA',
            'items':[{'selector':'[data-val-ref="v2-1"]','tag':'a','text':'Why?','href':'https://www.google.com/sorry/index?q=SECRETTOKEN'}]
        },12000)
        self.assertIn('CAPTCHA',cap)
        self.assertIn('change engine parameter',cap)
        self.assertIn('do not attempt to bypass',cap)
        self.assertNotIn('SECRETTOKEN',cap)

    def test_browser_tabs_actions_new_tab_and_multi_tab_indicator(self):
        browser=next(tool for tool in pc_mcp.TOOLS if tool['name']=='browser')
        props=browser['inputSchema']['properties']
        self.assertIn('tabs',props['action']['enum'])
        self.assertEqual(set(props['tab_action']['enum']),{'list','new','switch','close'})
        self.assertIn('tab_index',props)
        self.assertIn('new_tab',props)
        bodies=[]
        def fake_local_json(path,body=None,timeout=15):
            bodies.append(body)
            if body['action']=='tabs':
                return {'result':{'active_index':1,'tab_count':2,'tabs':[
                    {'index':0,'active':False,'title':'One','url':'https://example.org/?utm_source=x'},
                    {'index':1,'active':True,'title':'Two','url':'https://python.org/'},
                ]}}
            if body['action']=='snapshot':
                return {'result':{'ok':True,'title':'Two','url':'https://python.org/','tab_index':1,'tab_count':2,'text':'body','items':[]}}
            return {'result':{'open':True,'url':body['args'].get('url',''),'tab_index':1,'tab_count':2}}
        with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
            listed=json.loads(pc_mcp._browser_tool({'action':'tabs'}))
            self.assertEqual(listed['tabs'][0]['url'],'https://example.org/')
            pc_mcp._browser_tool({'action':'tabs','tab_action':'switch','tab_index':0})
            self.assertEqual(bodies[-1]['args'],{'tab_action':'switch','tab_index':0})
            pc_mcp._browser_tool({'action':'tabs','tab_action':'close','tab_index':1})
            self.assertEqual(bodies[-1]['args'],{'tab_action':'close','tab_index':1})
            pc_mcp._browser_tool({'action':'open','url':'https://python.org/','new_tab':True})
            self.assertTrue(bodies[-1]['args'].get('new_tab'))
            snap=pc_mcp._browser_tool({'action':'snapshot'})
            self.assertIn('tab: 2/2',snap)
        with self.assertRaises(ValueError):
            pc_mcp._browser_tool({'action':'tabs','tab_action':'switch'})
        for bad in (-1, True, 'abc'):
            with self.assertRaises(ValueError):
                pc_mcp._browser_tool({'action':'tabs','tab_action':'switch','tab_index':bad})

    def test_parallel_open_tabs_read_tabs_queries_and_tab_id_pinning(self):
        browser=next(tool for tool in pc_mcp.TOOLS if tool['name']=='browser')
        props=browser['inputSchema']['properties']
        self.assertIn('open_tabs',props['action']['enum'])
        self.assertIn('read_tabs',props['action']['enum'])
        self.assertIn('urls',props)
        self.assertIn('queries',props)
        self.assertIn('tab_indices',props)
        bodies=[]
        def fake_local_json(path,body=None,timeout=15):
            bodies.append(body)
            if body['action']=='navigate':
                return {'result':{'open':True,'url':body['args']['url'],'tab_id':'tab9','tab_index':1,'tab_count':2}}
            if body['action']=='snapshot':
                return {'result':{'ok':True,'title':'Pinned','url':'https://example.org/','tab_index':1,'tab_count':2,'text':'pinned body','items':[]}}
            if body['action'] in ('open_tabs','read_tabs'):
                return {'result':{'tab_count':2,'active_index':0,'results':[
                    {'ok':True,'tab_index':0,'tab_id':'tab1','title':'Alpha','url':'https://alpha.test/',
                     'data':{'ok':True,'title':'Alpha','url':'https://alpha.test/','text':'Alpha content','items':[]}},
                    {'ok':True,'tab_index':1,'tab_id':'tab2','title':'Beta','url':'https://beta.test/',
                     'data':{'ok':True,'title':'Beta','url':'https://beta.test/','text':'Beta content','items':[]}},
                ]}}
            return {'result':{'ok':True}}
        with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
            # Single search pins tab_id so concurrent searches never cross tabs
            pc_mcp._browser_tool({'action':'search','query':'alpha','new_tab':True})
            self.assertEqual(bodies[-1]['args'].get('tab_id'),'tab9')
            # Multi-query search runs via open_tabs and separates results clearly
            multi_q=pc_mcp._browser_tool({'action':'search','queries':['q1','q2'],'engine':'duckduckgo'})
            self.assertEqual(bodies[-1]['action'],'open_tabs')
            self.assertIn('=== TAB 1 (tab_index=0 | search: duckduckgo | query: q1) ===',multi_q)
            self.assertIn('=== TAB 2 (tab_index=1 | search: duckduckgo | query: q2) ===',multi_q)
            self.assertIn('Alpha content',multi_q)
            self.assertIn('Beta content',multi_q)
            # open_tabs opens & reads multiple URLs cleanly separated
            opened=pc_mcp._browser_tool({'action':'open_tabs','urls':['https://alpha.test/','https://beta.test/']})
            self.assertIn('=== TAB 1 (tab_index=0) ===',opened)
            self.assertIn('=== TAB 2 (tab_index=1) ===',opened)
            # read_tabs reads selected tabs without switching 1-by-1
            read_out=pc_mcp._browser_tool({'action':'read_tabs','tab_indices':[0,1],'mode':'text'})
            self.assertEqual(bodies[-1]['args']['tab_indices'],[0,1])
            self.assertIn('Alpha content',read_out)
            self.assertIn('Beta content',read_out)
            # Direct tab_index targeting on snapshot
            pc_mcp._browser_tool({'action':'snapshot','tab_index':1})
            self.assertEqual(bodies[-1]['args']['tab_index'],1)
        # Missing URL on open/navigate fails immediately in English
        with self.assertRaises(ValueError):
            pc_mcp._browser_tool({'action':'open'})
        # Multi-tab snapshot stays bounded and prints guidance only once
        heavy={'tab_count':4,'active_index':0,'results':[
            {'ok':True,'tab_index':i,'title':f'T{i}','url':f'https://t{i}.test/',
             'data':{'ok':True,'title':f'T{i}','url':f'https://t{i}.test/','text':'z'*8000,
                     'items':[{'selector':f'[data-val-ref="v-{i}-{j}"]','tag':'a','text':f'Link {j}','href':f'https://t{i}.test/{j}'} for j in range(40)]}}
            for i in range(4)
        ]}
        multi_fmt=pc_mcp._format_multi_tab_results(heavy,'snapshot',12000,'Parallel search results')
        self.assertLess(len(multi_fmt),13500)
        self.assertEqual(multi_fmt.count('Pass tab_index with click/snapshot/text'),1)
        self.assertNotIn('To follow a link, use action="click"',multi_fmt)

    def test_multi_tab_has_no_hard_cap(self):
        browser=next(tool for tool in pc_mcp.TOOLS if tool['name']=='browser')
        self.assertNotIn('max_chars',browser['inputSchema']['properties'])
        # Full page snapshot without max_chars does not choke a 20K page down to 5K
        big_text='Paragraph content with real facts. '*600
        full_snap=pc_mcp._format_browser_snapshot({'ok':True,'title':'Long Doc','url':'https://docs.example/guide','text':big_text,'items':[]},None,action='snapshot')
        self.assertGreater(len(full_snap),18000)
        self.assertNotIn('[text truncated',full_snap)
        bodies=[]
        def fake_local_json(path,body=None,timeout=15):
            bodies.append(body)
            urls=body['args'].get('urls') or []
            return {'result':{'tab_count':len(urls),'active_index':0,'results':[
                {'ok':True,'tab_index':i,'title':f'P{i}','url':u,
                 'data':{'ok':True,'title':f'P{i}','url':u,'text':f'Body {i}','items':[]}}
                for i,u in enumerate(urls)
            ]}}
        eight=[f'https://site{i}.test/' for i in range(8)]
        with patch.object(pc_mcp,'_local_json',side_effect=fake_local_json):
            out=pc_mcp._browser_tool({'action':'open_tabs','urls':eight})
            self.assertEqual(len(bodies[-1]['args']['urls']),8)
            self.assertIn('=== TAB 8 (tab_index=7) ===',out)
            qs=[f'topic {i}' for i in range(6)]
            pc_mcp._browser_tool({'action':'search','queries':qs,'engine':'duckduckgo'})
            self.assertEqual(len(bodies[-1]['args']['urls']),6)
        # Verify desktop_runtime accepts all multi-tab & scroll actions (never rejects open_tabs/read_tabs/tabs/scroll)
        src=(Path(__file__).resolve().parents[1]/'agent'/'desktop_runtime.py').read_text(encoding='utf-8')
        for act in ("'open_tabs'","'read_tabs'","'tabs'","'scroll'"):
            self.assertIn(act,src)

    def test_preview_endpoint_serves_inline_html_with_nonceless_csp(self):
        import http.client
        from http.server import ThreadingHTTPServer
        import threading
        import agent
        srv=ThreadingHTTPServer(('127.0.0.1',0),agent.Handler)
        port=srv.server_address[1]
        t=threading.Thread(target=srv.serve_forever,daemon=True);t.start()
        try:
            with patch.object(agent,'PORT',port):
                conn=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
                html='<!doctype html><html><head><style>body{background:#0b0e14}</style></head><body><h1>Hola</h1></body></html>'
                conn.request('POST','/api/preview',json.dumps({'html':html}),{'Content-Type':'application/json','Origin':'http://tauri.localhost'})
                res=conn.getresponse();data=json.loads(res.read().decode('utf-8'))
                self.assertEqual(res.status,200)
                self.assertTrue(data['url'].startswith('/api/preview/'))
                self.assertEqual(res.getheader('Access-Control-Allow-Origin'),'http://tauri.localhost')
                conn.request('GET',data['url'])
                res2=conn.getresponse();body=res2.read().decode('utf-8')
                self.assertEqual(res2.status,200)
                self.assertIn('background:#0b0e14',body)
                csp=res2.getheader('Content-Security-Policy') or ''
                self.assertIn("style-src 'unsafe-inline'",csp)
                self.assertIn("script-src 'unsafe-inline'",csp)
                self.assertNotIn('nonce-',csp)
                self.assertIn('frame-ancestors',csp)
                # Unknown preview token returns 404
                conn.request('GET','/api/preview/does-not-exist')
                res3=conn.getresponse();res3.read()
                self.assertEqual(res3.status,404)
                # Foreign origin blocked with 403
                conn.request('POST','/api/preview',json.dumps({'html':'<p>x</p>'}),{'Content-Type':'application/json','Origin':'https://evil.example'})
                res4=conn.getresponse();res4.read()
                self.assertEqual(res4.status,403)
                conn.close()
        finally:
            srv.shutdown();srv.server_close()

    def test_all_search_engines_strip_serp_noise_and_tracking(self):
        # Google SERP
        google_snap = {
            'ok': True,
            'title': 'test query - Buscar con Google',
            'url': 'https://www.google.com/search?q=test+query&sxsrf=ABCDEF123&fbs=LONGTOKEN&uact=5&iflsig=XYZ&dpr=1.5',
            'text': 'Resultados Web\nTraducido por Google\nVer original (English)\nFalta(n): foo\n·\nReal Google result snippet here.\nMás resultados de example.com',
            'items': [
                {'selector': '[data-val-ref="g1"]', 'tag': 'a', 'text': 'Traducir esta página', 'href': 'https://translate.google.com/translate?u=https://example.com'},
                {'selector': '[data-val-ref="g2"]', 'tag': 'button', 'text': 'Acerca de este resultado'},
                {'selector': '[data-val-ref="g3"]', 'tag': 'button', 'text': 'Ver original (English)'},
                {'selector': '[data-val-ref="g4"]', 'tag': 'a', 'text': 'Noticias', 'href': 'https://www.google.com/search?q=test&tbm=nws&sxsrf=ZZ'},
                {'selector': '[data-val-ref="g5"]', 'tag': 'a', 'text': 'Real Article Title', 'href': 'https://www.google.com/goto?token=opaque'},
            ],
        }
        g_out = _format_browser_snapshot(google_snap)
        self.assertIn('url: https://www.google.com/search?q=test+query', g_out)
        self.assertNotIn('sxsrf=', g_out)
        self.assertNotIn('fbs=', g_out)
        self.assertNotIn('Traducir esta página', g_out)
        self.assertNotIn('Acerca de este resultado', g_out)
        self.assertNotIn('Ver original (English)', g_out)
        self.assertNotIn('Traducido por Google', g_out)
        self.assertNotIn('Falta(n):', g_out)
        self.assertNotIn('https://www.google.com/goto', g_out)
        self.assertIn('Real Google result snippet here.', g_out)
        self.assertIn('Real Article Title', g_out)
        self.assertIn('Noticias', g_out)

        # Bing SERP
        bing_snap = {
            'ok': True,
            'title': 'test query - Search',
            'url': 'https://www.bing.com/search?q=test+query&cvid=123&redig=456&towww=1&adlt=moderate',
            'text': 'Preguntas relacionadas\nRecompensas\nReal Bing result snippet here.\nBúsquedas relacionadas',
            'items': [
                {'selector': '[data-val-ref="b1"]', 'tag': 'a', 'text': 'Copilot', 'href': 'https://www.bing.com/chat'},
                {'selector': '[data-val-ref="b2"]', 'tag': 'button', 'text': 'Recompensas'},
                {'selector': '[data-val-ref="b3"]', 'tag': 'a', 'text': 'Bing Real Result', 'href': 'https://www.bing.com/ck/a?u=opaque'},
            ],
        }
        b_out = _format_browser_snapshot(bing_snap)
        self.assertIn('url: https://www.bing.com/search?q=test+query', b_out)
        self.assertNotIn('redig=', b_out)
        self.assertNotIn('towww=', b_out)
        self.assertNotIn('Copilot', b_out)
        self.assertNotIn('Recompensas', b_out)
        self.assertNotIn('https://www.bing.com/ck/a', b_out)
        self.assertIn('Real Bing result snippet here.', b_out)
        self.assertIn('Bing Real Result', b_out)

        # DuckDuckGo SERP
        ddg_snap = {
            'ok': True,
            'title': 'test query at DuckDuckGo',
            'url': 'https://duckduckgo.com/?q=test+query&atb=v123&va=b&hps=1',
            'text': 'Todas las regiones\nBúsqueda segura: moderada\nCualquier momento\nAsistente de búsqueda\nReal DuckDuckGo result snippet here.',
            'items': [
                {'selector': '[data-val-ref="d1"]', 'tag': 'button', 'text': 'Duck.ai'},
                {'selector': '[data-val-ref="d2"]', 'tag': 'button', 'text': 'Asistente de búsqueda'},
                {'selector': '[data-val-ref="d3"]', 'tag': 'button', 'text': 'Cualquier momento'},
                {'selector': '[data-val-ref="d4"]', 'tag': 'a', 'text': 'DDG Real Result', 'href': 'https://example.org/ddg-article?utm_source=ddg'},
            ],
        }
        d_out = _format_browser_snapshot(ddg_snap)
        self.assertIn('url: https://duckduckgo.com/?q=test+query', d_out)
        self.assertNotIn('atb=', d_out)
        self.assertNotIn('Duck.ai', d_out)
        self.assertNotIn('Asistente de búsqueda', d_out)
        self.assertNotIn('Cualquier momento', d_out)
        self.assertNotIn('utm_source=', d_out)
        self.assertIn('Real DuckDuckGo result snippet here.', d_out)
        self.assertIn('DDG Real Result · https://example.org/ddg-article', d_out)

    def test_page_cleaning_drops_ad_and_navigation_items_and_can_be_disabled(self):
        html = '''<html><body>
          <nav><a data-val-ref="n1" href="https://site.test/home">Inicio</a></nav>
          <main><h1>Titulo real</h1><p>Contenido importante de la noticia con suficiente texto para que el extractor lo reconozca como el cuerpo principal.</p>
          <a data-val-ref="m1" href="https://site.test/real">Leer documento real</a>
          <div class="ad-slot"><a data-val-ref="a1" href="https://ads.test/click">Compra ahora increible</a><p>Publicidad basura</p></div></main>
          <aside class="ad-banner"><a data-val-ref="s1" href="https://ads.test/other">Oferta anuncio</a><p>Espacio publicitario</p></aside>
          <div class="cookie-banner"><button data-val-ref="c1">Aceptar todas las cookies</button></div>
        </body></html>'''
        text = ('Inicio\nTitulo real\nContenido importante de la noticia con suficiente texto para que el extractor '
                'lo reconozca como el cuerpo principal.\nLeer documento real\nCompra ahora increible\nPublicidad basura\n'
                'Oferta anuncio\nEspacio publicitario\nAceptar todas las cookies')
        items = [
            {'selector': '[data-val-ref="n1"]', 'tag': 'a', 'text': 'Inicio', 'href': 'https://site.test/home'},
            {'selector': '[data-val-ref="m1"]', 'tag': 'a', 'text': 'Leer documento real', 'href': 'https://site.test/real'},
            {'selector': '[data-val-ref="a1"]', 'tag': 'a', 'text': 'Compra ahora increible', 'href': 'https://ads.test/click'},
            {'selector': '[data-val-ref="s1"]', 'tag': 'a', 'text': 'Oferta anuncio', 'href': 'https://ads.test/other'},
            {'selector': '[data-val-ref="c1"]', 'tag': 'button', 'text': 'Aceptar todas las cookies'},
        ]
        result = {'ok': True, 'title': 'Noticia', 'url': 'https://site.test/nota',
                  'text': text, 'html': html, 'items': items}
        cleaned = _format_browser_snapshot(result, 12000, clean=True)
        self.assertIn('Contenido importante', cleaned)
        self.assertIn('Leer documento real', cleaned)
        self.assertIn('[data-val-ref="m1"]', cleaned)
        for noise in ('Inicio', 'Compra ahora increible', 'Oferta anuncio', 'Aceptar todas las cookies',
                      'Publicidad basura', '[data-val-ref="n1"]', '[data-val-ref="a1"]',
                      '[data-val-ref="s1"]', '[data-val-ref="c1"]'):
            self.assertNotIn(noise, cleaned)
        raw = _format_browser_snapshot(result, 12000, clean=False)
        self.assertIn('Publicidad basura', raw)
        self.assertIn('[data-val-ref="n1"]', raw)
        self.assertIn('[data-val-ref="a1"]', raw)
        self.assertIn('[data-val-ref="c1"]', raw)
        self.assertIn('Leer documento real', raw)
        with patch.object(pc_mcp, 'options', return_value={'browser_clean': False}):
            off = _format_browser_snapshot(result, 12000)
        self.assertIn('Publicidad basura', off)
        self.assertIn('[data-val-ref="n1"]', off)
        with patch.object(pc_mcp, 'options', return_value={'browser_clean': True}):
            on = _format_browser_snapshot(result, 12000)
        self.assertNotIn('Publicidad basura', on)
        self.assertIn('[data-val-ref="m1"]', on)

    def test_search_results_cleaning_drops_ad_items_and_hrefs(self):
        result = {
            'ok': True, 'title': 'python - Google', 'url': 'https://www.google.com/search?q=python',
            'text': 'Publicidad\nResultado real de Python\nhttps://docs.python.org',
            'items': [
                {'selector': '[data-val-ref="a1"]', 'tag': 'a', 'text': 'Compra ahora increible',
                 'href': 'https://www.google.com/aclk?sa=l&adurl=https://ads.test'},
                {'selector': '[data-val-ref="a2"]', 'tag': 'a', 'text': 'Anuncio',
                 'href': 'https://www.google.com/aclk?sa=l&adurl=https://ads.test/2'},
                {'selector': '[data-val-ref="r1"]', 'tag': 'a', 'text': 'Resultado real de Python',
                 'href': 'https://docs.python.org/3/'},
                {'selector': '[data-val-ref="t1"]', 'tag': 'button', 'text': 'Publicidad'},
            ],
        }
        cleaned = _format_browser_snapshot(result, 12000, clean=True)
        self.assertNotIn('Publicidad', cleaned)
        self.assertNotIn('Compra ahora increible', cleaned)
        self.assertNotIn('Anuncio', cleaned)
        self.assertNotIn('aclk', cleaned)
        self.assertIn('Resultado real de Python', cleaned)
        self.assertIn('[data-val-ref="r1"]', cleaned)
        raw = _format_browser_snapshot(result, 12000, clean=False)
        self.assertIn('Publicidad', raw)
        self.assertIn('[data-val-ref="a1"]', raw)
        self.assertIn('[data-val-ref="t1"]', raw)

if __name__=='__main__':unittest.main()
