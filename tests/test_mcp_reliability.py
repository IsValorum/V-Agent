import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0]=['agent','web_mcp','.']
from access_policy import AccessPolicy
import busqueda_local
import pc_mcp
import verify
from draft_recovery import extract_file, resume_draft
from draft_store import DraftStore
from tool_contract import check_template


class SearchTests(unittest.TestCase):
    def test_computer_and_admin_need_explicit_selection(self):
        import agent
        from unittest.mock import MagicMock
        hub=MagicMock()
        hub.openai_tools.return_value=[{'type':'function','function':{'name':name,'description':'','parameters':{'type':'object','properties':{}}}} for name in ('computer__screen_capture','admin__start','pc__fs_read')]
        with patch.object(agent,'HUB',hub),patch.object(agent.ACCESS,'snapshot',return_value={'mode':'full_pc'}),patch('extensions.enabled_configs',return_value={}):
            for selections,expected in [({'files':True},{'pc__fs_read'}),({'computer':True},{'computer__screen_capture','computer__release'}),({'admin':True},{'admin__start'})]:
                actual={item['function']['name'] for item in agent.tools_for(selections,agent_profile='advanced')}
                self.assertEqual(actual,expected)

    def test_fast_fallback_and_filtering(self):
        calls=[]
        class Client:
            def __init__(self,**kw):pass
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def text(self,query,**kwargs):
                calls.append(kwargs)
                if kwargs['backend']=='yahoo':return [{'title':'Ad','href':'https://googleadservices.com/x','is_ad':True}]
                if kwargs['backend']=='auto':return [{'title':'Python','href':'https://python.org/','body':'Official docs'}]
                raise AssertionError('Unnecessary fallback')
        with patch('ddgs.DDGS',Client):
            results=busqueda_local.search('Python',count=5,region='us-en',strict_errors=True)
        self.assertEqual([c['backend'] for c in calls],['yahoo','auto'])
        self.assertEqual(calls[0]['max_results'],8);self.assertEqual(results[0]['link'],'https://python.org/')

    def test_no_results_and_quoted_fallback(self):
        class DDGSException(Exception):
            pass
        calls=[]
        class Client:
            def __init__(self,**kw):pass
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def text(self,query,**kwargs):
                calls.append((query,kwargs['backend'],kwargs['region']))
                if '"' in query:
                    raise DDGSException('No results found.')
                if 'none-everywhere' in query:
                    raise DDGSException('No results found.')
                if kwargs['backend']=='duckduckgo':
                    raise DDGSException('No results found.')
                return [{'title':'Hit','href':'https://example.org/news','body':'Matched without quotes'}]
        with patch('ddgs.DDGS',Client):
            empty=busqueda_local.search('none-everywhere',count=5,region='es-es',strict_errors=True)
            relaxed=busqueda_local.search('"operacion conjunta"',count=5,region='es-es',strict_errors=True)
        self.assertEqual(empty,[])
        self.assertEqual(len(relaxed),1)
        self.assertEqual(relaxed[0]['link'],'https://example.org/news')
        self.assertIn(('operacion conjunta','yahoo','es-es'),calls)

    def test_real_backend_errors_report_all_failed_providers(self):
        class TimeoutException(Exception):
            pass
        class Client:
            def __init__(self,**kw):pass
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def text(self,query,**kwargs):
                raise TimeoutException('timed out')
        with patch('ddgs.DDGS',Client):
            with self.assertRaises(RuntimeError) as ctx:
                busqueda_local.search('Python',count=5,region='us-en',strict_errors=True)
        msg=str(ctx.exception)
        self.assertIn('yahoo:',msg)
        self.assertIn('auto:',msg)

    def test_glm_template_uses_its_own_tool_parser(self):
        template='''{% for m in messages %}{{ m.content }}{% if m.tool_calls %}{% for c in m.tool_calls %}<tool_call>{{ c.function.name }}{% for k,v in c.function.arguments.items() %}<arg_key>{{ k }}</arg_key><arg_value>{{ v if v is string else (v|tojson) }}</arg_value>{% endfor %}</tool_call>{% endfor %}{% endif %}{% endfor %}'''
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'chat_template.jinja';path.write_text(template,encoding='utf8')
            result=check_template(path)
        self.assertTrue(result['ok'],result)

    def test_dsml_and_lfm_templates_use_their_own_parsers(self):
        cases=[
          '''{% for m in messages %}{{ m.content }}{% if m.tool_calls %}<｜DSML｜tool_calls>{% for c in m.tool_calls %}<｜DSML｜invoke name="{{ c.function.name }}">{% for k,v in c.function.arguments.items() %}<｜DSML｜parameter name="{{ k }}" string="{{ 'true' if v is string else 'false' }}">{{ v if v is string else (v|tojson) }}</｜DSML｜parameter>{% endfor %}</｜DSML｜invoke>{% endfor %}</｜DSML｜tool_calls>{% endif %}{% endfor %}''',
          '''{% for m in messages %}{{ m.content }}{% if m.tool_calls %}<|tool_call_start|>[{% for c in m.tool_calls %}{{ c.function.name }}({% for k,v in c.function.arguments.items() %}{{ k }}={{ v|tojson }}{{ ',' if not loop.last }}{% endfor %}){{ ',' if not loop.last }}{% endfor %}]<|tool_call_end|>{% endif %}{% endfor %}''']
        for template in cases:
            with self.subTest(template=template[:50]), tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'chat_template.jinja';path.write_text(template,encoding='utf8')
                result=check_template(path)
                self.assertTrue(result['ok'],result)


