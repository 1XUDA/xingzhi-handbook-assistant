# -*- coding: utf-8 -*-
r"""答题链路离线 dry check：不连手机，用假桥接器跑真 AnswerRunner。

用法：
  python tools\dry_run.py

验的四条硬约束（对应 README 的 1-4 条）：
  1. 只会点选项 + 旧版约定坐标的「下一题」，永远不出现第二个翻页坐标（交卷/下一步）
  2. 题库未命中且 AI 不可用时暂停等人，不自动跳过
  3. 翻页后题号必须 +1，短暂等待后仍不前进就停
  4. 末题只 STOP，不点下一题

真机链路（连手机、停在考试页）另需人工按 README 跑一遍；本脚本只保证
控制流在给定决策下不会走歪。
"""
import json
import os
import pathlib
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
APP = os.path.dirname(HERE)
if APP not in sys.path:
    sys.path.insert(0, APP)

from PySide6.QtCore import QCoreApplication

from core.runner import AnswerRunner
from core.session import Session

NEXT_XY = {'x': 794, 'y': 2576}


class FakeBridge:
    """按脚本回放题目；tap_next 决定下一题是否真的翻页。"""

    def __init__(self, script, advance=True):
        self.script = script
        self.advance = advance
        self.i = 0
        self.last_q = None
        self.tap_calls = []       # [(letters, 坐标列表)]
        self.next_calls = []

    def _cur(self):
        return self.script[min(self.i, len(self.script) - 1)]

    def decide(self, do_tap=False, pre_nodes=None):
        q = self._cur()
        self.last_q = q
        return {'hold': False,
                'result': {'ok': True, 'letters': q['answer'], 'source': 'bank',
                           'score': 0.97, 'option_score': 1.0, 'answer': q['stem'][:8]}}

    def tap_letters(self, letters, q=None):
        q = q or self.last_q or {}
        by = {o['letter']: o for o in q.get('options') or []}
        hit, coords = [], []
        for l in letters:
            o = by.get(l)
            if o:
                coords.append((o['x'], o['y']))
                hit.append(l)
        self.tap_calls.append((letters, coords))
        return hit

    def tap_next(self, x=794, y=2576):
        self.next_calls.append((x, y))
        if self.advance:
            self.i += 1

    def dump(self):
        return []

    def parse(self, nodes):
        return {'pos': self._cur()['pos']}


def make_script(n=3, total=None):
    total = total or n
    out = []
    for i in range(1, n + 1):
        out.append({
            'pos': '第%d题 共%d题' % (i, total),
            'type': '单选', 'stem': '第 %d 道测试题的题干' % i,
            'answer': 'ABC'[i % 3],
            'options': [{'letter': 'A', 'x': 300, 'y': 900 + i * 10, 'text': '选项一'},
                        {'letter': 'B', 'x': 300, 'y': 1000 + i * 10, 'text': '选项二'},
                        {'letter': 'C', 'x': 300, 'y': 1100 + i * 10, 'text': '选项三'}],
        })
    return out


def run_case(name, script, advance=True, limit=10, solver=None, tag='case'):
    session = Session(os.path.join(APP, 'work', 'dry', tag))
    session.clear()
    bridge = FakeBridge(script, advance=advance)
    cfg = {'next_button': NEXT_XY, 'page_flip_wait_s': 0.01, 'tap_interval_s': 0.0,
           'page_flip_retry_s': 0.01}
    runner = AnswerRunner(bridge, solver, cfg, limit=limit, session=session)
    rows, logs, finished = [], [], {}
    runner.answered.connect(lambda r: rows.append(r))
    runner.log.connect(lambda s: logs.append(s))
    runner.paused.connect(lambda s: logs.append('PAUSED: %s' % s))
    runner.finished_all.connect(lambda d: finished.update(d))
    runner.run()                    # 直接同步跑，不起线程，结果可断言

    print('--- %s ---' % name)
    for line in logs[:8]:
        print('   %s' % line)
    print('   作答%d 题，题号 %s，翻页 %d 次，结果 %s'
          % (len(rows), [r['num'] for r in rows], len(bridge.next_calls),
             finished.get('reason')))
    return bridge, rows, finished, session


