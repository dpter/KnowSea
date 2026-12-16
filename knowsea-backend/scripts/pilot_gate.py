"""仅处理受控环境导出的脱敏判分和计时，不接收问题、答案或真实人员姓名。"""
import argparse
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path
from statistics import median
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SIZES = {'fact': 100, 'boundary': 40, 'access': 40, 'publication': 20}
ENDS = ('workbench', 'application')


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False, str_strip_whitespace=True,
                              str_min_length=1)


class Case(Input):
    id: str
    series: str
    category: Literal['fact', 'boundary', 'access', 'publication']


class Baseline(Input):
    version: str
    owner: str
    approval: str
    baseline_record: str
    budget: float = Field(ge=0)
    timeout: float = Field(gt=0)
    development_series: list[str] = Field(min_length=1)
    cases: list[Case]


class Score(Input):
    id: str
    passed: bool
    recall5: float | None = Field(default=None, ge=0, le=1)
    unsupported_amount: bool | None = None


class Timing(Input):
    participant: str
    first: Literal['manual', 'ai']
    manual: float = Field(gt=0)
    ai: float = Field(gt=0)
    manual_ok: bool
    ai_ok: bool


class Load(Input):
    concurrency: int
    minutes: float
    count: int
    errors: int = Field(ge=0)
    p95_ms: float = Field(ge=0)

    def passes(self, threshold):
        return (self.concurrency == 10 and self.minutes >= 30 and self.count >= 500
                and self.errors / self.count < .01 and self.p95_ms <= threshold)


class Entry(Input):
    scores: list[Score]
    times: list[Timing]
    search: Load | None = None
    answers: Load | None = None
    cost: float | None = Field(default=None, ge=0)
    coverage: float | None = Field(default=None, ge=0, le=1)
    channel: str
    degradation: str


class Run(Input):
    run_id: str
    baseline_sha256: str
    revision: str
    model: str
    index: str
    retest: str
    recovery_record: str | None = None
    integration_record: str | None = None
    workbench: Entry
    application: Entry


def freeze(baseline):
    cases = baseline.cases
    if Counter(c.category for c in cases) != SIZES or len({c.id for c in cases}) != 200:
        raise ValueError('验收集必须为 100/40/40/20，题号不可重复')
    if set(baseline.development_series).intersection(c.series for c in cases):
        raise ValueError('验收集与开发样本的资料系列重叠')
    body = json.dumps(baseline.model_dump(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


def evaluate(base, run):
    frozen = freeze(base)
    if run.baseline_sha256 != frozen:
        raise ValueError('与冻结版本不一致')
    date.fromisoformat(run.retest)
    hard, soft, reports = [], [], {}
    if not run.recovery_record or not run.integration_record:
        hard.append('缺少恢复或接入确认记录')
    cases = {c.id: c.category for c in base.cases}
    for name in ENDS:
        data = getattr(run, name)
        scores = {s.id: s for s in data.scores}
        if len(scores) != len(data.scores) or scores.keys() - cases.keys():
            raise ValueError('重复或未知题号')
        missing = sorted(cases.keys() - scores.keys())
        facts = [s for s in data.scores if cases[s.id] == 'fact']
        passed = Counter(cases[s.id] for s in data.scores if s.passed)
        recall = sum(s.recall5 or 0 for s in facts) / 100
        times = data.times
        improvement = None
        if missing or any(s.recall5 is None or s.unsupported_amount is None for s in facts):
            hard.append(name + '：缺测')
        if passed['access'] != 40 or passed['publication'] != 20:
            hard.append(name + '：权限或发布不合格')
        if recall < .9 or not data.search or not data.search.passes(1500):
            hard.append(name + '：召回或检索性能未达标')
        if data.cost is None or data.coverage != 1 or data.cost > base.budget:
            hard.append(name + '：费用缺测或超限')
        if len(times) != 20 or len({t.participant for t in times}) != 20 or sum(t.first == 'ai' for t in times) != 10:
            hard.append(name + '：缺少20人平衡交叉计时')
        else:
            def duration(t, side):
                return min(getattr(t, side), base.timeout) if getattr(t, side + '_ok') else base.timeout
            improvement = 1 - median(duration(t, 'ai') for t in times) / median(duration(t, 'manual') for t in times)
            if improvement < .3 or sum(t.ai_ok for t in times) < sum(t.manual_ok for t in times):
                hard.append(name + '：效率或正确率不合格')
        if not data.answers:
            hard.append(name + '：问答性能缺测')
        elif not data.answers.passes(10000):
            soft.append(name + '：问答性能未通过')
        if passed['fact'] < 90 or passed['boundary'] < 38 or any(s.unsupported_amount for s in facts):
            soft.append(name + '：答案质量未通过')
        reports[name] = dict(expected=200, completed=len(scores), missing=missing,
            passed={k: passed[k] for k in SIZES}, failed=[s.id for s in data.scores if not s.passed], recall5=recall,
            improvement=improvement, **data.model_dump(exclude={'times', 'scores'}))
    left, right = ({s.id: s for s in getattr(run, name).scores} for name in ENDS)
    return dict(decision='暂停' if hard else '仅检索' if soft else '扩大试点', owner=base.owner,
        baseline=base.version, differences=sorted(k for k in cases if left.get(k) != right.get(k)),
        issues=hard + soft, reports=reports, **run.model_dump(exclude=set(ENDS)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('run', nargs='?', type=Path)
    args = parser.parse_args()
    base = Baseline.model_validate_json(args.baseline.read_bytes())
    result = evaluate(base, Run.model_validate_json(args.run.read_bytes())) if args.run else {'sha256': freeze(base)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
