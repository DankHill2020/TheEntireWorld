"""Cross-module gameplay cooldown edits with independent hidden checks."""
from .models import BenchmarkCase


def cooldown_game_cases() -> tuple[BenchmarkCase, ...]:
    return (BenchmarkCase(
        'game_multifile_cooldowns', 'Ability readiness uses shared cooldown math', 'game_multifile',
        'Fix gameplay/cooldowns.py and gameplay/abilities.py only. In cooldowns.py implement '
        'remaining_ticks(ready_tick, current_tick): both arguments must be nonnegative integers '
        'excluding bool, otherwise raise ValueError. Return max(0, ready_tick - current_tick). '
        'In abilities.py implement ready_abilities(cooldowns, current_tick): cooldowns is an '
        'ordered mapping of ability names to ready ticks. Validate current_tick even for an empty '
        'mapping. Use the imported remaining_ticks helper for every entry, validate all entries '
        'including entries after a ready ability, and return a tuple containing names whose remaining '
        'ticks are zero, in original insertion order. Reject invalid ticks with ValueError. '
        'Do not mutate cooldowns or sort names. Preserve both public function names and signatures. '
        'Add type hints and useful :param and :return: docstrings.',
        {'gameplay/__init__.py':'',
         'gameplay/cooldowns.py':'def remaining_ticks(ready_tick, current_tick):\n    return ready_tick - current_tick\n',
         'gameplay/abilities.py':'from gameplay.cooldowns import remaining_ticks\n\ndef ready_abilities(cooldowns, current_tick):\n    return tuple(cooldowns)\n'},
        ('gameplay/cooldowns.py','gameplay/abilities.py'),
        r'''import sys,json,importlib
sys.path.insert(0,sys.argv[1])
c=importlib.import_module('gameplay.cooldowns'); a=importlib.import_module('gameplay.abilities')
checks=[]
def check(value,label): checks.append((bool(value),label))
def reject(call,label):
 try: call()
 except ValueError: check(True,label)
 except Exception: check(False,label)
 else: check(False,label)
check(c.remaining_ticks(2,8)==0 and c.remaining_ticks(10,3)==7,'clamp and future')
check(c.remaining_ticks(0,0)==0,'zero is ready')
reject(lambda:c.remaining_ticks(True,0),'bool ready tick')
reject(lambda:c.remaining_ticks(0,False),'bool current tick')
reject(lambda:c.remaining_ticks(-1,0),'negative ready tick')
reject(lambda:c.remaining_ticks(1,0.0),'float tick')
check(a.ready_abilities({'zeta':0,'future':9,'alpha':3},3)==('zeta','alpha'),'insertion and readiness')
check(a.ready_abilities({},0)==(),'empty')
reject(lambda:a.ready_abilities({},True),'empty still validates bool')
reject(lambda:a.ready_abilities({},-1),'empty still validates negative')
reject(lambda:a.ready_abilities({'ready':0,'invalid':-1},3),'validate later entry')
reject(lambda:a.ready_abilities({'ready':0,'invalid':False},3),'invalid mapped bool')
source={'zeta':0,'alpha':2}; a.ready_abilities(source,3); check(source=={'zeta':0,'alpha':2} and tuple(source)==('zeta','alpha'),'nonmutation')
original=c.remaining_ticks; calls=[]
def spy(ready,now): calls.append((ready,now)); return original(ready,now)
c.remaining_ticks=spy
if hasattr(a,'remaining_ticks'):a.remaining_ticks=spy
a.ready_abilities({'one':0,'two':8},3)
check((0,3) in calls and (8,3) in calls,'shared helper for every entry')
print(json.dumps({'passed':sum(x[0] for x in checks),'total':len(checks),'failures':[x[1] for x in checks if not x[0]]}))
''',14),)
