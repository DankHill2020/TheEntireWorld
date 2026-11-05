"""Additional frozen game-development coding cases, November 4."""
from ..models import BenchmarkCase

def development_cases():
    tasks=[
      ('asset_paths','Find and reuse the existing canonical_path helper in devcase/paths.py to repair unique_assets in devcase/catalog.py. Return a tuple of canonical paths in first-seen order, dropping duplicates. Do not mutate inputs. Change only catalog.py.',
       {'devcase/paths.py':"def canonical_path(path):\n    return path.replace(chr(92), '/').strip().casefold()\n",'devcase/catalog.py':"def unique_assets(paths):\n    return paths\n"},('devcase/catalog.py',),
       "from devcase.catalog import unique_assets as f",[("f(['A/B','a/b',' C/D ']) == ('a/b','c/d')","dedup order"),("f([])==()","empty"),("f(iter(['X','x','Y']))==('x','y')","generator"),("f(['a'+chr(92)+'b','A/B'])==('a/b',)","separator")]),
      ('sequence_end','Debug devcase/sequence.py: end_frame(start, count) currently returns one past the last frame. Return start+count-1 for positive count, and None for zero count. Negative counts raise ValueError. Signed start frames are allowed. Change only sequence.py.',
       {'devcase/sequence.py':"def end_frame(start, count):\n    return start + count\n"},('devcase/sequence.py',),
       "from devcase.sequence import end_frame as f",[("f(10,1)==10","single"),("f(-3,4)==0","signed"),("f(8,0) is None","empty"),("f(1,4)==4","inclusive")]),
      ('multifile_tags','Update devcase/tags.py and devcase/publish.py. clean_tags(values) must strip strings, drop blanks, remove duplicates case-insensitively while retaining first spelling and order, and return a tuple. make_record(name, tags) must return a dict with exactly name and tags, preserving name verbatim and using clean_tags for tags. Do not mutate inputs; reuse the helper across files.',
       {'devcase/tags.py':"def clean_tags(values):\n    return values\n",'devcase/publish.py':"def make_record(name, tags):\n    return {'name': name}\n"},('devcase/tags.py','devcase/publish.py'),
       "from devcase.tags import clean_tags as f\nfrom devcase.publish import make_record",[("f([' Hero ','hero','',' Prop '])==('Hero','Prop')","canonical tags"),("f([])==()","empty"),("make_record(' A ',['x','X'])=={'name':' A ','tags':('x',)}","shared helper"),("f(iter(['a',' A ','b']))==('a','b')","generator")])]
    result=[]
    for key,prompt,seeds,allowed,imports,checks in tasks:
        seeds={k:v.replace('\\n','\n') for k,v in seeds.items()};seeds['devcase/__init__.py']=''
        lines=['import sys,json','sys.path.insert(0,sys.argv[1])',imports.replace('\\n','\n'),'checks=[]','def check(fn,label):','    try: checks.append((bool(fn()),label))','    except Exception as error: checks.append((False,label+": "+type(error).__name__))']
        for expression,label in checks:lines.append('check(lambda: '+expression+', '+repr(label)+')')
        if key=='sequence_end':
            lines += ['try: f(0,-1)','except ValueError: checks.append((True,"negative count"))','except Exception: checks.append((False,"negative count"))','else: checks.append((False,"negative count"))']
        lines += ['print(json.dumps({"passed":sum(ok for ok,_ in checks),"total":len(checks),"failures":[label for ok,label in checks if not ok]}))','raise SystemExit(0 if all(ok for ok,_ in checks) else 1)']
        for rough in (False,True):
            wording=prompt if not rough else 'hey can you fix this game pipeline thing? '+prompt+' please keep the other stuff working'
            result.append(BenchmarkCase('dev1104_'+key+('_rough' if rough else '_professional'),key,'game_development',wording,seeds,allowed,'\n'.join(lines),len(checks)+(key=='sequence_end')))
    return tuple(result)
