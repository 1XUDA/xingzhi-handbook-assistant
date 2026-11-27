# -*- coding: utf-8 -*-
"""条款检索：从 out/*.txt 里给 AI 找同主题的原文片段。

为什么自己写：语料只有 3MB、三类题库导出文件，上向量库或 embedding 的成本
远高于收益。做法是「拼成一个大字符串 + 5 字针快速定位 + 行级计分」，
一次查询在毫秒级，且不引入任何依赖。

只做召回，不做判断：命中的片段原样塞进 prompt，答案由模型给。
"""
import bisect
import os
import re


class SearchIndex:
    def __init__(self, files, min_len=12, max_lines=200000):
        self.files = [f for f in files if os.path.isfile(f)]
        self.min_len = min_len
        self.max_lines = max_lines
        self.blob = ''
        self.lines = []
        self.offsets = []
        self._loaded = False

    def load(self):
        if self._loaded:
            return self
        chunks = []
        pos = 0
        total = 0
        for path in self.files:
            try:
                with open(path, encoding='utf-8', errors='replace') as f:
                    text = f.read()
            except OSError:
                continue
            for line in text.splitlines():
                line = line.strip()
                if len(line) < self.min_len:
                    continue
                if total >= self.max_lines:
                    break
                self.lines.append(line)
                self.offsets.append(pos)
                chunks.append(line)
                pos += len(line) + 1
                total += 1
        self.blob = '\n'.join(chunks)
        self._loaded = True
        return self

    def query(self, stem, top_k=3):
        """返回 [(score, line)]，按命中针数降序。"""
        if not self._loaded or not self.blob:
            return []
        q = re.sub(r'\s+', '', stem or '')
        if len(q) < 8:
            return []
        needles = {q[i:i + 5] for i in range(0, len(q) - 4, 3)}
        if not needles:
            return []
        hits = {}
        for needle in needles:
            start = 0
            while True:
                idx = self.blob.find(needle, start)
                if idx < 0:
                    break
                li = bisect.bisect_right(self.offsets, idx) - 1
                if 0 <= li < len(self.lines):
                    hits[li] = hits.get(li, 0) + 1
                start = idx + 1
                if len(hits) > 4000:
                    break
        ranked = sorted(hits.items(), key=lambda kv: -kv[1])[:top_k * 4]
        out = []
        for li, n in ranked:
            score = n / len(needles)
            out.append((round(score, 3), self.lines[li]))
        # 同一段原文在多个文件里重复，按前 40 字去重
        seen = set()
        uniq = []
        for score, line in out:
            key = re.sub(r'\s+', '', line)[:40]
            if key in seen:
                continue
            seen.add(key)
            uniq.append((score, line))
            if len(uniq) >= top_k:
                break
        return uniq
