"""Additional independent held-out probes; never rewrite original benchmark scores."""
from __future__ import annotations

_HEADER="""import sys,json,importlib,copy
from fractions import Fraction
sys.path.insert(0,sys.argv[1])
module=importlib.import_module('edge_tasks.task')
checks=[]
def expect(label,call,wanted):
 try: ok=call()==wanted
 except BaseException: ok=False
 checks.append((bool(ok),label))
def condition(label,call):
 try: ok=bool(call())
 except BaseException: ok=False
 checks.append((ok,label))
def reject(label,call,kind=ValueError):
 try: call()
 except BaseException as error: ok=isinstance(error,kind)
 else: ok=False
 checks.append((ok,label))
"""
_FOOTER="\nprint(json.dumps({'passed':sum(ok for ok,_ in checks),'total':len(checks),'failures':[label for ok,label in checks if not ok]}))\n"


def edge_audit_source(case_id: str) -> str | None:
    """Return a separate probe program using only the original explicit task contract."""
    bodies={
        'edge_frame_rate_conversion':"""f=module.convert_frame
for frame in [-101,-5,-2,-1,0,1,2,5,101,2**63+7]:
 for source,target in [(3,1),(5,2),(7,3),(1001,30000)]:
  value=Fraction(frame*target,source)
  magnitude=abs(value)
  rounded=(magnitude+Fraction(1,2)).numerator//(magnitude+Fraction(1,2)).denominator
  wanted=-rounded if value<0 else rounded
  expect('exact rational '+str((frame,source,target)),lambda:f(frame,source,target),wanted)
""",
        'edge_asset_slot_remap':"""f=module.remap_slots
reject('False index is invalid despite zero being in range',lambda:f(['a'],[False]))
expect('original indices exceed unique-slot count',lambda:f(['a']*10,list(range(10))),(('a',),(0,)*10))
expect('names retain whitespace spelling',lambda:f([' A ','A',' A '],[2,1]),((' A ','A'),(0,1)))
for size in range(8):
 names=['slot'+str(i%3) for i in range(size)]
 indices=list(reversed(range(size)))
 unique=tuple(dict.fromkeys(names))
 wanted=(unique,tuple(unique.index(names[index]) for index in indices))
 expect('stable mapping '+str(size),lambda:f(iter(names),iter(indices)),wanted)
""",
        'edge_inventory_transaction':"""f=module.apply_inventory_delta
from collections import UserDict
expect('empty changes remove existing zero counts',lambda:f({'zero':0,'a':1},[]),{'a':1})
expect('mapping protocol supports UserDict',lambda:f(UserDict({'a':1}),[('a',2)]),{'a':3})
for amount in range(8):
 stock={'a':amount,'z':0};before=copy.deepcopy(stock)
 expect('transaction '+str(amount),lambda:f(stock,[('a',-amount),('b',amount)]),{'b':amount} if amount else {})
 condition('preserved '+str(amount),lambda:stock==before)
reject('later recovery cannot undo an intermediate overdraw',lambda:f({'a':1},[('a',-2),('a',2)]))
""",
        'edge_windows_export_stem':"""f=module.safe_export_stem
for prefix in ['CON','PRN','AUX','NUL']+['COM'+str(i) for i in range(1,10)]+['LPT'+str(i) for i in range(1,10)]:
 value=prefix.lower()+'.mesh'
 expect('reserved '+value,lambda:f(value),'_'+value)
for value in ['COM0','COM10','LPT10','conifer','Résumé_猫','.hidden']:
 expect('nonreserved '+value,lambda:f(value),value)
for value in ['a/b','x<y',' a. ','name'+chr(0)+'item']:
 condition('idempotent '+repr(value),lambda:f(f(value))==f(value))
""",
        'edge_callback_execution':"""f=module.execute_callbacks
class Add:
 def __init__(self,amount): self.amount=amount
 def __call__(self,value): return value+self.amount
expect('callable instances',lambda:f([Add(2),Add(-1)],3),(4,(5,4)))
for count in range(6):
 callbacks=[Add(i) for i in range(count)]
 history=[];current=3
 for i in range(count): current+=i;history.append(current)
 expect('generator callback chain '+str(count),lambda:f(iter(callbacks),3),(current,tuple(history)))
original=LookupError('original object')
def fail(value): raise original
try: f([Add(1),fail],0)
except RuntimeError as error: chained=str(error)=='callback 1 failed' and error.__cause__ is original
except BaseException: chained=False
else: chained=False
condition('exact index and original cause object',lambda:chained)
def exit_callback(value): raise SystemExit(7)
reject('SystemExit is not swallowed',lambda:f([exit_callback],0),SystemExit)
""",
        'edge_timeline_events':"""f=module.events_between
expect('equal times do not sort payloads',lambda:f([(1,{'k':1}),(1,'a'),(1,None)],0,1,4),({'k':1},'a',None))
condition('falsey payload types are retained',lambda:f([(1,False),(2,None)],0,2,4)[0] is False and f([(1,False),(2,None)],0,2,4)[1] is None)
for previous,current in [(0,1),(1,3),(3,1),(2,0),(0,0)]:
 events=[(3,'last'),(1,'z'),(1,'a'),(0,'first'),(2,'middle')]
 span=(current-previous)%4
 selected=sorted(((time-previous)%4,index,payload) for index,(time,payload) in enumerate(events) if 0<(time-previous)%4<=span)
 wanted=tuple(row[2] for row in selected)
 expect('circular window '+str((previous,current)),lambda:f(iter(events),previous,current,4,True),wanted)
""",
    }
    body=bodies.get(case_id)
    return _HEADER+body+_FOOTER if body is not None else None
