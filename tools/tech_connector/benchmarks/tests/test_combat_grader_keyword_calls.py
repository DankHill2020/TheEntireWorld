"""The independent grader accepts valid public keyword calls and still rejects copied math."""
import json,subprocess,sys,tempfile,unittest
from pathlib import Path
from tech_connector.benchmarks.code_agent.multifile_game_cases import multifile_game_cases

HELPER='DEFAULT_HEALTH=100\ndef apply_hit(health,damage,armor=0):\n    if any(type(v) is not int or v<0 for v in (health,damage,armor)): raise ValueError()\n    return max(0,health-max(0,damage-armor))\n'
CONSUMER='from game.combat import apply_hit\ndef simulate_hits(health,hits):\n    health=apply_hit(health,0)\n    result=[]\n    for row in hits:\n        try: damage,armor=row\n        except (ValueError,TypeError): raise ValueError()\n        health=apply_hit(health=health,damage=damage,armor=armor)\n        result.append(health)\n    return tuple(result)\n'

class CombatGraderKeywordTests(unittest.TestCase):
    def grade(self,consumer):
        case=next(c for c in multifile_game_cases() if c.case_id=='game_multifile_damage')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'game').mkdir();(root/'game/__init__.py').write_text('',encoding='utf-8')
            (root/'game/combat.py').write_text(HELPER,encoding='utf-8');(root/'game/replay.py').write_text(consumer,encoding='utf-8')
            checker=root/'checker.py';checker.write_text(case.evaluator_source,encoding='utf-8')
            completed=subprocess.run([sys.executable,str(checker),str(root)],capture_output=True,text=True,timeout=15)
            self.assertEqual(0,completed.returncode,completed.stderr)
            return json.loads(completed.stdout)
    def test_public_keyword_positional_and_local_import_calls_are_valid(self):
        for source in [CONSUMER,CONSUMER.replace('apply_hit(health=health,damage=damage,armor=armor)','apply_hit(health,damage,armor)'),CONSUMER.replace('from game.combat import apply_hit\n','').replace('def simulate_hits(health,hits):\n','def simulate_hits(health,hits):\n    from game.combat import apply_hit\n')]:
            with self.subTest(source=source[:50]):
                result=self.grade(source);self.assertEqual(11,result['total']);self.assertEqual(11,result['passed'])
    def test_copied_calculation_still_fails_delegation_check(self):
        source=CONSUMER.replace('apply_hit(health=health,damage=damage,armor=armor)','max(0,health-max(0,damage-armor))')
        result=self.grade(source);self.assertEqual(11,result['total']);self.assertIn('shared helper',result['failures']);self.assertLess(result['passed'],11)
