# -*- coding: utf-8 -*-
"""把 extract/ 里现有的答题核心挂进 GUI。

原则：**不复制 exam.py 的解析与匹配逻辑**，直接 import 它的函数。
线上跑过一整卷 100 分的就是那份代码，重写只会引入新的漏认分支。

坐标来源：`answer_current()` 只回文本，不回坐标。这里用「探针」包一层
parse_question / ocr_read，把它们最后一次返回的题目（含每个选项的 x/y）
记下来，决策完成后按字母取坐标点击。这样既不重复实现，也拿得到落点。
"""
import importlib.util
import os
import sys
import time
import threading
from collections import Counter

from . import a11y


def pick_variant(engine, bank, stem, options, overrides=None):
    """从同题干候选中选择能完整映射答案分句的版本。"""
    stem_n = engine.norm(stem)
    options_n = [engine.norm(o) for o in options]
    cands = [b for b in bank if b.get('key') == stem_n]
    ov = (overrides or {}).get(stem_n)
    if ov and ov.get('answer'):
        cands.append({'key': stem_n, 'stem': stem, 'answer': ov['answer'],
                      'opts': [], 'source': 'override', 'type': ''})
    if len(cands) < 2:
        return None
    best = None
    for b in cands:
        need = len([p for p in (b.get('answer') or '').split('|') if p])
        letters, sc = engine.pick_options(b['answer'], options_n)
        if not letters or len(letters) != need or sc < 0.95:
            continue
        rank = sc + (0.005 if b.get('source') == 'override' else 0.0)
        if best is None or rank > best[0]:
            best = (rank, letters, b)
    return (best[1], best[2]) if best else None


