"""Look up an exam question against the merged bank and pick the correct option.

Request (stdin, one JSON per line):
  {"stem": "...", "options": ["选项A文本", "选项B文本", ...]}
Response (stdout, one JSON per line):
  {"ok": true, "letters": "C", "answer": "考试严重作弊", "matched": "...", "score": 0.98, "source": "da"}

Matching is on normalised text, never on letters: exam papers shuffle option order.
"""
import difflib
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.realpath(__file__))
BANK = os.path.join(BASE, 'out', 'bank.json')
# 官方答案表：build_overrides.py 以 overrides.json 为底，合并考试详情页的
# 85 条官方答案后生成，键与本文件 norm() 完全对齐
OVERRIDES = os.path.join(BASE, 'out', 'overrides_build.json')


def load_overrides():
    if not os.path.isfile(OVERRIDES):
        return {}
    with open(OVERRIDES, encoding='utf-8') as f:
        raw = json.load(f)
    # 键统一重新归一化：norm 规则改动后，磁盘上的旧键仍然能命中
    return {norm(k): v for k, v in raw.items()}


def norm(text):
    t = re.sub(r'\s+', '', text or '')
    # 数字区间里的连字符/波浪线/全角破折号是同一个意思（6-12 / 6—12 / 6～12），
    # 统一后再随标点一起丢掉，两边才对得上
    t = t.replace('-', '—').replace('－', '—').replace('~', '—').replace('～', '—')
    t = re.sub(r'[（）()【】\[\]?？。，,、；;：:“”"\'’‘…·～~－—]', '', t)
    t = t.replace('＿', '').replace('_', '')
    # 同一份制度文件里"分院"和"学院"混用（旧称/新称），考试题干按新称写，
    # 题库里还是旧称，不统一就永远差一个字
    return t.replace('分院', '学院')


def load_bank():
    with open(BANK, encoding='utf-8') as f:
        raw = json.load(f)
    out = []
    for k, v in raw.items():
        # 用当前 norm 重算键，与查询侧保持同一套规则
        out.append({'key': norm(v['stem']) if v.get('stem') else k,
                    'stem': v['stem'], 'type': v['type'],
                    'answer': v['answer'], 'opts': v['opts'], 'source': v['source']})
    return out


def best_stem(stem_n, bank, topn=5):
    """Return (item, score, runners_up). Runners-up let the caller tell a
    truncated-but-unique match from a genuinely ambiguous one."""
    exact = [b for b in bank if b['key'] == stem_n]
    if exact:
        return exact[0], 1.0, []
    # 短题干（<8字）直接模糊匹配风险高，要求更高阈值
    threshold = 0.9 if len(stem_n) < 8 else 0.78
    scored = []
    for b in bank:
        r = difflib.SequenceMatcher(None, stem_n, b['key']).ratio()
        if r >= threshold:
            scored.append((r, b))
    if not scored:
        return None, 0.0, []
    scored.sort(key=lambda x: -x[0])
    return scored[0][1], scored[0][0], [b for _, b in scored[1:topn]]


JUDGE_ALIAS = {'对': '正确', '错': '错误', '是': '正确', '否': '错误',
               'T': '正确', 'F': '错误', 'TRUE': '正确', 'FALSE': '错误'}


def canon_option(text):
    t = JUDGE_ALIAS.get(text, text)
    return t


def sim(p, opt):
    """Score one answer part against one option; 1.0 means same option."""
    if p == opt:
        return 1.0
    # 制度原文写“分院”，新称谓写“二级学院”，而 norm() 只把“分院”折成“学院”，
    # 于是“学院”对不上“二级学院”。只在两侧去掉“二级”后完全相等时才等价，
    # 这样同题里同时出现“学院”“二级学院”两个选项时，精确命中仍然优先。
    if p.replace('二级学院', '学院') == opt.replace('二级学院', '学院'):
        return 0.97
    # 包含关系只在长度接近时才算（防止“警告”命中“严重警告”、
    # “考试作弊”命中“考试严重作弊”）
    if p in opt or opt in p:
        short, long_ = sorted((len(p), len(opt)))
        if long_ and short / long_ >= 0.8:
            return 0.95
    return difflib.SequenceMatcher(None, p, opt).ratio()


