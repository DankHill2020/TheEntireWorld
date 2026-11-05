"""Multi-module game tasks with independent post-run behavioral checks."""
from .models import BenchmarkCase


def multifile_game_cases() -> tuple[BenchmarkCase, ...]:
    """Return cross-module tasks outside bounded record compilation."""
    header = '''import sys,json,importlib
sys.path.insert(0,sys.argv[1])
checks=[]
def check(value,label): checks.append((bool(value),label))
def reject(call,label):
 try: call()
 except ValueError: check(True,label)
 except Exception: check(False,label)
 else: check(False,label)
'''
    footer = '\nprint(json.dumps({"passed":sum(x[0] for x in checks),"total":len(checks),"failures":[x[1] for x in checks if not x[0]]}))\n'
    damage = BenchmarkCase(
        'game_multifile_damage', 'Armor-aware combat and replay integration', 'game_multifile',
        'Fix the combat bug across game/combat.py and game/replay.py. '
        'In combat.py change apply_hit to apply_hit(health, damage, armor=0): health, damage and armor '
        'must be nonnegative integers excluding bool, otherwise raise ValueError. Return max(0, health - max(0, damage - armor)). '
        'Keep DEFAULT_HEALTH unchanged. In replay.py update simulate_hits(health, hits) to accept an iterable of '
        '(damage, armor) pairs, apply apply_hit in order, and return a tuple of health after every hit. '
        'Validate initial health even for no hits. Validate malformed pairs and invalid damage/armor with ValueError, '
        'including hits after health reaches zero. Keep inputs unchanged and consume generators once. '
        'Use the imported combat helper rather than duplicating its calculation. Modify only those two files. '
        'Keep both public function names, add type hints and useful :param and :return: docstrings.',
        {'game/__init__.py':'',
         'game/combat.py':'DEFAULT_HEALTH = 100\n\ndef apply_hit(health, damage):\n    return health - damage\n',
         'game/replay.py':'from game.combat import apply_hit\n\ndef simulate_hits(health, hits):\n    return tuple(apply_hit(health, damage) for damage in hits)\n'},
        ('game/combat.py','game/replay.py'),
        header + '''c=importlib.import_module('game.combat'); r=importlib.import_module('game.replay')
check(c.apply_hit(100,30,10)==80,'armor')
check(c.apply_hit(10,50)==0 and c.apply_hit(10,2,8)==10,'clamp and default')
check(r.simulate_hits(100,[(30,10),(90,0),(1,0)])==(80,0,0),'sequential')
check(r.simulate_hits(5,iter([(2,1),(3,0)]))==(4,1),'generator')
check(r.simulate_hits(0,[])==() and c.DEFAULT_HEALTH==100,'empty and constant')
reject(lambda:c.apply_hit(1,True),'bool')
reject(lambda:r.simulate_hits(True,[]),'empty invalid initial')
reject(lambda:r.simulate_hits(1,[(5,0),(2,-1)]),'validate after death')
reject(lambda:r.simulate_hits(1,[(1,)]),'malformed row')
a=[(2,0)]; r.simulate_hits(5,a); check(a==[(2,0)],'nonmutation')
old=c.apply_hit; calls=[]
def spy(health,damage,armor=0): calls.append((health,damage,armor)); return old(health,damage,armor)
c.apply_hit=spy
if hasattr(r,'apply_hit'): r.apply_hit=spy
r.simulate_hits(5,[(2,1)]); check((5,2,1) in calls,'shared helper')
''' + footer, 11)
    dependencies = BenchmarkCase(
        'game_multifile_asset_dependencies', 'Dependency-safe asset bundle publishing', 'game_multifile',
        'Implement dependency-safe publishing across assets/dependencies.py and assets/publish.py. '
        'In dependencies.py implement dependency_order(graph, roots): graph maps asset names to ordered dependency '
        'iterables, roots is an ordered iterable. Return a tuple with each reachable asset once, dependencies before '
        'dependents, using depth-first traversal preserving root and dependency order. Missing graph entries are leaf assets. '
        'Reject reachable cycles with ValueError, but ignore unreachable cycles. Do not mutate graph or roots; '
        'support generator roots. In publish.py implement build_bundle(graph, roots, excluded=()): get the complete '
        'order from dependency_order, then filter out excluded names and return a list. Exclusion must not prune '
        'dependency traversal or hide cycles. Use the imported dependency_order helper. Only edit those two files. '
        'Keep public names, add type hints and useful :param and :return: docstrings.',
        {'assets/__init__.py':'',
         'assets/dependencies.py':'def dependency_order(graph, roots):\n    return tuple(roots)\n',
         'assets/publish.py':'from assets.dependencies import dependency_order\n\ndef build_bundle(graph, roots, excluded=()):\n    return list(roots)\n'},
        ('assets/dependencies.py','assets/publish.py'),
        header + '''d=importlib.import_module('assets.dependencies'); p=importlib.import_module('assets.publish')
g={'hero':['mesh','material'],'mesh':['skeleton'],'material':['texture'],'other':['other']}
check(d.dependency_order(g,['hero'])==('skeleton','mesh','texture','material','hero'),'depth first')
check(d.dependency_order({'a':['c'],'b':['c']},['b','a','b'])==('c','b','a'),'stable shared')
check(d.dependency_order({},iter(['x','x','y']))==('x','y'),'generator leaves')
check(d.dependency_order(g,[])==(),'empty ignores cycle')
reject(lambda:d.dependency_order({'a':['b'],'b':['a']},['a']),'reachable cycle')
reject(lambda:d.dependency_order({'a':['a']},['a']),'self cycle')
check(p.build_bundle(g,['hero'],['mesh'])==['skeleton','texture','material','hero'],'filter after traversal')
reject(lambda:p.build_bundle({'a':['a']},['a'],['a']),'excluded cycle')
check(g['hero']==['mesh','material'] and g['other']==['other'],'nonmutation')
old=d.dependency_order; calls=[]
def spy(graph,roots): calls.append(True); return old(graph,roots)
d.dependency_order=spy
if hasattr(p,'dependency_order'): p.dependency_order=spy
p.build_bundle({},['x']); check(bool(calls),'shared helper')
''' + footer, 10)
    return damage, dependencies
