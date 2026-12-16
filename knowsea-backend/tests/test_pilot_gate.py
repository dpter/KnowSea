from unittest import TestCase
from scripts.pilot_gate import Baseline, Run, SIZES, evaluate, freeze


class Gate(TestCase):
    def setUp(self):
        cases = [dict(id=f'{category}-{i}', category=category, series='held-out')
                 for category, n in SIZES.items() for i in range(n)]
        self.base = Baseline(version='unit', owner='qa', approval='test', baseline_record='test',
                             timeout=120, budget=10, development_series=['dev'], cases=cases)
        load = dict(concurrency=10, minutes=30, errors=0, count=500, p95_ms=1200)
        entry = dict(scores=[dict(id=c['id'], passed=True, recall5=1, unsupported_amount=False) for c in cases],
            times=[dict(participant=str(i), first='manual' if i%2 else 'ai', manual=100, ai=60, manual_ok=True, ai_ok=True)
                   for i in range(20)], channel='unit', degradation='none', search=load, answers=load, cost=0, coverage=1)
        self.run = Run(run_id='unit', baseline_sha256=freeze(self.base), revision='unit', model='test', index='test',
            retest='2027-01-01', workbench=entry, application=entry, recovery_record='unit', integration_record='unit')

    def test_overlap_duplicate_or_modified_baseline_blocked(self):
        self.base.cases[0].series = 'dev'
        with self.assertRaises(ValueError):
            freeze(self.base)
        self.base.cases[0].series = 'other'
        with self.assertRaises(ValueError):
            evaluate(self.base, self.run)
        self.base.cases[0].id = self.base.cases[1].id
        with self.assertRaises(ValueError):
            freeze(self.base)

    def test_decisions_and_missing_evidence(self):
        self.assertEqual(evaluate(self.base, self.run)['decision'], '扩大试点')
        self.run.application.scores[0].unsupported_amount = True
        report = evaluate(self.base, self.run)
        self.assertEqual(report['decision'], '仅检索')
        self.assertEqual(report['differences'], ['fact-0'])
        self.run.application.scores.pop()
        self.assertEqual(evaluate(self.base, self.run)['decision'], '暂停')

    def test_unpriced_missing_people_and_permissions(self):
        for change in [dict(coverage=.99), dict(cost=None), dict(times=[]), dict(answers=None)]:
            run = self.run.model_copy(deep=True)
            run.workbench = run.workbench.model_copy(update=change)
            self.assertEqual(evaluate(self.base, run)['decision'], '暂停')
        self.run.workbench.scores[-1].passed = False
        self.assertEqual(evaluate(self.base, self.run)['decision'], '暂停')
