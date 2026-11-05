"""Bounded fresh-source fallback for exact named Python declarations."""
import ast,os,re
from collections import deque
from pathlib import Path
from reasoning_runtime import SymbolHit

def live_named_symbol_hits(name, roots, *, kind='function', limit=24, max_files=12000):
    if not re.fullmatch(r'[A-Za-z_]\w*',name):return []
    pattern=re.compile(r'(?m)^\s*(?:async\s+)?(?:def|class)\s+'+re.escape(name)+r'\s*[:(]')
    ignored={'.git','.hg','.svn','.venv','venv','node_modules','__pycache__','site-packages','dist','build','results','.ai_studio'}
    queue=deque();seen=set();hits=[];inspected=0
    allowed=[Path(p).resolve() for p in roots if Path(p).is_dir()]
    queue.extend(allowed)
    while queue and inspected<max_files:
        folder=queue.popleft()
        try:entries=sorted(os.scandir(folder),key=lambda e:e.name.casefold())
        except OSError:continue
        for entry in entries:
            if entry.is_symlink():continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name.casefold() not in ignored and not entry.name.startswith('.'):queue.append(Path(entry.path))
                continue
            if not entry.name.endswith(('.py','.pyi')):continue
            path=Path(entry.path);key=str(path).casefold()
            if key in seen:continue
            seen.add(key);inspected+=1
            if inspected>max_files:break
            try:
                if entry.stat().st_size>2000000:continue
                source=path.read_text(encoding='utf-8-sig')
                if not pattern.search(source):continue
                tree=ast.parse(source)
            except (OSError,UnicodeError,SyntaxError):continue
            def visit(node,parents=()):
                for child in ast.iter_child_nodes(node):
                    declaration=isinstance(child,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))
                    if declaration and child.name==name and (isinstance(child,ast.ClassDef)==(kind=='class')):
                        hits.append(SymbolHit(symbol_id=0,name=name,qualname='.'.join((*parents,name)),kind='class' if kind=='class' else 'method' if parents else 'function',path=str(path.resolve()),rel_path=str(path),start_line=child.lineno,end_line=getattr(child,'end_lineno',child.lineno),score=100,source_scope='project',metadata={'match_kinds':'live_exact_declaration'}))
                    visit(child,(*parents,child.name) if declaration else parents)
            visit(tree)
        if len(hits)>=limit:break
    return hits[:limit]