def pick_options(answer_n, options_n):
    """Pick one best option per answer part. Returns (letters, min_score)."""
    # 答案文本来自题库/override，标点原样保留；选项已 normalize 过，
    # 这里必须把答案也归一化，否则 "6—12" 对 "6-12" 会白白丢掉分
    parts = [norm(p) for p in answer_n.split('|') if p]
    options_n = [canon_option(o) for o in options_n]
    if not parts:
        return '', 0.0
    chosen, scores = set(), []
    for p in parts:
        p = canon_option(p)
        best_i, best_s = -1, 0.0
        for i, opt in enumerate(options_n):
            # 已选中的选项不再参与比较：答案写“学院|分院”这种同一制度的
            # 新旧两种称谓时，两个 part 归一化后完全相同，去重会让第二个空
            # 落空，整题少选一个（实测 Q51 只选了 A，正确答案 AC）
            if i in chosen:
                continue
            s = sim(p, opt)
            if s > best_s:
                best_s, best_i = s, i
        if best_i >= 0 and best_s >= 0.85:
            chosen.add(best_i)
            scores.append(best_s)
    # 组合型单选题：答案是几个并列词（“合格|优秀”），选项却是组合
    # （“优秀，合格”）。此时没有任何单 part 能命中，改成看哪个选项含全部 part。
    if not chosen and len(parts) >= 2:
        hits = [i for i, opt in enumerate(options_n)
                if all(p and p in opt for p in parts)]
        if len(hits) == 1:
            return chr(ord('A') + hits[0]), 0.95
    letters = ''.join(chr(ord('A') + i) for i in sorted(chosen))
    return letters, (min(scores) if scores else 0.0)


def handle(req, bank, overrides=None):
    stem = req.get('stem', '')
    # 页面水印会粘在题干尾部（"唐欣笛L00216"/"202637680216"），OCR 读到后
    # 把相似度从 1.0 拉低到 0.89，双门限直接拒答（实测 Q84）。名字2-4字+可选
    # 字母+5位以上数字、或9位以上纯数字结尾，按水印剥掉再匹配。
    stem = re.sub(r'(?:[\u4e00-\u9fa5]{2,4}[A-Za-z]?\d{5,}|\d{9,})$', '', stem.strip()).strip()
    options = req.get('options') or []
    stem_n = norm(stem)
    options_n = [norm(o) for o in options]
    if not stem_n:
        return {'ok': False, 'error': 'empty stem'}
    # 人工修正按键直接命中，不依赖题库里是否存在这道题
    direct = (overrides or {}).get(stem_n)
    if direct:
        b = {'key': stem_n, 'stem': stem, 'type': '', 'answer': direct['answer'],
             'opts': [], 'source': 'override'}
        score, alts = 1.0, []
    else:
        b, score, alts = best_stem(stem_n, bank)
        if not b:
            return {'ok': False, 'error': 'no match', 'stem': stem, 'score': 0}
    # 题库条目上的人工修正优先于任何来源
    ov = (overrides or {}).get(b['key'])
    if ov:
        b = dict(b)
        b['answer'] = ov['answer']
        b['source'] = 'override'
    letters, opt_score = pick_options(b['answer'], options_n)
    if not letters:
        return {'ok': False, 'error': 'answer text not in provided options',
                'matched': b['stem'], 'answer': b['answer'], 'score': round(score, 3),
                'source': b['source'], 'type': b['type']}
    need = len([p for p in b['answer'].split('|') if p])
    # 题库里同一道题常有多个版本（题干差一个字、答案一个写“二甲”一个写“二级甲等”）。
    # 只要近重复候选的答案与本条一致或高度相近，就说明指向唯一。
    mine = norm(b['answer'])
    alt_same = False
    for x in alts:
        if difflib.SequenceMatcher(None, b['key'], x['key']).ratio() < 0.9:
            continue
        other = norm(x['answer'])
        if other == mine or difflib.SequenceMatcher(None, mine, other).ratio() >= 0.6:
            alt_same = True
            break
    return {'ok': True, 'letters': letters, 'answer': b['answer'], 'matched': b['stem'],
            'score': round(score, 3), 'option_score': round(opt_score, 3),
            'source': b['source'], 'type': b['type'],
            'alt_same': alt_same,
            'complete': len(letters) == need}


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    bank = load_bank()
    ov = load_overrides()
    if len(sys.argv) > 1 and sys.argv[1] == '--stdin':
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            req = json.loads(line)
            sys.stdout.write(json.dumps(handle(req, bank, ov), ensure_ascii=False) + '\n')
            sys.stdout.flush()
        return
    # 单次调用：answer.py "题干" "A选项" "B选项" ...
    stem = sys.argv[1]
    options = sys.argv[2:]
    sys.stdout.write(json.dumps(handle({'stem': stem, 'options': options}, bank, ov), ensure_ascii=False) + '\n')


if __name__ == '__main__':
    main()
