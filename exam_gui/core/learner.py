# -*- coding: utf-8 -*-
"""错题回写：把错题喂给 AI 总结成题库条目，再写回 bank/overrides。

写回顺序（任何一步失败都不动原文件）：
  1. 备份 bank.json / overrides.json / overrides_build.json → *.bak_<时间戳>
  2. 原子替换（先写同目录临时文件再 os.replace）
  3. 跑 extract/export_bank.py 重新导出 CSV
  4. 跑 extract/build_overrides.py 合并 override
  5. CSV 再备份一份 .bakN（N 递增）

dry_run=True 只算不写，用于界面预览。
target_dir 可指向沙箱目录，测试时不碰真题库。
"""
import difflib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

from .grader import norm_text

PROMPT = (
    '你是错题分析员。下面是一道答错的题，请给出：\n'
    '1) 正确答案对应的选项文本（必须逐字取自给定选项之一或多个，用 | 分隔）\n'
    '2) 一句话依据（30 字以内，说明条款或判断理由）\n'
    '只输出 JSON：{"answer":"选项文本1|选项文本2","reason":"..."}\n'
    '不要输出其它内容。'
)


class Learner:
    def __init__(self, deepseek=None, exam_dir=None, log=None, norm_fn=None):
        self.ai = deepseek
        self.dir = exam_dir or '.'
        self.log = log or (lambda *_a, **_k: None)
        # 必须用题库同一套归一化（answer.norm），否则写进去的键和库里差几个字，
        # 匹配永远命中不了，还会造出重复条目
        self.norm = norm_fn or norm_text

    # ---- AI 总结 -------------------------------------------------------
    def summarize(self, wrong, options_by_num=None, on_token=None, cancel=None):
        """wrong: [{'num','stem','mine','official',...}] → [{'num','answer','reason'}]"""
        out = []
        options_by_num = options_by_num or {}
        for item in wrong:
            prompt = self._prompt(item, options_by_num.get(item['num']) or [])
            if self.ai is None or not getattr(self.ai, 'ready', lambda: False)():
                out.append({'num': item['num'], 'answer': item.get('official') or '',
                            'reason': 'AI 不可用，按官方答案回写'})
                continue
            try:
                text = self.ai.stream_chat(
                    [{'role': 'system', 'content': PROMPT},
                     {'role': 'user', 'content': prompt}],
                    on_token=on_token, cancel=cancel)
                obj = _json_of(text)
                answer = (obj or {}).get('answer') or item.get('official') or ''
                reason = (obj or {}).get('reason') or ''
                out.append({'num': item['num'], 'answer': answer, 'reason': reason})
            except Exception as e:                 # noqa: BLE001
                self.log('AI 总结 Q%s 失败：%s' % (item['num'], e))
                out.append({'num': item['num'], 'answer': item.get('official') or '',
                            'reason': 'AI 失败，按官方答案回写'})
        return out

    def _prompt(self, item, options):
        lines = ['题干：%s' % (item.get('stem') or ''),
                 '我的答案：%s' % (item.get('mine') or ''),
                 '正确答案：%s' % (item.get('official') or '')]
        if options:
            lines.append('选项：')
            for i, o in enumerate(options):
                lines.append('  %s. %s' % (chr(65 + i), o))
        return '\n'.join(lines)

    # ---- 构造条目 ------------------------------------------------------
    def build_entries(self, wrong, summaries, options_by_num=None):
        options_by_num = options_by_num or {}
        by_num = {s['num']: s for s in summaries}
        entries = []
        for w in wrong:
            s = by_num.get(w['num']) or {}
            answer = (s.get('answer') or '').strip()
            opts = options_by_num.get(w['num']) or w.get('options') or []
            # 题库是按选项文本匹配的，只写字母等于往库里塞垃圾；能映射就映射
            if answer and all(ch in 'ABCDEFGH' for ch in answer) and opts:
                mapped = [opts[ord(ch) - 65] for ch in answer if 0 <= ord(ch) - 65 < len(opts)]
                if mapped:
                    answer = '|'.join(mapped)
                else:
                    continue
            if not answer:
                continue
            entries.append({
                'num': w['num'],
                'stem': w.get('stem') or '',
                'key': self.norm(w.get('stem') or ''),
                'answer': answer,
                'note': (s.get('reason') or '')[:120],
                'opts': options_by_num.get(w['num']) or [],
            })
        return [e for e in entries if e['key']]

    # ---- 写回 ----------------------------------------------------------
    @staticmethod
    def canonical_key(bank, key, merge_threshold=0.98, warn_threshold=0.90):
        """键归并策略：

        >=0.98 认为同一题（标点/空格差异），直接并到已有键，避免重复条目。
        0.90-0.98 只告警不合并 —— “十佳寝室”和“特色寝室”这类措辞相近但答案是
        两道不同的题，自动合并会把答案串掉。这种情况交给人工确认。
        """
        if key in bank:
            return key, 1.0
        best, best_r = key, 0.0
        for k in bank:
            if abs(len(k) - len(key)) > 12:
                continue
            r = difflib.SequenceMatcher(None, key, k).ratio()
            if r > best_r:
                best, best_r = k, r
        if best_r >= merge_threshold:
            return best, best_r
        return key, best_r   # 调用方按 warn_threshold 判断是否报“疑似重复”

    def write_back(self, entries, dry_run=True, target_dir=None):
        base = target_dir or self.dir
        out_dir = os.path.join(base, 'out')
        bank_path = os.path.join(out_dir, 'bank.json')
        ovr_path = os.path.join(out_dir, 'overrides_build.json')
        ovr2_path = os.path.join(base, 'overrides.json')
        report = {'dry_run': dry_run, 'entries': len(entries), 'written': [],
                  'skipped': [], 'steps': []}

        if not entries:
            report['steps'].append('没有可回写条目')
            return report
        if not os.path.isfile(bank_path):
            report['steps'].append('bank.json 不存在：%s' % bank_path)
            return report

        bank = json.loads(pathlib.Path(bank_path).read_text(encoding='utf-8'))
        ovr = json.loads(pathlib.Path(ovr_path).read_text(encoding='utf-8')) \
            if os.path.isfile(ovr_path) else {}

        for e in entries:
            key, sim = self.canonical_key(bank, e['key'])
            old = bank.get(key)
            if 0.90 <= sim < 1.0:
                report.setdefault('suspects', []).append((e['num'], round(sim, 3), key[:30]))
            if sim >= 0.98 and key != e['key']:
                report['steps'].append('Q%s 键并到已有条目（相似 %.3f）' % (e['num'], sim))
            entry = {
                'stem': e['stem'],
                'type': old.get('type') if isinstance(old, dict) else '',
                'answer': e['answer'],
                'opts': e['opts'] or (old.get('opts') if isinstance(old, dict) else []) or [],
                'source': 'ai-review',
            }
            if isinstance(old, dict) and old.get('answer') == e['answer']:
                report['skipped'].append((e['num'], '题库已一致'))
                continue
            bank[key] = entry
            ovr[key] = {'answer': e['answer'], 'note': e['note'] or '错题回写'}
            report['written'].append((e['num'], key[:24], e['answer']))

        if dry_run:
            report['steps'].append('dry-run：不落盘')
            return report

        stamp = time.strftime('%Y%m%d_%H%M%S')
        for path in (bank_path, ovr_path, ovr2_path):
            if os.path.isfile(path):
                shutil.copy2(path, path + '.bak_' + stamp)
        report['steps'].append('已备份三份 JSON（%s）' % stamp)

        _atomic_json(bank_path, bank)
        _atomic_json(ovr_path, ovr)
        if os.path.isfile(ovr2_path):
            ovr2 = json.loads(pathlib.Path(ovr2_path).read_text(encoding='utf-8'))
            for e in entries:
                ovr2[e['key']] = {'answer': e['answer'],
                                  'note': e['note'] or '错题回写'}
            _atomic_json(ovr2_path, ovr2)
        report['steps'].append('已原子写入 bank / overrides')

        scripts = () if getattr(sys, 'frozen', False) else ('export_bank.py', 'build_overrides.py')
        for script in scripts:
            path = os.path.join(base, script)
            if not os.path.isfile(path):
                report['steps'].append('%s 不存在，跳过' % script)
                continue
            try:
                r = subprocess.run([os.sys.executable, '-I', script], cwd=base,
                                   capture_output=True, timeout=120)
                tail = (r.stdout or b'').decode('utf-8', 'replace').strip().splitlines()
                report['steps'].append('%s → rc=%d %s'
                                       % (script, r.returncode, tail[-1] if tail else ''))
            except Exception as e:                 # noqa: BLE001
                report['steps'].append('%s 失败：%s' % (script, e))

        csv_path = os.path.join(base, '题库_合并版.csv')
        if os.path.isfile(csv_path):
            n = 1
            while os.path.exists(csv_path + ('.bak%d' % n)):
                n += 1
            shutil.copy2(csv_path, csv_path + ('.bak%d' % n))
            report['steps'].append('CSV 备份 → .bak%d' % n)
        return report


def _atomic_json(path, data):
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, suffix='.tmp')
    os.close(fd)
    pathlib.Path(tmp).write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                 encoding='utf-8')
    os.replace(tmp, path)


def _json_of(text):
    start = (text or '').find('{')
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except json.JSONDecodeError:
                    return None
    return None
