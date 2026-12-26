"""Execution budgets and permission presets, not personas or extra system messages."""
PROFILES={
 'text':{'label':'Chat','result_chars':4000,'history':'unchanged','rounds':50},
 'light':{'label':'Ligero','result_chars':4000,'history':'unchanged','rounds':50},
 'balanced':{'label':'Equilibrado','result_chars':8000,'history':'unchanged','rounds':50},
 'advanced':{'label':'Completo','result_chars':12000,'history':'unchanged','rounds':50},
}
LIGHT_TOOLS={
 'web_search','web_visit','fs_list','fs_read','doc_read','fs_write','fs_edit','fs_copy','fs_search','fs_manage',
 'web_render','draft_resume','file_history','code_check','project_map','console','terminal',
 'save','skill','list','view','plan','ask_user',
}
# Text only: a conversation that may look things up on the web and read attached text (no folder, tools or extras).
TEXT_TOOLS={'web_search','web_visit'}
ALL_TOOLS={
 'web_search','web_visit','fs_list','fs_read','doc_read','fs_write','fs_edit','fs_copy','fs_search','fs_manage',
 'web_render','draft_resume','file_history','code_check','project_map','browser','console','terminal',
 'http_request','download','job','job_wait','job_status','job_list','job_stop','admin','start','status','run','stop','screen_capture','ocr_image','window','window_list','window_focus','mouse','mouse_move','mouse_click','mouse_scroll','keyboard','keyboard_type','keyboard_key',
 'save','sessions','search_sessions','read_session','skill','list','view',
 'plan','goal','subagent','schedule','ask_user',
}
ADMIN_TOOLS={'admin','start','status','run','stop'}
COMPUTER_TOOLS={'screen_capture','ocr_image','window','window_list','window_focus','mouse','mouse_move','mouse_click',
                'mouse_scroll','keyboard','keyboard_type','keyboard_key'}
# Standard is the middle tier: everything Light has plus the visible browser, HTTP/downloads, Hugging Face and jobs,
# but not desktop control or the elevated administrator helper (Complete only).
BALANCED_TOOLS=ALL_TOOLS-ADMIN_TOOLS-COMPUTER_TOOLS
def normalize(value):
    value=str(value or '').strip().lower()
    if value=='complete':value='advanced'
    return value if value in PROFILES else 'balanced'
def feature_flags(functions,profile):
    """Effective switch state for the model prompt: a mode only carries the extras it offers."""
    functions=functions or {}
    mode=normalize(profile)
    skills=functions.get('skills') is True
    memory=functions.get('memory') is True
    history=functions.get('history') is True
    if mode=='text':
        skills=memory=history=False
    elif mode=='light':
        history=False
    return {'skills':skills,'memory':memory,'history':history}
def filter_enabled(enabled,profile,full_access):
    mode=normalize(profile)
    if mode=='text':return {name for name in enabled if name in TEXT_TOOLS}
    if mode=='light':return {name for name in enabled if name in LIGHT_TOOLS and (name!='console' or full_access)}
    if mode=='balanced':
        result={name for name in enabled if name in BALANCED_TOOLS}
        if not full_access:result.difference_update({'console','job','job_wait','job_status','job_list','job_stop'})
        return result
    result=set(enabled)
    # A profile permits capabilities, but never enables an MCP by itself.
    if full_access and ('terminal' in enabled or 'shell_run' in enabled):result.update({'job','job_wait','job_status','job_list','job_stop'})
    if not full_access:result.difference_update({'console','job','job_wait','job_status','job_list','job_stop'}|ADMIN_TOOLS|COMPUTER_TOOLS)
    return result
def external_allowed(profile,full_access):
    return bool(full_access) and normalize(profile) not in ('light','text')
def tools_for_profile(tools,profile):
    # Profiles never override user-selected MCPs, remove callable parameters, or truncate instructions.
    return tools

def distinct_tools(tools):
    """Hide redundant split/alias tools when a unified tool or primary tool is present; backend routes stay intact."""
    names={item['function']['name'] for item in tools}
    redundant=set()
    if 'pc__job' in names:redundant.update({'pc__job_wait','pc__job_status','pc__job_list','pc__job_stop'})
    if 'pc__terminal' in names or 'pc__shell_run' in names:redundant.add('pc__console')
    if 'pc__terminal' in names:redundant.add('pc__shell_run')
    if 'admin__admin' in names:redundant.update({'admin__start','admin__status','admin__run','admin__stop'})
    if 'skills__skill' in names:redundant.update({'skills__list','skills__view','skills__save'})
    if 'computer__window' in names:redundant.update({'computer__window_list','computer__window_focus'})
    if 'computer__mouse' in names:redundant.update({'computer__mouse_click','computer__mouse_move','computer__mouse_scroll'})
    if 'computer__keyboard' in names:redundant.update({'computer__keyboard_type','computer__keyboard_key'})
    if 'memory__sessions' in names:redundant.update({'memory__search_sessions','memory__read_session'})
    return [item for item in tools if item['function']['name'] not in redundant]
