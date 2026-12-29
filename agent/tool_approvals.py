"""Host-side approvals. No added model instructions and no scope escalation."""
import threading
import time
import uuid
import re

SAFE={'pc__fs_list','pc__fs_read','pc__doc_read','pc__project_map','search__web_search','search__web_visit','duckduckgo__web_search','duckduckgo__web_visit'}
# Read-only and confined to the isolated conversation folder: asking for each one only trains
# users to click "allow" without reading. Network reads are excluded: they send data out.
LOCAL_READS={'pc__fs_list','pc__fs_read','pc__doc_read','pc__fs_search','pc__project_map','pc__file_history'}
# Also read-only in "Confirm changes": the status of jobs already approved, and what the agent's own
# browser shows (not its cookies or network log). Opening pages, clicking and typing still ask.
AUTO_READS=LOCAL_READS|{'pc__job_list','pc__job_status','pc__job_wait','autobrowser__text','autobrowser__snapshot',
                        'autobrowser__tabs','autobrowser__screenshot','autobrowser__wait'}
SENSITIVE=re.compile(r'(?i)(?:\.env|credential|secret|token|id_rsa|id_ed25519|password|\.pem|\.pfx|\.p12|\.dpapi|\.key\b)')
# The assistant's own reads over app-owned data (its own notes, skills and saved chats) ask like any
# private read when the chat-history tool is enabled: past conversations can contain other people's data.
# Saving a note (memory__save) or a skill (skills__save) is a change and follows the normal approval rules.
SELF_TOOLS={'skills__list','skills__view'}
def needs_approval(mode,name,args,agent_profile=None,full_access=False):
    # "Automatic" (run) is the user's explicit choice: no profile adds prompts behind it.
    if mode=='run':return False
    args=args if isinstance(args,dict) else {}
    # Internal planning and delegation are safe wrappers: a subagent's real tool calls
    # still follow this same approval policy. Scheduling does change future actions.
    if name in ('agent__plan','agent__goal','agent__subagent'):return False
    if name=='agent__schedule':return str(args.get('action') or 'list')!='list'
    # Chat mode offers only web search and page reading, switched on with the globe button: that switch is the
    # permission (the access and approval menu is locked in this mode).
    if agent_profile=='text' and name.split('__')[-1] in ('web_search','web_visit'):return False
    if name in SELF_TOOLS:return False
    if name=='skills__skill' and args.get('action','list') in ('list','view'):return False
    if agent_profile=="light" and name=="pc__console" and args.get("action","run")=="run":return True
    _term_act = str(args.get("action") or "run").strip().lower()
    _term_read_only = (
        (_term_act in ("status", "wait") or (_term_act == "tabs" and str(args.get("tab_action") or "list").strip().lower() == "list"))
        and not args.get("command") and not args.get("background") and not args.get("input")
    )
    if agent_profile=="light" and name in ("pc__terminal","pc__shell_run") and not _term_read_only:return True
    if agent_profile=="light" and name=="pc__code_check" and args.get("run") and args.get("check")!="syntax":return True
    # Every argument that names a file: copy/move use desde/destino/source/destination/src/from/dest/to, not only path.
    sensitive=any(SENSITIVE.search(str(args.get(key) or '')) for key in ('path','desde','destino','source','destination','src','from','dest','to'))
    # file_history restores with `revision` and then overwrites the file: a write, never a read.
    restore=name=='pc__file_history' and bool(args.get('revision'))
    fs_stat=name=='pc__fs_manage' and str(args.get('action') or '').strip().lower()=='stat'
    if mode=='ask':
        if restore:return True
        if not full_access and not sensitive and (name in LOCAL_READS or fs_stat):return False
        if not full_access and not sensitive and name=='pc__code_check' and (not args.get('run') or args.get('check')=='syntax'):return False
        return True
    if mode!='auto':return False
    # "Confirm changes": reads run, changes ask. It used to ask for searching files and listing
    # versions, which "Ask every time" allows: the looser mode was stricter for those reads.
    if restore:return True
    if sensitive and (name in LOCAL_READS or fs_stat):return True
    if name in SAFE or name in AUTO_READS or fs_stat:return False
    if name=='pc__code_check' and not sensitive and (not args.get('run') or args.get('check')=='syntax'):return False
    if name=='pc__job' and args.get('action','wait') in ('list','status','wait'):return False
    if name=='computer__window' and args.get('action','list')=='list':return False
    if name=='pc__console' and _term_read_only:return False
    if name in ('pc__terminal','pc__shell_run') and _term_read_only:return False
    if name=='admin__admin' and args.get('action')=='status':return False
    return True

class Approvals:
    """Pending prompts plus "always in this chat" grants, kept in memory only (gone on restart)."""
    def __init__(self):self.lock=threading.RLock();self.pending={};self.grants=set()
    def create(self,name,args,conversation=None):
        ident=uuid.uuid4().hex
        with self.lock:self.pending[ident]={'event':threading.Event(),'allowed':False,'name':name,'conversation':conversation}
        return {'type':'approval','id':ident,'name':name,'args':args,'rememberable':conversation is not None}
    def granted(self,conversation,name):
        with self.lock:return conversation is not None and (conversation,name) in self.grants
    def resolve(self,ident,allowed,remember=False):
        if not isinstance(ident,str) or not re.fullmatch('[a-f0-9]{32}',ident):raise ValueError('Invalid approval id.')
        if type(allowed) is not bool or type(remember) is not bool:raise ValueError('Invalid approval.')
        with self.lock:
            item=self.pending.get(ident)
            if item is None:raise ValueError('Approval expired.')
            if allowed and remember and item['conversation'] is not None:self.grants.add((item['conversation'],item['name']))
            item['allowed']=allowed;item['event'].set()
    def wait(self,ident,cancel):
        with self.lock:item=self.pending[ident]
        try:
            deadline=time.monotonic()+600
            while not item['event'].wait(.1):
                if cancel.is_set() or time.monotonic()>deadline:return False
            return item['allowed'] and not cancel.is_set()
        finally:
            with self.lock:self.pending.pop(ident,None)

APPROVALS=Approvals()
# Approval mode changes made from the interface while a turn is running apply to that turn at once.
_LIVE_MODES={}
_LIVE_LOCK=threading.RLock()
_VALID_MODES=('ask','auto','run','full')
def set_live_mode(conversation,mode):
    if mode not in _VALID_MODES:raise ValueError('Invalid approval mode.')
    if not isinstance(conversation,str) or not conversation:raise ValueError('A conversation is required.')
    with _LIVE_LOCK:_LIVE_MODES[conversation]=mode
def live_mode(conversation,fallback='ask'):
    with _LIVE_LOCK:mode=_LIVE_MODES.get(conversation) if isinstance(conversation,str) else None
    if mode in _VALID_MODES:return mode
    return fallback if fallback in _VALID_MODES else 'ask'
def clear_live_mode(conversation):
    with _LIVE_LOCK:_LIVE_MODES.pop(conversation,None)