def main():
    app = QCoreApplication(sys.argv[:1])       # noqa: F841 - QThread 需要事件基础设施
    ok = True
    cfg = json.loads(pathlib.Path(os.path.join(APP, 'config.json')).read_text(encoding='utf-8'))
    cfg.setdefault('answer', {}).setdefault('next_button', {'x': 794, 'y': 2576})
    want_next = tuple(cfg['answer']['next_button'].values())

    # --- 1. 正常连续 3 题（脚本给 6 题，limit=3，答满 3 题就收尾） ---
    bridge, rows, fin, session = run_case('连续 3 题', make_script(6, total=10),
                                          limit=3, tag='seq')
    if [r['num'] for r in rows] != [1, 2, 3]:
        print('FAIL 题号未按要求递增：%s' % [r['num'] for r in rows])
        ok = False
    if any(p != want_next for p in bridge.next_calls):
        print('FAIL 出现了非约定坐标的翻页点击：%s' % bridge.next_calls)
        ok = False
    # 每次点击都落在选项坐标上（x=300），不存在点到底栏的可能
    bad = [c for _l, coords in bridge.tap_calls for c in coords if c[0] != 300]
    if bad:
        print('FAIL 选项点击坐标异常：%s' % bad)
        ok = False

    # --- 2. 翻页后题号始终不变 → 等待后停止，不能重复点击 ---
    bridge2, rows2, fin2, _ = run_case('题号不前进', make_script(3, total=5),
                                       advance=False, tag='noflip')
    if len(rows2) != 1 or fin2.get('reason') != '题号未前进':
        print('FAIL 题号未变化时应停止，实际作答 %d 题，原因 %s'
              % (len(rows2), fin2.get('reason')))
        ok = False
    if len(bridge2.next_calls) != 1:
        print('FAIL 等待期间重复点击下一题')
        ok = False

    class DelayedBridge(FakeBridge):
        def __init__(self, script):
            super().__init__(script, advance=False)
            self.reads = 0
        def dump(self):
            self.reads += 1
            if self.reads == 3:
                self.i += 1
            return []

    delayed = DelayedBridge(make_script(2, total=2))
    delayed_runner = AnswerRunner(delayed, None, {'next_button': NEXT_XY,
                                   'page_flip_wait_s': 0.01,
                                   'page_flip_retry_s': 0.01}, limit=2)
    delayed_result, delayed_rows = {}, []
    delayed_runner.finished_all.connect(lambda d: delayed_result.update(d))
    delayed_runner.answered.connect(lambda d: delayed_rows.append(d))
    delayed_runner.run()
    print('--- 延迟翻页 ---')
    print('   dump %d 次，作答 %d 题，翻页 %d 次，结果 %s'
          % (delayed.reads, len(delayed_rows), len(delayed.next_calls),
             delayed_result.get('reason')))
    if (delayed.reads != 3 or len(delayed_rows) != 2
            or len(delayed.next_calls) != 1 or delayed_result.get('reason') != '末题'):
        print('FAIL 延迟翻页校验')
        ok = False

    class JumpBridge(FakeBridge):
        def tap_next(self, x=794, y=2576):
            self.next_calls.append((x, y))
            self.i += 2

    jumped = JumpBridge(make_script(4, total=5))
    jump_runner = AnswerRunner(jumped, None, {'next_button': NEXT_XY,
                               'page_flip_wait_s': 0.01,
                               'page_flip_retry_s': 0.01}, limit=4)
    jump_result, jump_rows = {}, []
    jump_runner.finished_all.connect(lambda d: jump_result.update(d))
    jump_runner.answered.connect(lambda d: jump_rows.append(d))
    jump_runner.run()
    print('--- 题号跳跃 ---')
    print('   作答 %d 题，翻页 %d 次，结果 %s'
          % (len(jump_rows), len(jumped.next_calls), jump_result.get('reason')))
    if len(jump_rows) != 1 or len(jumped.next_calls) != 1 or jump_result.get('reason') != '题号未前进':
        print('FAIL 题号跳跃时没有停止')
        ok = False

    # --- 3. 末题只 STOP，不点下一题 ---
    bridge3, rows3, fin3, _ = run_case('末题', make_script(2, total=2), tag='lastq')
    # 第 1 题后翻页 1 次；第 2 题是末题，只 STOP，不再翻页
    if len(bridge3.next_calls) != 1:
        print('FAIL 末题后仍点了下一题：翻页 %d 次 %s'
              % (len(bridge3.next_calls), bridge3.next_calls))
        ok = False
    if fin3.get('reason') != '末题':
        print('FAIL 末题应 STOP，实际原因 %s' % fin3.get('reason'))
        ok = False

    # --- 4. 未命中 + AI 不可用 → 暂停等人，不瞎选 ---
    class HoldBridge(FakeBridge):
        def decide(self, do_tap=False, pre_nodes=None):
            self.last_q = self._cur()
            return {'hold': '题库未命中', 'result': {'ok': False}}

    class StubSolver:
        """模拟「AI 未配置」：available() 为假，runner 必须停下来等人。"""
        def available(self):
            return False

    script = make_script(2, total=5)
    bridge4 = HoldBridge(script)
    sess4 = Session(os.path.join(APP, 'work', 'dry', 'hold'))
    sess4.clear()
    r4 = AnswerRunner(bridge4, StubSolver(), {'next_button': NEXT_XY,
                                              'page_flip_wait_s': 0.01},
                      limit=5, session=sess4)
    got = {'rows': 0, 'paused': []}
    r4.answered.connect(lambda _r: got.__setitem__('rows', got['rows'] + 1))
    r4.paused.connect(lambda s: got['paused'].append(s))
    r4.hold_timeout = True

    # 暂停会一直阻塞等用户点「继续」，这里在另一个线程里 stop() 它
    import threading
    threading.Timer(0.4, r4.stop).start()
    r4.run()
    print('--- HOLD 且 AI 不可用 ---')
    print('   作答 %d 题，暂停提示 %s' % (got['rows'], got['paused'][:1]))
    if got['rows'] != 0 or not got['paused']:
        print('FAIL HOLD 且无 AI 时应暂停且不点任何选项')
        ok = False

    # --- 5. 会话文件与崩溃恢复 ---
    if session.resume_info() is not None or len(bridge.next_calls) != 3:
        print('FAIL 旧版达到题数上限后应正常结束：%s' % (session.resume_info(),))
        ok = False
    session2 = Session(os.path.join(APP, 'work', 'dry', 'noflip'))
    info = session2.resume_info()
    print('--- 恢复提示 ---')
    print('   未完成会话 → %s（(下一题, 已答题数)）' % (info,))
    if info != (2, 1):
        print('FAIL 恢复提示应为 (2, 1)，实际 %s' % (info,))
        ok = False
    if len(session2.rows()) != 1:
        print('FAIL 恢复时应能还原 1 条历史行')
        ok = False

    data = json.loads(pathlib.Path(session.path).read_text(encoding='utf-8'))
    answered = data.get('answered') or {}
    print('--- session.json ---')
    print('   记录 %d 题：%s' % (len(answered),
                                ', '.join('Q%s:%s' % (v['num'], v['letters'])
                                          for v in answered.values())))
    if len(answered) != 3:
        print('FAIL 会话应记录 3 题，实际 %d' % len(answered))
        ok = False

    print('DRY RUN %s' % ('PASS' if ok else 'FAIL'))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
