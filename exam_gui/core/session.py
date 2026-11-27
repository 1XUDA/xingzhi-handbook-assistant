# -*- coding: utf-8 -*-
"""会话存档（B2）：每答完一题落一次 work/session.json，用于崩溃恢复。

为什么写文件而不是存 QSettings：崩溃时 QSettings 可能还没 sync，而且
这份数据要能被人直接打开看（题号、答案都是明文）。
写入走「临时文件 + os.replace」：断电/杀进程最多丢掉最后一题，不会留下
半截 JSON 让下次启动解析失败。
"""
import json
import os
import pathlib
import tempfile
import time


class Session:
    def __init__(self, workdir):
        self.path = os.path.join(workdir, 'session.json')
        self.data = {}

    # ---- 读写 ----------------------------------------------------------
    def exists(self):
        return os.path.isfile(self.path)

    def load(self):
        if not self.exists():
            return None
        try:
            self.data = json.loads(pathlib.Path(self.path).read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            return None
        return self.data

    def _flush(self):
        d = os.path.dirname(self.path) or '.'
        os.makedirs(d, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d, suffix='.tmp')
        os.close(fd)
        pathlib.Path(tmp).write_text(json.dumps(self.data, ensure_ascii=False, indent=1),
                                     encoding='utf-8')
        os.replace(tmp, self.path)

    # ---- 生命周期 ------------------------------------------------------
    def start(self, paper='', total=None):
        self.data = {
            'paper': paper or '',
            'total': total,
            'started_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'updated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'current': 0,
            'answered': {},
            'finished': False,
            'reason': '',
        }
        self._flush()
        return self

    def record(self, num, letters, source, score=None, elapsed=0.0,
               hold=False, stem='', qtype=''):
        if not self.data:
            self.start()
        key = str(num if num is not None else len(self.data.get('answered') or {}) + 1)
        self.data.setdefault('answered', {})[key] = {
            'num': num,
            'letters': letters,
            'source': source,
            'score': score,
            'elapsed': round(float(elapsed or 0), 2),
            'hold': bool(hold),
            'stem': (stem or '')[:80],
            'type': qtype or '',
            'at': time.strftime('%H:%M:%S'),
        }
        if num is not None:
            self.data['current'] = int(num)
        self.data['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        self._flush()

    def finish(self, reason=''):
        if not self.data:
            return
        self.data['finished'] = True
        self.data['reason'] = reason or ''
        self.data['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        self._flush()

    def clear(self):
        self.data = {}
        try:
            os.remove(self.path)
        except OSError:
            pass

    # ---- 恢复提示 ------------------------------------------------------
    def resume_info(self):
        """返回 (下一题题号, 已答题数)，没有可恢复内容时返回 None。"""
        data = self.load()
        if not data or data.get('finished'):
            return None
        answered = data.get('answered') or {}
        if not answered:
            return None
        nums = [v.get('num') for v in answered.values() if v.get('num')]
        nxt = (max(nums) + 1) if nums else (data.get('current') or 1)
        return nxt, len(answered)

    def rows(self):
        """把存档里的 answer 记录还原成历史表行。"""
        data = self.load() or {}
        out = []
        for v in (data.get('answered') or {}).values():
            out.append({
                'num': v.get('num'), 'type': v.get('type'), 'letters': v.get('letters'),
                'source': v.get('source'), 'score': v.get('score'),
                'elapsed': v.get('elapsed'), 'hold': v.get('hold'),
                'stem': v.get('stem'),
            })
        out.sort(key=lambda r: (r.get('num') or 0))
        return out
