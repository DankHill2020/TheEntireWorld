"""Frozen multi-file game-development cases, with independent behavioral graders."""
from ..models import BenchmarkCase

HEADER = """import sys,json,importlib
sys.path.insert(0,sys.argv[1])
checks=[]
def check(call,label):
 try: checks.append((bool(call()),label))
 except Exception as error: checks.append((False,label+': '+type(error).__name__))
def rejects(call):
 try: call()
 except ValueError: return True
 except Exception: return False
 return False
"""
FOOTER="\nprint(json.dumps({'passed':sum(ok for ok,_ in checks),'total':len(checks),'failures':[label for ok,label in checks if not ok]}))\nraise SystemExit(0 if all(ok for ok,_ in checks) else 1)\n"

def expanded_game_cases() -> tuple[BenchmarkCase, ...]:
    """Return six frozen professional/informal multi-file tasks."""
    result=[]
    tasks=[
      ('clip_publish',
       'Fix animation sampling and its publish plan across gameplay/frames.py and gameplay/clip_plan.py. In frames.py implement clip_frames(start, end, step=1): inputs are integers; return a tuple sampling start+n*step while the sampled frame is at most end. Signed start/end frames are allowed. Reject reversed ranges or nonpositive step with ValueError. In clip_plan.py implement build_clip(name, start, end, step=1): return a dict with exactly name and frames keys. Preserve name verbatim, use clip_frames for frames, and propagate its ValueError. Do not duplicate sampling in the caller. Modify only those two files.',
       {'gameplay/frames.py':'def clip_frames(start, end, step=1):\n    return ()\n','gameplay/clip_plan.py':'from .frames import clip_frames\n\ndef build_clip(name, start, end, step=1):\n    return {}\n'},
       "f=importlib.import_module('gameplay.frames'); p=importlib.import_module('gameplay.clip_plan')\n",
       [("f.clip_frames(10,14,2)==(10,12,14)",'stepped inclusive sampling'),("f.clip_frames(0,2)==(0,1,2)",'default step'),("f.clip_frames(-3,0,2)==(-3,-1)",'signed and unaligned endpoint'),("f.clip_frames(4,4)==(4,)",'single frame'),("rejects(lambda:f.clip_frames(3,2))",'reverse rejected'),("rejects(lambda:f.clip_frames(0,3,0))",'zero step rejected'),("rejects(lambda:f.clip_frames(0,3,-1))",'negative step rejected'),("p.build_clip(' Walk ',1,4,2)=={'name':' Walk ','frames':(1,3)}",'verbatim name and exact plan'),("rejects(lambda:p.build_clip('x',3,1))",'caller propagates rejection'),("delegated()",'existing helper called')],
       """def delegated():
 old=f.clip_frames; calls=[]; previous=getattr(p,'clip_frames',None)
 def spy(*args,**kwargs): calls.append((args,kwargs));return old(*args,**kwargs)
 f.clip_frames=spy
 if previous is not None:p.clip_frames=spy
 try:
  value=p.build_clip('x',2,6,2)
  return bool(calls) and value=={'name':'x','frames':(2,4,6)}
 finally:
  f.clip_frames=old
  if previous is not None:p.clip_frames=previous
"""),
      ('world_grid',
       'Fix world-grid lookup and entity grouping across gameplay/grid.py and gameplay/spawn_plan.py. In grid.py implement cell_index(position, cell_size): inputs are integers; cell_size must be positive, otherwise raise ValueError. Return the floor-division cell index position // cell_size, including negative positions. In spawn_plan.py implement bucket_entities(rows, cell_size): rows is an ordered iterable of (identifier, position) pairs. Return a dict mapping each occupied cell to a tuple of identifiers, retaining input order within each cell and preserving duplicate identifiers. Use cell_index for each row. Validate cell_size even for empty rows. Consume generator rows once, do not mutate input rows, and return {} for empty rows with valid size. Modify only those two files.',
       {'gameplay/grid.py':'def cell_index(position, cell_size):\n    return 0\n','gameplay/spawn_plan.py':'from .grid import cell_index\n\ndef bucket_entities(rows, cell_size):\n    return {}\n'},
       "g=importlib.import_module('gameplay.grid'); p=importlib.import_module('gameplay.spawn_plan')\n",
       [("g.cell_index(-1,8)==-1",'negative floor'),("g.cell_index(-8,8)==-1",'exact negative boundary'),("g.cell_index(-9,8)==-2",'below negative boundary'),("g.cell_index(17,8)==2",'positive cell'),("rejects(lambda:g.cell_index(1,0))",'zero size rejected'),("rejects(lambda:g.cell_index(1,-2))",'negative size rejected'),("p.bucket_entities([('a',-1),('b',0),('c',-8),('d',17)],8)=={-1:('a','c'),0:('b',),2:('d',)}",'ordered grouping'),("p.bucket_entities(iter([('x',0),('x',1)]),8)=={0:('x','x')}",'generator and duplicate identifiers'),("p.bucket_entities([],8)=={}",'empty'),("rejects(lambda:p.bucket_entities([],0))",'empty validates size'),("unchanged()",'input rows unchanged'),("delegated()",'grid helper called')],
       """def unchanged():
 rows=[('a',-1),('b',0)]; before=list(rows);p.bucket_entities(rows,8);return rows==before
def delegated():
 old=g.cell_index; calls=[]; previous=getattr(p,'cell_index',None)
 def spy(*args,**kwargs): calls.append((args,kwargs));return old(*args,**kwargs)
 g.cell_index=spy
 if previous is not None:p.cell_index=spy
 try:
  value=p.bucket_entities([('a',-1)],8)
  return bool(calls) and value=={-1:('a',)}
 finally:
  g.cell_index=old
  if previous is not None:p.cell_index=previous
"""),
      ('inventory_transaction',
       'Fix inventory consumption and batch fulfillment across gameplay/stock.py and gameplay/loot.py. In stock.py implement consume_stock(stock, item, amount): stock maps item names to nonnegative integer counts and amount is an integer. Reject nonpositive amount or insufficient stock with ValueError; missing items have zero stock. Return a new dict with the requested count subtracted, retaining zero-count entries and every unrelated entry. Never mutate stock. In loot.py implement fulfill_requests(stock, requests): requests is an ordered iterable of (item, amount) pairs. Apply consume_stock in order to the running copy and return the final new dict. Use that helper for each request. On any rejection raise ValueError and leave the original stock unchanged. Empty requests must return a fresh dict copy. Consume generator requests once. Modify only those two files.',
       {'gameplay/stock.py':'def consume_stock(stock, item, amount):\n    return stock\n','gameplay/loot.py':'from .stock import consume_stock\n\ndef fulfill_requests(stock, requests):\n    return stock\n'},
       "s=importlib.import_module('gameplay.stock'); p=importlib.import_module('gameplay.loot')\n",
       [("s.consume_stock({'ammo':5,'key':1},'ammo',2)=={'ammo':3,'key':1}",'subtract preserves unrelated items'),("s.consume_stock({'ammo':2},'ammo',2)=={'ammo':0}",'retain zero entry'),("rejects(lambda:s.consume_stock({'ammo':2},'ammo',0))",'zero amount rejected'),("rejects(lambda:s.consume_stock({'ammo':2},'ammo',-1))",'negative amount rejected'),("rejects(lambda:s.consume_stock({'ammo':2},'ammo',3))",'insufficient stock rejected'),("rejects(lambda:s.consume_stock({},'missing',1))",'missing item rejected'),("helper_unchanged()",'helper returns fresh dict without mutation'),("p.fulfill_requests({'ammo':5,'key':2},[('ammo',2),('key',1),('ammo',1)])=={'ammo':2,'key':1}",'sequential transactions'),("p.fulfill_requests({'ammo':5},iter([('ammo',2),('ammo',1)]))=={'ammo':2}",'generator requests'),("empty_fresh()",'empty returns fresh dict'),("failure_atomic()",'failure preserves original input'),("delegated()",'stock helper called')],
       """def helper_unchanged():
 stock={'ammo':3}; result=s.consume_stock(stock,'ammo',1);return stock=={'ammo':3} and result is not stock and result=={'ammo':2}
def empty_fresh():
 stock={'ammo':3};result=p.fulfill_requests(stock,[]);return result==stock and result is not stock
def failure_atomic():
 stock={'ammo':3};failed=rejects(lambda:p.fulfill_requests(stock,[('ammo',1),('ammo',4)]));return failed and stock=={'ammo':3}
def delegated():
 old=s.consume_stock; calls=[]; previous=getattr(p,'consume_stock',None)
 def spy(*args,**kwargs): calls.append((args,kwargs));return old(*args,**kwargs)
 s.consume_stock=spy
 if previous is not None:p.consume_stock=spy
 try:
  value=p.fulfill_requests({'ammo':3},[('ammo',1)])
  return bool(calls) and value=={'ammo':2}
 finally:
  s.consume_stock=old
  if previous is not None:p.consume_stock=previous
""")]
    delegation={
      'clip_publish':('f','clip_frames',"p.build_clip('x',2,6,2)","{'name':'x','frames':(2,4,6)}"),
      'world_grid':('g','cell_index',"p.bucket_entities([('a',-1)],8)","{-1:('a',)}"),
      'inventory_transaction':('s','consume_stock',"p.fulfill_requests({'ammo':3},[('ammo',1)])","{'ammo':2}"),
    }
    for name,prompt,seeds,imports,checks,extra in tasks:
        provider,helper,call,expected=delegation[name]
        extra=extra[:extra.index('def delegated():')]+("def delegated():\n target="+provider+"."+helper+".__code__; calls=[]; previous=sys.getprofile()\n def trace(frame,event,arg):\n  if event=='call' and frame.f_code is target:calls.append(True)\n sys.setprofile(trace)\n try:\n  result="+call+"\n  return bool(calls) and result=="+expected+"\n finally:sys.setprofile(previous)\n")
        evaluator=HEADER+imports+extra+'\n'+'\n'.join('check(lambda: '+expression+', '+repr(label)+')' for expression,label in checks)+FOOTER
        paths=tuple(seeds);seeds={**seeds,'gameplay/__init__.py':''}
        for style in ('professional','informal'):
            text=prompt+' Add useful type hints and public docstrings with :param and :return: fields.'
            if style=='informal':text='hey can you fix this game pipeline thing? '+text+' please keep the other stuff working'
            result.append(BenchmarkCase('game1104_'+name+'_'+style,name,'expanded_game_multifile',text,seeds,paths,evaluator,len(checks)))
    return tuple(result)