class EditingTests(unittest.TestCase):
    def test_syntax_checks_report_real_scope(self):
        for name,content in [('test.py','def broken(:\n pass'),('test.json','{"x":}')]:
            report=verify.verificar_contenido(content,name)
            self.assertTrue(report['checked']);self.assertFalse(report['ok']);self.assertFalse(report['info']['runtime_checked'])
        unknown=verify.verificar_contenido('const x: number = 1','test.ts')
        self.assertFalse(unknown['checked']);self.assertIsNone(unknown['ok'])

    def test_edit_retains_crlf_and_utf8_bom(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); path=root/'test.txt'; path.write_bytes(b'\xef\xbb\xbfalpha\r\nbeta\r\n')
            pc_mcp.call('fs_edit',{'path':'test.txt','old_text':'beta','new_text':'changed\nmore'},policy=AccessPolicy(root))
            self.assertEqual(path.read_bytes(),b'\xef\xbb\xbfalpha\r\nchanged\r\nmore\r\n')

    def test_failed_batch_leaves_file_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'test.txt';path.write_text('alpha beta',encoding='utf8')
            with self.assertRaises(ValueError):
                pc_mcp.call('fs_edit',{'path':'test.txt','edits':[{'old_text':'alpha','new_text':'new'}, {'old_text':'missing','new_text':'x'}]},policy=AccessPolicy(root))
            self.assertEqual(path.read_text(encoding='utf8'),'alpha beta')

    def test_fs_read_returns_whole_file_or_exact_line_range_without_truncation(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'long.txt';path.write_text('a'*5000+'\n'+'b'*5000+'\nlast\n',encoding='utf8')
            policy=AccessPolicy(root)
            whole=pc_mcp.call('fs_read',{'path':'long.txt'},policy=policy)
            self.assertIn('a'*5000,whole)
            self.assertIn('b'*5000,whole)
            self.assertIn('last',whole)
            self.assertIn('whole file: 3 lines',whole)
            line_two=pc_mcp.call('fs_read',{'path':'long.txt','line':2,'end_line':2},policy=policy)
            self.assertIn('b'*5000,line_two)
            self.assertIn('lines 2-2 of 3',line_two)
            self.assertNotIn('a'*100,line_two)

    def test_fs_read_line_bounds_and_legacy_argument_conversion(self):
        import mcp_prompt
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'short.txt';path.write_text('one\ntwo\nthree\n',encoding='utf8')
            empty=root/'empty.txt';empty.write_text('',encoding='utf8')
            policy=AccessPolicy(root)
            with self.assertRaisesRegex(ValueError,'1-based'):
                pc_mcp.call('fs_read',{'path':'short.txt','line':0},policy=policy)
            with self.assertRaisesRegex(ValueError,'is before line'):
                pc_mcp.call('fs_read',{'path':'short.txt','line':3,'end_line':1},policy=policy)
            past=pc_mcp.call('fs_read',{'path':'short.txt','line':99},policy=policy)
            self.assertIn('past the end of the file',past)
            empty_past=pc_mcp.call('fs_read',{'path':'empty.txt','line':1},policy=policy)
            self.assertIn('past the end of the file',empty_past)
            self.assertEqual(
                mcp_prompt.modern_tool_arguments('pc__fs_read',{'path':'short.txt','linea':2,'lines':2,'offset':10,'max_chars':50,'all':True}),
                {'path':'short.txt','line':2,'end_line':3},
            )
            self.assertEqual(
                mcp_prompt.modern_tool_arguments('pc__fs_read',{'path':'short.txt','ventana':5,'offset':0}),
                {'path':'short.txt','end_line':5},
            )

    def test_fs_edit_accepts_original_text_and_old_string_aliases(self):
        import mcp_prompt
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); path=root/'note.txt'; path.write_text('alpha beta\n',encoding='utf8')
            policy=AccessPolicy(root)
            nested=mcp_prompt.modern_tool_arguments('pc__fs_edit',{
                'path':'note.txt','edits':[{'original_text':'alpha','new_string':'ALPHA'}]})
            self.assertEqual(nested['edits'], [{'old_text':'alpha','new_text':'ALPHA'}])
            pc_mcp.call('fs_edit',nested,policy=policy)
            top=mcp_prompt.modern_tool_arguments('pc__fs_edit',{
                'path':'note.txt','original_text':'beta','new_text':'BETA'})
            self.assertIn('old_text',top)
            self.assertNotIn('original_text',top)
            pc_mcp.call('fs_edit',top,policy=policy)
            old_string=mcp_prompt.modern_tool_arguments('pc__fs_edit',{
                'path':'note.txt','old_string':'ALPHA','new_text':'alpha'})
            pc_mcp.call('fs_edit',old_string,policy=policy)
            self.assertEqual(path.read_text(encoding='utf8'),'alpha BETA\n')
        self.assertIn('12',mcp_prompt.DESCRIPTIONS['pc__fs_edit'])

    def test_stopped_draft_preserves_received_content(self):
        with tempfile.TemporaryDirectory() as directory:
            policy=AccessPolicy(Path(directory));write=lambda path,text:(path.parent.mkdir(parents=True,exist_ok=True),path.write_text(text,encoding='utf8'))
            store=DraftStore(policy,write)
            raw='{"name":"pc__fs_write","arguments":{"path":"example.py","content":"print(\\"hola\\")\\nvalue = '
            event={'id':'call-1','name':'pc__fs_write','type':'tool_draft','delta':raw}
            store.observe(event);store.flush()
            recovered=resume_draft(policy,event['draft_id'])
            self.assertFalse(recovered['complete'])
            self.assertEqual(policy.path(recovered['path']).read_text(encoding='utf8'),'print("hola")\nvalue = ')
            self.assertEqual(extract_file({'raw':raw})[1],'print("hola")\nvalue = ')

    def test_finished_calls_leave_no_files_in_the_chat_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            policy=AccessPolicy(Path(directory));write=lambda path,text:(path.parent.mkdir(parents=True,exist_ok=True),path.write_text(text,encoding='utf8'))
            store=DraftStore(policy,write)
            # Reads and listings: nothing to recover, nothing on disk (they used to leave one JSON each).
            for n,name in enumerate(('pc__fs_list','pc__fs_read','pc__code_check','pc__shell_run')):
                store.observe({'id':f'r{n}','name':name,'type':'tool','args':{'path':'.'},'status':'running'})
                store.observe({'id':f'r{n}','name':name,'type':'tool_result','status':'completed','ok':True,'executed':True,'result':'x'})
            # A failed write, then the same file written correctly: both drafts are spent.
            args={'path':'page.html','content':'<p>hola</p>'}
            store.observe({'id':'w1','name':'pc__fs_write','type':'tool','args':args,'status':'running'})
            store.observe({'id':'w1','name':'pc__fs_write','type':'tool_result','status':'error','ok':False,'executed':True})
            self.assertTrue(list(Path(directory).rglob('drafts/*.json')))
            store.observe({'id':'w2','name':'pc__fs_write','type':'tool','args':args,'status':'running'})
            event={'id':'w2','name':'pc__fs_write','type':'tool_result','status':'completed','ok':True,'executed':True}
            store.observe(event);store.flush()
            self.assertNotIn('draft_id',event)
            self.assertEqual([p.name for p in Path(directory).rglob('*') if p.is_file()],[])

    def test_old_finished_snapshots_are_pruned_when_the_chat_opens(self):
        with tempfile.TemporaryDirectory() as directory:
            policy=AccessPolicy(Path(directory));drafts=Path(directory)/'drafts';drafts.mkdir()
            write=lambda path,text:(path.parent.mkdir(parents=True,exist_ok=True),path.write_text(text,encoding='utf8'))
            done,kept='a'*32,'b'*32
            (drafts/(done+'.json')).write_text(json.dumps({'id':done,'name':'pc__fs_list','status':'completed','ok':True}),encoding='utf8')
            (drafts/(done+'-copy.txt')).write_text('x',encoding='utf8')
            (drafts/(kept+'.json')).write_text(json.dumps({'id':kept,'name':'pc__fs_write','status':'interrupted','raw':'{"path":"a.txt","content":"hi'}),encoding='utf8')
            DraftStore(policy,write)
            self.assertEqual(sorted(p.name for p in drafts.iterdir()),[kept+'.json'])

    def test_denied_write_leaves_no_draft_on_disk(self):
        with tempfile.TemporaryDirectory() as directory:
            policy=AccessPolicy(Path(directory));write=lambda path,text:(path.parent.mkdir(parents=True,exist_ok=True),path.write_text(text,encoding='utf8'))
            store=DraftStore(policy,write);args={'path':'secret.txt','content':'private'}
            # A blocked first attempt, then the same file denied by the user.
            store.observe({'id':'a','name':'pc__fs_write','type':'tool','args':{**args,'path':'/abs/secret.txt'},'status':'validating'})
            store.observe({'id':'a','name':'pc__fs_write','type':'tool_result','status':'blocked','ok':False,'executed':False})
            store.observe({'id':'b','name':'pc__fs_write','type':'tool','args':args,'status':'validating'})
            store.observe({'id':'b','name':'pc__fs_write','type':'tool_result','status':'blocked','ok':False,'executed':False,'denied':True})
            store.flush()
            leftovers=[p.name for p in Path(directory).rglob('*') if p.is_file()]
            self.assertEqual(leftovers,[])

    def test_write_reports_syntax_errors_for_config_formats(self):
        with tempfile.TemporaryDirectory() as directory:
            policy=AccessPolicy(Path(directory))
            for name,text in (('a.yaml','k: [1, 2\nx: 3\n'),('a.toml','[t\nk = 1\n'),('a.xml','<r><a></r>')):
                result=pc_mcp.call('fs_write',{'path':name,'content':text},policy=policy)
                self.assertIn('Syntax or static check failed',result,name)
    def test_java_is_compiled_not_run(self):
        import shutil as sh
        if not sh.which('javac'):self.skipTest('javac not installed')
        bad=verify.verificar_contenido('public class A { void f(){ int x = 1 } }','A.java')
        good=verify.verificar_contenido('public class A { void f(){ int x = 1; } }','A.java')
        self.assertFalse(bad['ok']);self.assertTrue(good['ok'])
    def test_listing_hides_internal_drafts_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'drafts').mkdir();(root/'notes.txt').write_text('x',encoding='utf8')
            listing=pc_mcp.call('fs_list',{'path':'.'},policy=AccessPolicy(root))
            self.assertIn('notes.txt',listing);self.assertNotIn('drafts',listing)

if __name__=='__main__':unittest.main()
