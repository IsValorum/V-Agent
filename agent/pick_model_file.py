"""Native file picker, opened only by the user's Browse button."""
import json
import os
import sys
from pathlib import Path
import tkinter as tk
from tkinter import filedialog

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

try:
    from runtime_paths import SETTINGS_ROOT
except Exception:                                    # imported from a test without the agent on sys.path
    SETTINGS_ROOT = Path.home() / '.v-agent'

STATE_FILE = SETTINGS_ROOT / 'picker-folders.json'
DIRECTORY_KINDS = {'plugin', 'project', 'maya', 'models'}


def _read_state():
    try:
        data = json.loads(Path(STATE_FILE).read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def initial_folder(kind, home=None):
    """Last folder used by this picker, else Downloads, else the user's home."""
    remembered = _read_state().get(kind)
    if isinstance(remembered, str) and remembered and Path(remembered).is_dir():
        return Path(remembered)
    home = Path(home) if home is not None else Path.home()
    downloads = home / 'Downloads'
    return downloads if downloads.is_dir() else home


def remember_folder(kind, folder):
    """Store the folder the native dialog returned, per picker kind."""
    if not isinstance(folder, (str, os.PathLike)):
        return
    candidate = Path(folder)
    if not candidate.is_dir():
        return
    state = _read_state()
    state[str(kind)] = str(candidate)
    try:
        from ui_preferences import atomic_json
        atomic_json(Path(STATE_FILE), state)
    except Exception:
        pass                                          # a read-only settings folder must not break the picker


def remember_selection(kind, path):
    if not path:
        return
    selected = Path(path)
    remember_folder(kind, selected if kind in DIRECTORY_KINDS else selected.parent)


def _title(kind):
    if kind == 'browser':
        return 'Abrir archivo local'
    if kind == 'draft' or kind == 'strata-draft':
        return 'Elegir cabeza MTP o draft'
    if kind == 'shard':
        return 'Elegir parte del modelo'
    if kind == 'template':
        return 'Elegir plantilla'
    if kind == 'encoder':
        return 'Elegir codificador de visión'
    if kind == 'engine':
        return 'Elegir motor'
    return 'Añadir modelo'


def _filetypes(kind):
    if kind == 'browser':
        return [('Archivos compatibles', '*.html *.htm *.xhtml *.pdf *.png *.jpg *.jpeg *.gif *.webp *.svg *.txt *.md *.json *.xml *.css *.js *.mjs'), ('Todos los archivos', '*.*')]
    if kind == 'template':
        return [('Plantilla Jinja', '*.jinja *.jinja2')]
    if kind == 'encoder':
        return [('Codificador Strata', 'strata-vision.exe')]
    if kind == 'engine':
        return [('Motor ejecutable', '*.exe')]
    if kind == 'strata-draft':
        return [('GGUF o DFlash2 safetensors', '*.gguf *.safetensors')]
    if kind == 'shard':
        return [('Parte de modelo GGUF', '*.gguf *.gguf_file')]
    return [('Modelo GGUF', '*.gguf')]


def _ask(kind, folder):
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    try:
        if kind == 'plugin':
            return filedialog.askdirectory(parent=root, title='Elegir carpeta del plugin', mustexist=True, initialdir=str(folder))
        if kind == 'project':
            return filedialog.askdirectory(parent=root, title='Elegir proyecto', mustexist=True, initialdir=str(folder))
        if kind == 'maya':
            return filedialog.askdirectory(parent=root, title='Elegir carpeta de Project Maya', mustexist=True, initialdir=str(folder))
        if kind == 'models':
            return filedialog.askdirectory(parent=root, title='Elegir carpeta de modelos', mustexist=True, initialdir=str(folder))
        return filedialog.askopenfilename(parent=root, title=_title(kind), initialdir=str(folder), filetypes=_filetypes(kind))
    finally:
        root.destroy()


def main(argv=None):
    arguments = sys.argv if argv is None else argv
    kind = arguments[1] if len(arguments) > 1 else 'model'
    folder = initial_folder(kind)
    path = _ask(kind, folder)
    if path:
        remember_selection(kind, path)
    print(json.dumps({'path': path, 'cancelled': not bool(path)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
