# -*- coding: utf-8 -*-
"""卷后对答案：把「我答了什么」和「官方答案」比出错题。

两个数据源：
  1. exam_log.jsonl —— 本卷每题的字母，答题时逐题落盘，最可靠
  2. 答案文件 —— 卷面详情页导出/手抄的「题号 + 正确答案」，或 daan.txt 那种
     「我的答案:正确答案: ABC」行

只在「同一题号」上比，不做文本相似度猜测：题号对不上就报 missing，不硬配。
"""
import json
import os
import re

LETTER_RE = re.compile(r'^[A-H]{1,8}$')
NUM_RE = re.compile(r'^\s*(\d{1,3})\s*[.、)．]\s*(.+?)\s*$')
LOG_POS_RE = re.compile(r'第\s*(\d+)\s*题')


def norm_text(text):
    """与 answer.norm 同口径：去空白与常见标点，用于答案文本比较。"""
    t = re.sub(r'\s+', '', text or '')
    t = t.replace('-', '—').replace('－', '—').replace('~', '—').replace('～', '—')
    t = re.sub(r'[（）()【】\[\]?？。，,、；;：:“”"\'’‘…·～~－—]', '', t)
    return t.replace('＿', '').replace('_', '')


class Grader:
    # ---- 我的答案 ------------------------------------------------------
    def _segments(self, rows):
        """按「第1题 且 前面已答过第2题以上」切卷；返回 [[row,...], ...]。"""
        segs = []
        cur = []
        seen_max = 0
        for r in rows:
            m = LOG_POS_RE.search(r.get('pos') or '')
            num = int(m.group(1)) if m else None
            if num == 1 and seen_max >= 2 and cur:
                segs.append(cur)
                cur = []
                seen_max = 0
            cur.append(r)
            if num is not None:
                seen_max = max(seen_max, num)
        if cur:
            segs.append(cur)
        return segs

    def from_log(self, log_path, total=None, marker=None, paper='last'):
        """marker：按题干找卷；不给 marker 时 paper='last' 取最后一卷。
        段内无题号的记录（UI 树没解析出“第N题”）按唯一空位补号，不猜。"""
        rows = []
        with open(log_path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        segs = self._segments(rows)
        seg = None
        if marker:
            for s in segs:
                if any(marker in (r.get('stem') or '') for r in s):
                    seg = s
                    break
        if seg is None:
            seg = segs[-1] if (segs and paper == 'last') else (segs[0] if segs else [])

        mine = {}
        unnumbered = 0
        for r in seg:
            m = LOG_POS_RE.search(r.get('pos') or '')
            if not m:
                unnumbered += 1
                continue
            num = int(m.group(1))
            if total and num > total:
                continue
            res = r.get('result') or {}
            mine[num] = {
                'stem': r.get('stem') or '',
                'letters': (res.get('letters') or '').strip().upper(),
                'answer_text': res.get('answer') or '',
                'source': res.get('source') or '',
                'score': res.get('score'),
                'options': r.get('options') or [],
            }
        # 唯一空位 + 唯一无号记录 → 补位（实测 Q29 那次 pos 解析为空）
        if unnumbered == 1 and mine:
            holes = [n for n in range(1, max(mine) + 1) if n not in mine]
            if len(holes) == 1:
                target = next((r for r in seg
                               if not LOG_POS_RE.search(r.get('pos') or '')), None)
                if target is not None:
                    res = target.get('result') or {}
                    mine[holes[0]] = {
                        'stem': target.get('stem') or '',
                        'letters': (res.get('letters') or '').strip().upper(),
                        'answer_text': res.get('answer') or '',
                        'source': res.get('source') or '',
                        'score': res.get('score'),
                        'options': target.get('options') or [],
                        'filled_from': 'unnumbered',
                    }
        return mine

    # ---- 官方答案 ------------------------------------------------------
    def from_answer_file(self, path):
        """支持三种行：'12. C'、'12.C 选项文本'、'我的答案:正确答案: ABC'（daan 风格）。"""
        official = {}
        with open(path, encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()
        for i, line in enumerate(lines):
            line = line.strip()
            if not line:
                continue
            if '正确答案' in line:
                # daan.txt：上一行是题号行，本行给字母
                m = re.search(r'正确答案[:：]?\s*([A-H]{1,8})', line)
                if not m:
                    continue
                num = None
                for back in range(i - 1, max(-1, i - 6), -1):
                    mm = NUM_RE.match(lines[back].strip())
                    if mm:
                        num = int(mm.group(1))
                        break
                if num is not None:
                    official[num] = m.group(1)
                continue
            m = NUM_RE.match(line)
            if not m:
                continue
            num, rest = int(m.group(1)), m.group(2).strip()
            token = rest.split()[0].strip('。.')
            if LETTER_RE.match(token.upper()):
                official[num] = token.upper()
        return official

    # ---- 比较 ----------------------------------------------------------
    def compare(self, mine, official):
        wrong, missing, extra = [], [], []
        for num, ans in sorted(official.items()):
            got = mine.get(num)
            if not got:
                missing.append(num)
                continue
            if not got['letters']:
                missing.append(num)
                continue
            if _same(got['letters'], ans):
                continue
            wrong.append({
                'num': num,
                'stem': got['stem'],
                'mine': got['letters'],
                'mine_text': got['answer_text'],
                'official': ans,
                'source': got['source'],
                'options': got.get('options') or [],
            })
        for num in sorted(mine):
            if num not in official:
                extra.append(num)
        return {'wrong': wrong, 'missing': missing, 'extra': extra,
                'checked': len(official), 'mine_total': len(mine)}

    def report(self, result):
        lines = ['核对 %d 题：错 %d，缺记录 %d，多记录 %d'
                 % (result['checked'], len(result['wrong']),
                    len(result['missing']), len(result['extra']))]
        for w in result['wrong']:
            lines.append('  Q%s 我答 %s（%s），正确 %s | %s'
                         % (w['num'], w['mine'], w['mine_text'], w['official'],
                            (w['stem'] or '')[:40]))
        if result['missing']:
            lines.append('  缺记录题号：%s' % ','.join(map(str, result['missing'])))
        return '\n'.join(lines)


def _same(mine_letters, official):
    """官方答案可能是字母（C）或答案文本；字母就直接比集合，文本走字面。"""
    o = (official or '').strip().upper()
    if LETTER_RE.match(o):
        return set(mine_letters.upper()) == set(o)
    return norm_text(mine_letters) == norm_text(o)


def find_log(exam_project_dir):
    path = os.path.join(exam_project_dir, 'exam_log.jsonl')
    return path if os.path.isfile(path) else None
