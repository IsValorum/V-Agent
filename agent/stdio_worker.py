"""Cancellable stdio MCP transport with optional serial worker reuse."""
from collections import deque
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import queue
import time


# A control line, not a request: stop the call in progress but keep the worker (and what it runs in the
# background, such as a server the model started) alive.
CANCEL_LINE='{"__control":"cancel"}'
# How long a worker has to answer a cancel before it is stopped outright, as before.
CANCEL_GRACE=8


class WorkerTimeout(ValueError):
    """The call ran out of time, was stopped, and the worker answered: it stays usable."""


def serve_worker(execute, cancel=None, on_exit=None):
    """One JSON request/result per line. Access scope is supplied afresh per call.

    Requests run one at a time; a cancel line can arrive while one runs, so stdin is read on its own thread and
    `cancel` (when the tool server has one) is called at once."""
    for stream in (sys.stdin,sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8')
    pending=queue.Queue()
    state_lock=threading.Lock()
    state={'in_flight':0,'running':False,'cancel_pending':False}
    def read():
        raw_in = getattr(sys.stdin, 'buffer', None)
        try:
            source = raw_in if raw_in is not None else sys.stdin
            for raw_line in source:
                if isinstance(raw_line, (bytes, bytearray)):
                    try:
                        line = raw_line.decode('utf-8')
                    except UnicodeDecodeError:
                        continue
                else:
                    line = raw_line
                if not line.strip():
                    continue
                try:message=json.loads(line)
                except ValueError:continue
                if isinstance(message,dict) and message.get('__control')=='cancel':
                    with state_lock:
                        # Only mark early-cancel if a request is queued before execute() starts;
                        # when execute() is already running, cancel() interrupts that call without
                        # poisoning subsequent queued requests.
                        if state['in_flight']>0 and not state['running']:
                            state['cancel_pending']=True
                    if cancel is not None:
                        try:cancel()
                        except Exception:pass
                    continue
                with state_lock:
                    state['in_flight']+=1
                pending.put(message)
        finally:
            pending.put(None)
    threading.Thread(target=read,daemon=True,name='worker-stdin').start()
    try:
        while True:
            message=pending.get()
            if message is None:
                break
            with state_lock:
                early_cancelled=state['cancel_pending']
                state['cancel_pending']=False
                state['running']=not early_cancelled
            if early_cancelled:
                result={'isError':True,'content':[{'type':'text','text':'Stopped by the user before it finished.'}]}
            else:
                try:
                    result=execute(message)
                finally:
                    with state_lock:
                        state['running']=False
            with state_lock:
                state['in_flight']=max(0,state['in_flight']-1)
                if state['in_flight']==0:
                    state['cancel_pending']=False
            wire = json.dumps(result,ensure_ascii=False)
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in wire):
                wire = wire.encode('utf-8', 'replace').decode('utf-8')
            print(wire,flush=True)
    finally:
        if on_exit is not None:
            try:on_exit()
            except Exception:pass


class _Worker:
    def __init__(self,script):
        self.process=subprocess.Popen(__import__('runtime_paths').command(
            {'memory_mcp':'memory','skills_mcp':'skills'}.get(Path(script).stem,'pc'),'--mcp-worker'),
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            text=True,encoding='utf-8',errors='replace',
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0,
            start_new_session=os.name!='nt')
        self.responses=queue.Queue()
        self.errors=deque(maxlen=16)
        def read():
            try:
                for line in self.process.stdout:self.responses.put(line)
            finally:
                self.process.stdout.close()
                self.responses.put(None)
        def errors():
            try:
                for line in self.process.stderr:self.errors.append(line[-1000:])
            finally:self.process.stderr.close()
        threading.Thread(target=read,daemon=True).start()
        threading.Thread(target=errors,daemon=True).start()

    def send_cancel(self):
        try:
            self.process.stdin.write(CANCEL_LINE+'\n')
            self.process.stdin.flush()
            return True
        except (OSError,ValueError):
            return False

    def request(self,params,timeout,soft_cancel=False):
        self.process.stdin.write(json.dumps(params,ensure_ascii=False)+'\n')
        self.process.stdin.flush()
        try:line=self.responses.get(timeout=timeout)
        except queue.Empty:
            # Out of time: a worker that can stop its call is asked to, and kept once it has answered (its
            # answer must be read here, or the next call would receive it).
            if soft_cancel and self.send_cancel():
                try:line=self.responses.get(timeout=CANCEL_GRACE)
                except queue.Empty:line=None
                if line is not None:
                    try:
                        reply = json.loads(line)
                    except ValueError:
                        reply = None
                    # Preserve graceful job_wait soft-cancel output & note instead of discarding it.
                    if (isinstance(reply, dict) and not reply.get('isError')
                            and params.get('name') in ('job_wait', 'job')):
                        return reply
                    raise WorkerTimeout('Operation timed out and was stopped. Check existing changes before retrying.')
            raise ValueError('Operation timed out. Check existing changes before retrying.') from None
        if line is None:raise ValueError('Tool worker stopped: '+''.join(self.errors)[-1000:])
        result=json.loads(line)
        if not isinstance(result,dict):raise ValueError('Invalid tool worker response.')
        return result


