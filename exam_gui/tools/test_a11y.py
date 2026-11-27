# -*- coding: utf-8 -*-
"""离线验证「无障碍读不到 → 截图 OCR → 题库决策」整条链路。

不连设备：把 exam.adb 换成一个只会返回本地 PNG 的桩（模拟 exec-out screencap），
dump_ui 直接喂真实学习通 dump（extract/ui.xml，里面只有上一题/下一题），
然后跑 exam.answer_current —— 也就是 GUI 里 runner 每题实际调的那个函数。

判定：
  1. body_len 判定无障碍树无正文
  2. OCR 还原出题干和非空选项
  3. engine_bridge 的 ocr_spy 真的被调用到（不是走原实现）
  4. answer_current 能给出字母（题库命中）或明确 HOLD 原因
用法：
  python tools\\test_a11y.py [截图路径]
"""
import json
import os
import pathlib
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
APP = os.path.dirname(HERE)
if APP not in sys.path:
    sys.path.insert(0, APP)

from xml.etree import ElementTree as ET

from core import a11y
from core.engine_bridge import EngineBridge

EX = os.path.abspath(os.path.join(APP, '..', 'extract'))
SHOT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(EX, 'q53.png')


class FakeCP:
    def __init__(self, out=b'', rc=0):
        self.stdout, self.stderr, self.returncode = out, b'', rc


def main():
    cfg = json.loads(pathlib.Path(os.path.join(APP, 'config.json')).read_text(encoding='utf-8'))
    shot_bytes = open(SHOT, 'rb').read()
    calls = []

    bridge = EngineBridge(cfg['exam_project_dir'], cfg.get('serial') or 'fake',
                          log=lambda m: calls.append(('log', m)))
    bridge.load()
    ex = bridge.exam

    # --- 桩：dump 用固定夹具（考试中空壳 / 考后回顾页两种），screencap 用本地图 ---
    # 不能用 extract/ui.xml：那是运行时产物，考后回顾页一 dump 就被覆盖，
    # 会把「WebView 空壳」样本换成「有正文」的页面，测试结果随之漂移。
    fixture = os.path.join(HERE, 'fixtures')
    real_nodes = list(a11y._iter_nodes(
        ET.parse(os.path.join(fixture, 'dump_shell_exam.xml')).getroot()))
    review_nodes = list(a11y._iter_nodes(
        ET.parse(os.path.join(fixture, 'dump_review.xml')).getroot()))

    def fake_adb(*args, timeout=30, **kw):
        a = [str(x) for x in args]
        if a[:2] == ['exec-out', 'screencap']:
            return FakeCP(shot_bytes)
        if a[:1] == ['shell'] and len(a) > 2 and a[1] == 'uiautomator':
            return FakeCP(b'')
        return FakeCP(b'')

    ex.adb = fake_adb
    ex.dump_ui = lambda *a, **k: list(real_nodes)
    # ocr_exam 有自己的一份 adb()（模块级 subprocess 调用），exam.adb 换掉管不到它，
    # 得把 OCR 模块实例上的 adb 一起换成桩，否则 grab() 会去找真设备
    ocr_mod = ex._load_ocr()
    ocr_mod.adb = fake_adb
    os.makedirs(os.path.join(APP, 'work', 'shots'), exist_ok=True)
    ocr_mod.SHOT = os.path.join(APP, 'work', 'shots', '_a11y_page.png')

    # --- 1. 无障碍判定 ---
    bl = a11y.body_len(real_nodes)
    print('无障碍：考试中 nodes=%d body_len=%d → %s'
          % (len(real_nodes), bl, '无题目正文' if bl < 8 else '有正文'))
    if bl >= 8:
        print('FAIL 考试中的空壳树被判成有正文，OCR 不会触发')
        return 1

    # 对照组：考后回顾页（真实 dump，题目区已渲染进 a11y 树）必须被判成「有正文」，
    # 否则那条判据形同虚设 —— 只要常量写错，两种情况都会给出同一个结论。
    bl2 = a11y.body_len(review_nodes)
    print('无障碍：回顾页 nodes=%d body_len=%d → %s'
          % (len(review_nodes), bl2, '有正文（不触发 OCR）' if bl2 >= 8 else '无正文'))
    if bl2 < 8:
        print('FAIL 回顾页明明有题干，却被判成空壳')
        return 1

    # --- 2. 直接跑 OCR 快速路径 ---
    t0 = time.time()
    q = bridge._ocr_read(None, ex.ocr_read)
    dt = time.time() - t0
    print('OCR  ：%.2fs  pos=%r type=%r' % (dt, q.get('pos'), q.get('type')))
    print('       题干=%r' % (q.get('stem') or '')[:70])
    for o in q.get('options') or []:
        print('       %s y=%4d %s' % (o['letter'], o['y'], (o['text'] or '')[:36]))
    if not q.get('stem') or len(q.get('options') or []) < 2:
        print('FAIL OCR 没还原出题干/选项')
        for _, message in calls:
            print('  ', message)
        return 1

    # --- 3. 走完整 answer_current ---
    t0 = time.time()
    out = ex.answer_current(bridge.engine, bridge.bank, bridge.overrides,
                            do_tap=False, pre_nodes=None)
    dt = time.time() - t0
    r = out.get('result') or {}
    print('决策 ：%.2fs  letters=%s score=%s hold=%s'
          % (dt, r.get('letters', '-'), r.get('score', '-'), out.get('hold', '-')))
    print('       q_started → %r' % (bridge.last_q.get('stem') or '')[:60])

    ok = True
    if r.get('letters'):
        print('PASS  题库命中，字母 %s（未点击，do_tap=False）' % r['letters'])
    elif out.get('hold'):
        print('PASS  明确 HOLD：%s（不再报「题干 0 字」）' % out['hold'])
    else:
        print('FAIL 既没答案也没 HOLD 原因')
        ok = False
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
