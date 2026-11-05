"""Independent pure-Python gameplay and asset processing benchmark fixtures."""
from .models import BenchmarkCase

def game_dev_cases() -> tuple[BenchmarkCase, ...]:
    """Return coding tasks that do not require a running engine."""
    definitions = [
        ('gameplay_spawn_budget', 'allocate_spawns',
         'Implement allocate_spawns(requests, capacity) in game/task.py. Capacity must be a nonnegative integer excluding bool; reject invalid capacity with ValueError. Requests is an iterable of (name, cost) pairs; names must be nonblank strings and costs positive integers excluding bool. Validate all rows even after capacity is exhausted. Reject malformed rows with ValueError. Greedily accept each affordable request in input order, subtract its cost, skip unaffordable requests, and return a tuple of accepted names. Preserve name spelling and do not mutate requests.',
         "check(f([('boss',9),('grunt',2),('medic',3)],5)==('grunt','medic'),'greedy')\ncheck(f([],0)==(),'empty')\ncheck(f([('a',2),('a',2)],4)==('a','a'),'duplicates retained')\ncheck(f([('a',1)],0)==(),'zero')\nreject(lambda:f([],True),'bool capacity')\nreject(lambda:f([], -1),'negative capacity')\nreject(lambda:f([('a',1),('bad',0)],1),'validate exhausted')\nreject(lambda:f([(' ',1)],3),'blank name')"),
        ('asset_texture_budget', 'select_mips',
         'Implement select_mips(sizes, budget) in game/task.py. Sizes is an iterable of positive integer byte sizes excluding bool ordered from largest mip to smallest; budget is a nonnegative integer excluding bool. Reject malformed values with ValueError. Return the lowest index whose suffix sum fits the budget, or None if none fits. Empty sizes returns None. Do not mutate input.',
         "check(f([64,16,4],84)==0,'full')\ncheck(f([64,16,4],20)==1,'suffix')\ncheck(f([64,16,4],4)==2,'smallest')\ncheck(f([64,16,4],3) is None,'none')\ncheck(f([],0) is None,'empty')\nreject(lambda:f([True],1),'bool size')\nreject(lambda:f([0],1),'zero size')\nreject(lambda:f([1],True),'bool budget')"),
        ('gameplay_save_migration', 'migrate_save',
         'Implement migrate_save(data) in game/task.py. Accept a mapping with version 1 or 2 (strict integer excluding bool), player a nonblank string, and gold a nonnegative strict integer. Reject malformed input with ValueError. Version 1 uses coins instead of gold; migrate coins to gold. Return a fresh dictionary with exactly version=2, player, gold, inventory. Inventory defaults to [] and must be a list of strings. Copy the inventory list so result mutation cannot change input. Strip player whitespace. Ignore extra input keys. Preserve falsey values.',
         "check(f({'version':1,'player':' A ','coins':0})=={'version':2,'player':'A','gold':0,'inventory':[]},'v1')\ncheck(f({'version':2,'player':'A','gold':3,'other':4})=={'version':2,'player':'A','gold':3,'inventory':[]},'exact keys')\na={'version':2,'player':'A','gold':0,'inventory':['sword']}; b=f(a); b['inventory'].append('shield'); check(a['inventory']==['sword'],'detached')\nreject(lambda:f({'version':True,'player':'A','coins':0}),'bool version')\nreject(lambda:f({'version':3,'player':'A','gold':0}),'unsupported version')\nreject(lambda:f({'version':2,'player':' ','gold':0}),'blank player')\nreject(lambda:f({'version':2,'player':'A','gold':True}),'bool gold')\nreject(lambda:f({'version':2,'player':'A','gold':0,'inventory':[2]}),'inventory type')"),
    ]
    result=[]
    for case_id, function, prompt, checks in definitions:
        parameters = {'allocate_spawns':'requests, capacity', 'select_mips':'sizes, budget', 'migrate_save':'data'}[function]
        evaluator = '''import sys,json,importlib
sys.path.insert(0,sys.argv[1])
checks=[]
def check(value,label): checks.append((bool(value),label))
def reject(call,label):
 try: call()
 except ValueError: check(True,label)
 except Exception: check(False,label)
 else: check(False,label)
'''
        evaluator += f'f=importlib.import_module("game.task").{function}\n' + checks
        evaluator += '\nprint(json.dumps({"passed":sum(x[0] for x in checks),"total":len(checks),"failures":[x[1] for x in checks if not x[0]]}))\n'
        result.append(BenchmarkCase(case_id, case_id.replace('_',' '), 'game_development',
            prompt + ' Modify only that file. Add type hints and a useful docstring with :param and :return: fields.',
            {'game/task.py':f'def {function}({parameters}):\n    return None\n'}, ('game/task.py',), evaluator, 8))
    from .multifile_game_cases import multifile_game_cases
    from .cooldown_game_cases import cooldown_game_cases
    return tuple(result) + multifile_game_cases() + cooldown_game_cases()