def _is_parallel_stateless(params):
    """True for independent, stateless foreground terminal calls that can run concurrently."""
    if not isinstance(params, dict):
        return False
    if params.get('name') not in ('terminal', 'shell_run'):
        return False
    args = params.get('arguments')
    if not isinstance(args, dict):
        return False
    action = str(args.get('action') or 'run').strip().lower()
    if action != 'run':
        return False
    if args.get('persistent') or args.get('pty') or args.get('tab_id') or args.get('background') or args.get('interactive'):
        return False
    return True


def serve(script, tools, name, version, timeout, protocol='2025-06-18',persistent=False,soft_cancel=False):
    active = {}
    lock = threading.Lock()
    output_lock = threading.Lock()
    serial = threading.Semaphore(1)
    parallel_sem = threading.Semaphore(6)
    worker = None

    def send(message):
        with output_lock:
            try:
                try:
                    wire = json.dumps(message, ensure_ascii=False, allow_nan=False)
                except ValueError:
                    safe_msg = {'jsonrpc': '2.0', 'id': None,
                                'error': {'code': -32600, 'message': 'Invalid non-finite JSON-RPC request id.'}}
                    wire = json.dumps(safe_msg, ensure_ascii=False, allow_nan=False)
                if any(0xD800 <= ord(ch) <= 0xDFFF for ch in wire):
                    wire = json.dumps(message, ensure_ascii=True, allow_nan=False)
                print(wire, flush=True)
            except (BrokenPipeError, OSError):
                pass

    def stop(process):
        if process is None:
            return
        try:
            if process.poll() is not None:
                pass
            elif os.name == 'nt':
                killer = str(Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32/taskkill.exe')
                subprocess.run([killer, '/F', '/T', '/PID', str(process.pid)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                    creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.killpg(process.pid, signal.SIGKILL)
        except (OSError, subprocess.TimeoutExpired):
            try:
                process.kill()
            except OSError:
                pass
        try:process.wait(timeout=3)
        except subprocess.TimeoutExpired:pass
        if process.stdin is not None and not process.stdin.closed:
            try:process.stdin.close()
            except (OSError,ValueError):pass

    def execute(request, slot):
        nonlocal worker
        process = None
        acquired = False
        keep_worker = False
        run_parallel = _is_parallel_stateless(request.get('params'))
        sem = parallel_sem if run_parallel else serial
        use_persistent = persistent and not run_parallel
        try:
            while not acquired:
                if slot['cancel'].is_set():
                    raise ValueError('Operation cancelled before execution.')
                acquired = sem.acquire(timeout=.1)
            if slot['cancel'].is_set():
                raise ValueError('Operation cancelled before execution.')
            with lock:
                if slot['cancel'].is_set():
                    raise ValueError('Operation cancelled before execution.')
                if use_persistent:
                    if worker is None or worker.process.poll() is not None:worker=_Worker(script)
                    process=worker.process
                else:
                    # Same command as _Worker: in the installed app sys.executable is the core, not Python.
                    process = subprocess.Popen(__import__('runtime_paths').command({'memory_mcp':'memory','skills_mcp':'skills'}.get(Path(script).stem,'pc'),'--mcp-worker'),
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, encoding='utf-8', errors='replace',
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                        start_new_session=os.name != 'nt')
                slot['process'] = process
                cancelled = slot['cancel'].is_set()
            if cancelled:
                # Nothing was sent: a persistent worker is untouched and stays.
                keep_worker = use_persistent
                raise ValueError('Operation cancelled before execution.')
            if use_persistent:
                try:
                    result=worker.request(request.get('params') or {},timeout,soft_cancel=soft_cancel)
                except WorkerTimeout:
                    keep_worker=True
                    raise
                # The worker answered: it is in step and stays, even when this call was cancelled meanwhile.
                keep_worker=True
            else:
                try:
                    out, err = process.communicate(json.dumps(request.get('params') or {}), timeout=timeout)
                except subprocess.TimeoutExpired:
                    stop(process)
                    process.communicate(timeout=5)
                    raise ValueError('Operation timed out. Check existing changes before retrying.')
                if slot['cancel'].is_set():
                    raise ValueError('Operation cancelled. Changes already completed are preserved; check state before retrying.')
                if process.returncode:raise ValueError('Tool worker stopped: '+err[-1000:])
                result = json.loads(out)
            if slot['cancel'].is_set():
                # Preserve graceful soft-cancel responses (e.g. job_wait / job(action='wait')
                # reporting unread output and noting that the background job keeps running).
                call_params = request.get('params') or {}
                call_name = call_params.get('name')
                call_args = call_params.get('arguments')
                is_job_wait = (
                    call_name == 'job_wait'
                    or (call_name == 'job' and isinstance(call_args, dict)
                        and str(call_args.get('action') or 'wait').strip().lower() == 'wait')
                )
                keep_soft = (
                    soft_cancel
                    and isinstance(result, dict)
                    and not result.get('isError')
                    and is_job_wait
                )
                if not keep_soft:
                    raise ValueError('Operation cancelled. Changes already completed are preserved; check state before retrying.')
            if not isinstance(result, dict):
                raise ValueError('Invalid tool worker response.')
        except Exception as error:
            result = {'isError':True, 'content':[{'type':'text','text':str(error)}]}
        finally:
            if process is not None and not keep_worker:
                stop(process)
            with lock:
                if worker is not None and worker.process is process and (not keep_worker or process.poll() is not None):worker=None
                active.pop(request['id'], None)
            if acquired:
                sem.release()
        send({'jsonrpc':'2.0','id':request['id'],'result':result})

    raw_stdin = getattr(sys.stdin, 'buffer', None)
    try:
        for raw_line in (raw_stdin if raw_stdin is not None else sys.stdin):
            if isinstance(raw_line, (bytes, bytearray)):
                try:
                    line = raw_line.decode('utf-8')
                except UnicodeDecodeError:
                    send({'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Parse error: invalid UTF-8.'}})
                    continue
            else:
                line = raw_line
            if not line.strip():
                continue
            try:
                request = json.loads(line)
            except ValueError:
                send({'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Parse error.'}})
                continue
            if not isinstance(request, dict):
                send({'jsonrpc':'2.0','id':None,'error':{'code':-32600,'message':'Invalid Request.'}})
                continue
            ident, method = request.get('id'), request.get('method')
            if method == 'notifications/cancelled':
                params = request.get('params')
                req_id = params.get('requestId') if isinstance(params, dict) else None
                with lock:
                    try:
                        slot = active.get(req_id) if (req_id is not None and not isinstance(req_id, bool)) else None
                    except TypeError:
                        slot = None
                    if slot:
                        slot['cancel'].set()
                        process = slot.get('process')
                    else:
                        process = None
                    current = worker
                if soft_cancel and process is not None and current is not None and current.process is process:
                    # The call in progress is asked to stop; the worker stays, with its background jobs. One that
                    # does not answer in time is stopped as before.
                    current.send_cancel()
                    def overdue(slot=slot, process=process):
                        time.sleep(CANCEL_GRACE)
                        with lock:
                            still = any(item is slot for item in active.values())
                        if still:
                            stop(process)
                    threading.Thread(target=overdue, daemon=True, name='worker-cancel-grace').start()
                else:
                    stop(process)
                continue
            if 'id' not in request:
                continue
            if (ident is None or isinstance(ident, (dict, list, bool))
                    or (isinstance(ident, float) and not math.isfinite(ident))):
                send({'jsonrpc':'2.0','id':None,'error':{'code':-32600,'message':'Invalid JSON-RPC request id.'}})
                continue
            with lock:
                duplicate = ident in active
                if not duplicate and method == 'tools/call':
                    slot = {'cancel':threading.Event()}
                    active[ident] = slot
            if duplicate:
                send({'jsonrpc':'2.0','id':ident,'error':{'code':-32600,'message':'Duplicate active request ID.'}})
                continue
            if method == 'tools/call':
                threading.Thread(target=execute, args=(request,slot), daemon=True).start()
                continue
            if method == 'initialize':
                result = {'protocolVersion':protocol,'capabilities':{'tools':{}},'serverInfo':{'name':name,'version':version}}
            elif method == 'tools/list':
                result = {'tools':tools}
            elif method == 'ping':
                result = {}
            else:
                send({'jsonrpc':'2.0','id':ident,'error':{'code':-32601,'message':'Unknown method.'}})
                continue
            send({'jsonrpc':'2.0','id':ident,'result':result})
    finally:
        with lock:
            slots = list(active.values())
            for slot in slots:
                slot['cancel'].set()
        for slot in slots:
            stop(slot.get('process'))
        if worker is not None:stop(worker.process)
