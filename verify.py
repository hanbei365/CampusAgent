"""仅复测讲座冲突、预算筛选和会话上下文。使用演示数据和隔离的临时文件。"""
import json
import os
import queue
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True


def check(ok, why):
    if not ok:
        raise AssertionError(why)


def run():
    with tempfile.TemporaryDirectory() as work:
        for suffix in ('DB', 'HISTORY', 'SESSIONS', 'SETTINGS'):
            os.environ['CAMPUS_' + suffix] = str(Path(work) / (suffix + '.json'))
        for name, base in {'TIMETABLE':'schedule_from_timetable', 'ACTIVITIES':'activities',
                           'CANTEEN_MENU':'canteen_menu', 'FACILITIES':'campus_facilities'}.items():
            os.environ['CAMPUS_' + name] = str(ROOT / (base + '.json'))
        import app
        import gui
        import test_context_memory

        def invoke(name, **params):
            data = json.loads(app.Agent()._invoke(name, params))
            check("error" not in data, data.get("error"))
            return data

        date = '2026-12-07'
        day = invoke('query_schedule', date=date)
        conflicts = invoke('check_conflicts', date=date, period='afternoon')['conflicts']
        check(day['count'] == 3 and len(conflicts) == 1, 'Expected 3 classes, 1 clash')
        row = conflicts[0]
        check((row['activity_id'], row['schedule_id'], row['minutes']) ==
              ('TEST-001', 'COURSE-002', 60), 'Unexpected overlap')
        print('[lecture] TEST-001 / COURSE-002,', row['overlap'], row['minutes'], 'min')

        def dishes(budget):
            result = invoke('query_canteens', taste='清淡', max_price=budget)
            return {(c['canteen'], d['name'], d['price']) for c in result['canteens']
                    for d in c['matching_dishes']}

        small, large = dishes(15), dishes(20)
        expected = {('第一餐厅','葱油拌面',12),('第三餐厅','番茄鸡蛋面',13),('第四餐厅','皮蛋瘦肉粥',11)}
        extra = {('第一餐厅','香菇滑鸡饭',17),('第三餐厅','猪肉白菜水饺',16),('第四餐厅','白切鸡饭',18),
                 ('第三餐厅','葱香排骨汤面',17),('第一餐厅','土豆烧牛肉饭',19)}
        check(small == expected and large == expected | extra, 'Menu differs from the demo')
        print(f'[menu] 15 CNY: {len(small)}, 20 CNY: {len(large)}, added: {len(large-small)}')
        for name, dish, price in sorted(large, key=lambda v: v[2]):
            print(' ', name, dish, price)

        requests = []

        def record(model, messages, tools=None, options=None, stream=False):
            requests.append(deepcopy(messages))
            yield {'message': {'role':'assistant', 'content':'已记录午餐要求。'}}

        def ask(prompt, history):
            context = SimpleNamespace(events=queue.Queue(), max_turns=4)
            with patch.object(gui.agent_app, 'MockBackend', return_value=record):
                gui.ChatApp._worker(context, prompt, 'record', True, None, None, None,
                                    False, history, 0)
            return next(ev[-1] for ev in context.events.queue if ev[0]=='history')

        initial = '午餐预算15元，喜欢清淡。'
        history = ask(initial, [])
        follow_up = '如果我把预算提高到20元呢？'
        for earlier in ([], history):
            ask(follow_up, earlier)
            payload = [(m['role'], m['content']) for m in requests[-1] if m['role'] != 'system']
            prior = [('user', initial), ('assistant', '已记录午餐要求。')] if earlier else []
            check(payload == prior + [('user', follow_up)], 'Wrong context in request')
            print(f'[history={bool(earlier)}] {len(payload)} non-system message(s)', payload)

        tests = unittest.defaultTestLoader.loadTestsFromModule(test_context_memory)
        report = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(tests)
        check(report.testsRun == 5 and report.wasSuccessful() and not report.skipped, 'Context tests failed')


if __name__ == '__main__':
    run()