class EngineBridge:
    def __init__(self, exam_project_dir, serial, log=None):
        self.dir = exam_project_dir
        self.serial = serial
        self.log = log or (lambda *_a, **_k: None)
        self._exam = None
        self._engine = None
        self._bank = None
        self._ovr = None
        self.last_q = None
        self._installed = False
        self._a11y_ts = 0.0
        self._last_note = None
        self._ocr_warmed = False
        self._ocr_lock = threading.RLock()

    # ---- 加载 ----------------------------------------------------------
    def load(self):
        path = os.path.join(self.dir, 'exam.py')
        if not os.path.isfile(path):
            raise RuntimeError('exam.py 不存在：%s' % path)
        spec = importlib.util.spec_from_file_location('exam_core', path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        # 设备序列号走 exam 的模块级常量（它自己的 adb() 也读这个）
        os.environ['ANDROID_SERIAL'] = self.serial
        mod.SERIAL = self.serial
        self._exam = mod
        self._engine = mod.load_engine()
        self._bank = self._engine.load_bank()
        self._ovr = self._engine.load_overrides()
        self._install_spies()
        self.log('引擎就绪：题库 %d 条，override %d 条'
                 % (len(self._bank), len(self._ovr)))
        return self

    def _install_spies(self):
        """包一层解析函数，记下最后一次解析出的题目（含选项坐标）。

        顺带做两件事，都在这一层做、不碰 extract/ 的任何一行：
          · dump_ui 拿不到正文（学习通整页在 WebView 里）时，先试 --compressed，
            拿到更全的树就用它；
          · OCR 兜底失败时把真实原因写进日志 —— exam.py 里那个 `except: pass`
            会把「rapidocr 没装/没打进包」吞成静默 HOLD，界面上只看得到
            「题干 0 字，AI 无法判断」，根本查不到根因。
        """
        if self._installed:
            return
        exam = self._exam
        orig_parse = exam.parse_question
        orig_ocr = exam.ocr_read
        orig_dump = exam.dump_ui
        orig_adb = exam.adb
        bridge = self

        def adb_spy(*args, **kwargs):
            # Windows adb pull 无法可靠创建中文路径；二进制数据交给 Python 写入。
            if (len(args) == 3 and args[0] == 'pull'
                    and args[1] == exam.SCR and args[2] == exam.DUMP):
                result = orig_adb('exec-out', 'cat', args[1], **kwargs)
                if result.returncode != 0 or not result.stdout:
                    detail = (result.stderr or b'').decode('utf-8', 'replace').strip()
                    raise RuntimeError('读取手机无障碍数据失败：%s' % (detail or '数据为空'))
                with open(args[2], 'wb') as target:
                    target.write(result.stdout)
                return result
            result = orig_adb(*args, **kwargs)
            if len(args) >= 3 and args[:3] == ('shell', 'uiautomator', 'dump'):
                output = (result.stdout or b'') + (result.stderr or b'')
                if result.returncode != 0 or b'ERROR:' in output.upper():
                    raise RuntimeError('手机生成无障碍数据失败：%s' %
                                       output.decode('utf-8', 'replace').strip())
            return result

        original_load_ocr = exam._load_ocr

        def load_ocr_spy():
            with bridge._ocr_lock:
                a11y._preload_ocr()
                return original_load_ocr()

        def parse_spy(nodes):
            q = orig_parse(nodes)
            bridge.last_q = q
            return q

        def dump_spy(*a, **k):
            nodes = orig_dump(*a, **k)
            return bridge._a11y_boost(nodes)

        def ocr_spy(ui_q=None):
            q = bridge._ocr_read(ui_q, orig_ocr)
            bridge.last_q = q
            return q

        exam._load_ocr = load_ocr_spy
        exam.adb = adb_spy
        exam.parse_question = parse_spy
        exam.ocr_read = ocr_spy
        exam.dump_ui = dump_spy
        self._installed = True

    # ---- 读屏增强 ------------------------------------------------------
    def _a11y_boost(self, nodes):
        """dump 里没有题目正文时补一次 --compressed，仍没有就留给 OCR。"""
        try:
            got = a11y.body_len(nodes)
            if got >= 8:
                return nodes
            now = time.time()
            if now - self._a11y_ts < 5.0:      # 同一题会被重试 4 次，别每次都多抓一屏
                return nodes
            self._a11y_ts = now
            better = a11y.dump_compressed(self._exam)
            if a11y.body_len(better) > got:
                self.log('无障碍：--compressed 多拿到正文 %d 字' % a11y.body_len(better))
                return better
            self._note('无障碍树里没有题目正文（学习通 WebView），改用截图 OCR')
        except Exception as e:                 # noqa: BLE001
            self.log('无障碍增强失败：%s' % e)
        return nodes

    def _ocr_read(self, ui_q, orig):
        """先用「一次整页 OCR + 卡片几何」的快速路径，不行再退回原实现。

        原实现 exam.ocr_read -> ocr_exam.row_options 是逐行裁切再各跑一次 OCR，
        多选长题实测 9s；整页只跑一次 + 纯几何定行约 6s。两条都失败才算失败，
        这时必须把异常写出来，否则用户只看到「题干 0 字」。
        """
        err = None
        if not self._ocr_warmed:
            self._ocr_warmed = True
            # 首次要建 onnx session（打包版从临时目录读 16MB 模型），实测 20-30s；
            # 之后每题只花 5-7s。先说一声，免得看着像卡死。
            self.log('首次读题：加载 OCR 模型（约 20 秒，之后每题 5-7 秒）')
        try:
            with self._ocr_lock:
                q = a11y.read_ocr(self._exam, ui_q)
            if q and q.get('stem') and len(q.get('options') or []) >= 2:
                return q
            err = '快速 OCR 只拿到题干 %d 字 / 选项 %d 项' % (
                len(q.get('stem') or '') if q else 0,
                len((q or {}).get('options') or []))
        except Exception as e:                 # noqa: BLE001
            err = '%s: %s' % (type(e).__name__, e)
        try:
            with self._ocr_lock:
                return orig(ui_q)
        except Exception as e:                 # noqa: BLE001
            self.log('OCR 兜底不可用（%s）｜快速路径：%s' % (e, err or '-'))
            self._note('这道题只能 HOLD：装 rapidocr_onnxruntime 或用带 OCR 的包')
            return {'pos': (ui_q or {}).get('pos') or '',
                    'type': (ui_q or {}).get('type') or '',
                    'stem': '', 'options': []}

    def _note(self, msg):
        """同一条提示只写一次，避免一卷 85 题把日志刷满。"""
        if msg == self._last_note:
            return
        self._last_note = msg
        self.log(msg)

    # ---- 属性 ----------------------------------------------------------
    @property
    def exam(self):
        return self._exam

    @property
    def engine(self):
        return self._engine

    @property
    def bank(self):
        return self._bank

    @property
    def overrides(self):
        return self._ovr

    # ---- 决策 ----------------------------------------------------------
    def decide(self, do_tap=False, pre_nodes=None):
        """原引擎返回 HOLD 时，再按屏幕选项尝试同题干的其它版本。"""
        # 先只读取题面，避免原引擎在版本核对前点击旧答案。
        res = self._exam.answer_current(self._engine, self._bank, self._ovr,
                                        do_tap=False, pre_nodes=pre_nodes)
        q = self.last_q or {}
        stem = self._engine.norm(q.get('stem') or '')
        options = [o.get('text') or '' for o in q.get('options') or []]
        option_set = Counter(self._engine.norm(o) for o in options)
        exact = [b for b in self._bank
                 if b.get('source') == 'verified_20261128'
                 and b.get('key') == stem
                 and b.get('opts')
                 and Counter(self._engine.norm(o) for o in b['opts']) == option_set]
        if exact:
            answers = {tuple(sorted(self._engine.norm(part) for part in entry['answer'].split('|')))
                       for entry in exact}
            if len(answers) != 1:
                res['hold'] = '同一选项集存在不同答案，需要人工核对'
                return res
            chosen = exact[0]
            overrides = dict(self._ovr)
            overrides[stem] = {'answer': chosen['answer'], 'note': '按完整选项集核验'}
            result = self._engine.handle({'stem': q['stem'], 'options': options},
                                         self._bank, overrides)
            if (not result.get('ok') or not result.get('complete', False)
                    or result.get('option_score', 0) < 0.95):
                res['hold'] = '该选项集的答案无法完整匹配，需要人工核对'
                return res
            res['result'] = result
            res['result']['source'] = chosen['source']
            res.pop('hold', None)
        elif res.get('hold'):
            fixed = self._variant_fix(res)
            if fixed is not None:
                res['result'] = fixed
                res['result']['variant'] = True
                res.pop('hold', None)
                self.log('同题干多版本：按屏幕选项改用答案 %s' % fixed['letters'])

        if do_tap and not res.get('hold') and res.get('result', {}).get('ok'):
            hit = self.tap_letters(res['result']['letters'], q)
            res['tapped'] = ''.join(hit)
        return res

    def _variant_fix(self, res):
        """同题干多版本时，选出与屏幕上这组选项完全配套的那一条。"""
        q = self.last_q or {}
        stem = q.get('stem') or res.get('stem') or ''
        options = [o.get('text') or '' for o in q.get('options') or []]
        if not stem or len(options) < 2:
            return None
        pick = pick_variant(self._engine, self._bank, stem, options, self._ovr)
        if not pick:
            return None
        letters, entry = pick
        # 走 override 的 direct 分支：score 记 1.0，不再受题干相似度影响
        ovr = dict(self._ovr)
        ovr[self._engine.norm(stem)] = {'answer': entry['answer'],
                                        'note': 'variant'}
        out = self._engine.handle({'stem': stem, 'options': options},
                                  self._bank, ovr)
        if not out.get('ok') or not out.get('complete', True):
            return None
        if out.get('letters') != letters:
            return None
        return out

    def prewarm_ocr(self):
        """提前建立与答题线程共享的 OCR 实例。"""
        started = time.perf_counter()
        with self._ocr_lock:
            a11y._preload_ocr()
            self._exam._load_ocr().engine()
            self._ocr_warmed = True
        self.log('OCR 预热完成，耗时 %.2f 秒' % (time.perf_counter() - started))

    def tap_letters(self, letters, q=None):
        """按字母点选项，默认使用最后一次解析的坐标。"""
        q = q or self.last_q or {}
        by_letter = {o['letter']: o for o in q.get('options') or []}
        hit = [letter for letter in letters if letter in by_letter]
        if not hit:
            return []
        commands = ['input tap %d %d' % (int(by_letter[letter]['x']), int(by_letter[letter]['y']))
                    for letter in hit]
        # exam.py 的原有实现同样用一个 shell 串联多选，减少 Windows 进程启动次数。
        result = self._exam.adb('shell', ';'.join(commands))
        if result.returncode != 0:
            raise RuntimeError('ADB 点选失败，可能已部分执行，请检查手机后继续')
        return hit

    def tap_next(self, x=794, y=2576):
        self._exam.adb('shell', 'input', 'tap', str(x), str(y))

    def dump(self):
        return self._exam.dump_ui()

    def parse(self, nodes):
        return self._exam.parse_question(nodes)

    def pos_of(self, nodes):
        q = self._exam.parse_question(nodes)
        return q.get('pos') or '', q

    def screen_size(self):
        try:
            out = self._exam.adb('shell', 'wm size').stdout.decode('utf-8', 'replace')
        except Exception:                          # noqa: BLE001
            return 1240, 2772
        import re
        m = re.search(r'(\d+)\s*x\s*(\d+)', out)
        return (int(m.group(1)), int(m.group(2))) if m else (1240, 2772)


def add_exam_paths(exam_project_dir):
    """OCR 模块依赖 /extract/out 下的相对路径，把工作目录钉死在 extract。"""
    if exam_project_dir not in sys.path:
        sys.path.insert(0, exam_project_dir)
