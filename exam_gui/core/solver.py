# -*- coding: utf-8 -*-
"""AI 兜底：题库没有的题交给 DeepSeek 判断，带条款检索增强。

输出被约束成一份 JSON（letters / reason / confidence），这样：
  - 字母能直接映射到屏幕选项，映射不上就判失败，不会点歪
  - reason 直接进思考流给人看，不用二次总结
  - confidence 低于阈值就当失败，交回人工（HOLD 语义）

提示词刻意写死「只输出 JSON」并给一个反例，实测不加约束时模型会先写一段
分析再给答案，流式显示好看但解析容易碎。
"""
import json
import re

from .deepseek import AIAuthError, AIError, AIRateLimit, AIUnavailable

SYSTEM = (
    '你是行知学院《学生手册》考试的答题器。用户给你一道题的题干和选项，'
    '你判断正确答案。规则：\n'
    '1. 只看题干与选项文本，不要依赖字母位置（每次考试选项顺序都会打乱）。\n'
    '2. 单选题只给 1 个字母；多选题给 2-4 个字母；判断题 A=对、B=错。\n'
    '3. 只输出一个 JSON 对象，不要 Markdown 代码块，不要解释性前后缀：\n'
    '{"letters":["A"],"reason":"依据条款或判断理由，40 字以内","confidence":0.9}\n'
    '4. confidence 用 0-1，拿不准就给低分，不要编依据。'
)


class Decision:
    def __init__(self, letters, reason='', confidence=0.0, source='ai', clauses=None):
        self.letters = list(letters)
        self.reason = reason
        self.confidence = float(confidence)
        self.source = source
        self.clauses = clauses or []

    def __repr__(self):
        return 'Decision(%s, %.2f, %s)' % (''.join(self.letters), self.confidence, self.source)


class Solver:
    def __init__(self, deepseek, search_index, cfg=None, log=None):
        self.ai = deepseek
        self.search = search_index
        self.cfg = dict(cfg or {})
        self.min_conf = float(self.cfg.get('min_confidence') or 0.3)
        self.use_search = bool(self.cfg.get('use_search', True))
        self.log = log or (lambda *_a, **_k: None)
        self.last_prompt = ''

    def available(self):
        return bool(self.ai and self.ai.ready())

    # ---- 主入口 --------------------------------------------------------
    def decide(self, q, on_token=None, on_step=None, cancel=None):
        """q: {'stem','options':[text...],'type'} → Decision"""
        step = on_step or (lambda *_a, **_k: None)
        if not self.available():
            raise AIUnavailable('未配置 DeepSeek API key')

        opts = list(q.get('options') or [])
        if len(opts) < 2 or not (q.get('stem') or '').strip():
            # 屏幕没读到题干/选项时问 AI 等于让它凭空编答案，直接判失败
            raise AIError('屏幕没读到完整题干/选项（题干 %d 字，选项 %d 项），AI 无法判断'
                          % (len((q.get('stem') or '').strip()), len(opts)))

        clauses = []
        if self.use_search and self.search is not None:
            clauses = self.search.query(q.get('stem') or '', top_k=3)
            if clauses:
                step('检索命中 %d 段条款（最高相似 %.2f）' % (len(clauses), clauses[0][0]))
            else:
                step('检索无命中，仅按常识判断')

        prompt = self._build_prompt(q, clauses)
        self.last_prompt = prompt
        step('请求 %s …' % self.ai.model)

        text = self.ai.stream_chat(
            [{'role': 'system', 'content': SYSTEM},
             {'role': 'user', 'content': prompt}],
            on_token=on_token, cancel=cancel, on_status=step)

        obj = _extract_json(text)
        if obj is None:
            raise AIError('返回不是合法 JSON：%s' % text[:120])

        # 模型偶尔把答案放在 answer/choice/selected 里，或写成 "A、C" 这种字符串
        raw = obj.get('letters')
        if raw in (None, '', []):
            for alt in ('answer', 'choice', 'selected', 'options', 'result',
                        'letter', '答案', '选项', '答案字母'):
                if obj.get(alt) not in (None, '', []):
                    raw = obj.get(alt)
                    break
        if isinstance(raw, str):
            raw = re.findall(r'[A-Ha-h]', raw)          # "A、C" / "AC" / "A, C"
        elif isinstance(raw, (list, tuple)):
            expanded = []
            for x in raw:
                s = str(x).strip().upper()
                expanded.extend(re.findall(r'[A-H]', s) if len(s) > 1 else [s])
            raw = expanded
        else:
            raw = []

        letters = []
        for x in raw:
            s = str(x).strip().upper()
            if re.fullmatch(r'[A-H]', s) and s not in letters:
                letters.append(s)
        conf = float(obj.get('confidence') or 0)
        reason = str(obj.get('reason') or '')[:200]
        valid = {chr(65 + i) for i in range(len(opts))}

        if not letters:
            raise AIError('AI 没给出字母（原文：%s）' % text.replace('\n', ' ')[:120])
        bad = [l for l in letters if l not in valid]
        if bad:
            raise AIError('字母 %s 不在屏幕选项范围 A-%s 内'
                          % (','.join(bad), chr(64 + len(opts))))
        if conf < self.min_conf:
            raise AIError('置信度 %.2f 低于阈值 %.2f' % (conf, self.min_conf))

        step('判定 %s（confidence %.2f）' % (''.join(letters), conf))
        return Decision(letters, reason, conf, 'ai', clauses)

    # ---- 提示词 --------------------------------------------------------
    def _build_prompt(self, q, clauses):
        lines = ['题型：%s' % (q.get('type') or '单选'), '题干：%s' % (q.get('stem') or '')]
        opts = q.get('options') or []
        lines.append('选项：')
        for i, text in enumerate(opts):
            lines.append('  %s. %s' % (chr(65 + i), text))
        if clauses:
            lines.append('')
            lines.append('可能相关的原文片段（仅供参考，可能不相关）：')
            for i, (score, text) in enumerate(clauses, 1):
                lines.append('  [%d] %s' % (i, text[:200]))
        lines.append('')
        lines.append('只输出 JSON：{"letters":[...],"reason":"...","confidence":0.0-1.0}')
        return '\n'.join(lines)


def _extract_json(text):
    """模型偶尔会包 ```json ``` 或加一句前言，这里从第一个 { 起做括号配平。"""
    if not text:
        return None
    start = text.find('{')
    while start >= 0:
        depth = 0
        for i in range(start, len(text)):
            ch = text[i]
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find('{', start + 1)
    return None
