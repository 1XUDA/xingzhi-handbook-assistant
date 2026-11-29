# -*- coding: utf-8 -*-
"""答题主循环：读题、决策、点击、翻页并核对题号。"""
import re
import threading
import time

from PySide6.QtCore import QThread, Signal

from .deepseek import AIError


class AnswerRunner(QThread):
    q_started = Signal(dict)
    decided = Signal(dict)
    tapped = Signal(dict)
    held = Signal(dict)
    answered = Signal(dict)
    ai_token = Signal(str)
    ai_step = Signal(str)
    paused = Signal(str)
    log = Signal(str)
    finished_all = Signal(dict)

    def __init__(self, bridge, solver, cfg=None, limit=200, parent=None,
                 session=None, start_num=None, paper=''):
        super().__init__(parent)
        self.bridge = bridge
        self.solver = solver
        self.cfg = dict(cfg or {})
        self.limit = int(limit)
        self.next_xy = self.cfg.get('next_button') or {'x': 794, 'y': 2576}
        self.flip_wait = float(self.cfg.get('page_flip_wait_s') or 1.2)
        self.session = session
        self.start_num = start_num
        self.paper = paper
        self._stop = False
        self._pause_req = threading.Event()
        self._resume_evt = threading.Event()
        self._resumed = False

    def stop(self):
        self._stop = True
        self._resume_evt.set()

    def request_pause(self):
        self._pause_req.set()

    def resume(self):
        self._resumed = True
        self._pause_req.clear()
        self._resume_evt.set()

    def _cancelled(self):
        return self._stop or self._pause_req.is_set()

    def _wait_resume(self, reason):
        self.paused.emit(reason)
        while not self._stop:
            if self._resume_evt.wait(0.3):
                self._resume_evt.clear()
                if self._stop:
                    return False
                if self._resumed:
                    self._resumed = False
                    return True
        return False

    @staticmethod
    def _pos_num(pos):
        m = re.search(r'第\s*(\d+)\s*题', pos or '')
        t = re.search(r'共\s*(\d+)\s*题', pos or '')
        return (int(m.group(1)) if m else None,
                int(t.group(1)) if t else None)

    def _ai_decide(self, q):
        opts = [o['text'] if isinstance(o, dict) else str(o) for o in q.get('options') or []]
        payload = {'stem': q.get('stem') or '', 'options': opts, 'type': q.get('type') or '单选'}
        return self.solver.decide(payload, on_token=self.ai_token.emit,
                                  on_step=self.ai_step.emit, cancel=self._cancelled)

    def run(self):
        answered = 0
        holds = 0
        paused = 0
        pre_nodes = None
        reason_end = '完成'
        if self.session is not None and not self.session.exists():
            self.session.start(paper=self.paper, total=None)

        for _ in range(self.limit):
            if self._pause_req.is_set() and not self._stop:
                if not self._wait_resume('已暂停'):
                    break
            if self._stop:
                reason_end = '已停止'
                break
            t_q = time.time()
            try:
                res = self.bridge.decide(do_tap=False, pre_nodes=pre_nodes)
            except Exception as e:
                self.log.emit('读题异常：%s' % e)
                reason_end = '读题异常'
                break
            pre_nodes = None
            q = self.bridge.last_q or {}
            num, total = self._pos_num(q.get('pos') or '')
            if num is not None:
                self.q_started.emit({
                    'num': num, 'total': total, 'type': q.get('type'),
                    'stem': q.get('stem') or '', 'pos': q.get('pos') or '',
                    'options': [o['text'] for o in q.get('options') or []],
                    'bounds': [{'letter': o['letter'], 'x': o['x'], 'y': o['y']}
                               for o in q.get('options') or []],
                })
                if self.start_num and num != self.start_num:
                    self.log.emit('屏幕在第 %s 题，会话记的是第 %s 题，按屏幕继续'
                                  % (num, self.start_num))
                self.start_num = None

            letters = None
            source = ''
            score = option_score = None
            why = ''
            went_hold = False
            if not res.get('hold') and res.get('result', {}).get('ok'):
                letters = res['result'].get('letters') or ''
                source = res['result'].get('source') or 'bank'
                score = res['result'].get('score')
                option_score = res['result'].get('option_score')
                why = res['result'].get('answer') or ''
            else:
                hold_reason = res.get('hold') or 'no decision'
                holds += 1
                went_hold = True
                self.held.emit({'num': num, 'reason': hold_reason,
                                'stem': q.get('stem') or '',
                                'options': [o['text'] for o in q.get('options') or []]})
                self.log.emit('Q%s HOLD：%s → 转 AI' % (num, hold_reason))
                if not self.solver.available():
                    reason_end = 'AI 未配置'
                    if not self._wait_resume('HOLD 且 AI 未配置（设置 DEEPSEEK_API_KEY 后点继续）'):
                        break
                    continue
                try:
                    d = self._ai_decide(q)
                    letters = ''.join(d.letters)
                    source = 'ai'
                    score = d.confidence
                    option_score = 1.0
                    why = d.reason
                except AIError as e:
                    paused += 1
                    self.log.emit('AI 失败：%s' % e)
                    reason_end = 'AI 失败：%s' % e
                    if not self._wait_resume('AI 失败：%s' % e):
                        break
                    continue
                except Exception as e:
                    paused += 1
                    reason_end = 'AI 异常：%s' % e
                    if not self._wait_resume('AI 异常：%s' % e):
                        break
                    continue

            if not letters:
                reason_end = '空答案'
                break
            self.decided.emit({'num': num, 'letters': letters, 'source': source,
                               'score': score, 'option_score': option_score,
                               'reason': why})
            try:
                hit = self.bridge.tap_letters(list(letters), q)
            except Exception as exc:
                reason_end = '点选失败：%s' % exc
                self.log.emit(reason_end)
                break
            self.tapped.emit({'num': num, 'letters': ''.join(hit)})
            answered += 1
            elapsed = time.time() - t_q
            row = {'num': num, 'letters': ''.join(hit), 'source': source,
                   'score': score, 'elapsed': round(elapsed, 2), 'hold': went_hold,
                   'type': q.get('type') or '', 'stem': q.get('stem') or ''}
            if self.session is not None:
                self.session.record(num, row['letters'], source, score, elapsed,
                                    went_hold, q.get('stem') or '', q.get('type') or '')
            self.answered.emit(row)
            time.sleep(float(self.cfg.get('tap_interval_s') or 0.15))

            if num is None or total is None or num < 1 or total < num:
                reason_end = '题号或总题数不明，停止'
                self.log.emit(reason_end)
                break
            if num == total:
                self.log.emit('Q%s 是末题，STOP（不点下一步/交卷）' % num)
                reason_end = '末题'
                break

            self.bridge.tap_next(self.next_xy.get('x', 794), self.next_xy.get('y', 2576))
            time.sleep(self.flip_wait)
            # 手机页面可能晚于点击完成更新；仅重读，不重复点击下一题。
            attempts = max(1, min(20, int(self.cfg.get('page_flip_check_attempts', 12))))
            retry_wait = max(0.0, min(5.0, float(self.cfg.get('page_flip_retry_s', 1.0))))
            verified = False
            new_num = None
            dump_error = None
            for attempt in range(attempts):
                if self._stop:
                    reason_end = '已停止'
                    break
                try:
                    nodes = self.bridge.dump()
                    new_num, new_total = self._pos_num(self.bridge.parse(nodes).get('pos') or '')
                    dump_error = None
                except Exception as e:
                    dump_error = e
                    new_num = None
                if new_num == num + 1:
                    verified = True
                    break
                if new_num is not None and new_num != num:
                    break
                if attempt + 1 < attempts:
                    self.log.emit('等待页面更新：原 Q%s，当前 Q%s，重新校验（%d/%d）'
                                  % (num, new_num, attempt + 1, attempts))
                    end = time.monotonic() + retry_wait
                    while not self._stop and time.monotonic() < end:
                        time.sleep(min(0.1, max(0.0, end - time.monotonic())))
            if self._stop:
                reason_end = '已停止'
                break
            if not verified and dump_error is not None:
                self.log.emit('翻页校验 dump 失败：%s' % dump_error)
                reason_end = '翻页后 dump 失败'
                break
            if not verified:
                self.log.emit('题号未按预期前进（原 Q%s，新 Q%s），停止' % (num, new_num))
                reason_end = '题号未前进'
                break
            pre_nodes = nodes

        if self.session is not None and reason_end in ('完成', '末题'):
            self.session.finish(reason_end)
        self.finished_all.emit({'answered': answered, 'holds': holds,
                                'paused': paused, 'reason': reason_end})
