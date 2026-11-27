"""Drive the 学习通 exam screen over ADB: read question -> look up -> tap -> next.

Usage:
  python -I exam.py status      # print current question and planned taps, no action
  python -I exam.py run [N]     # answer up to N questions (default 1), then stop
Stops without tapping on any low-confidence question.
"""
import importlib.util
import difflib
import json
import os
import re
import subprocess
import sys
import time
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.realpath(__file__))
DUMP = os.path.join(HERE, 'ui.xml')
LOG = os.path.join(HERE, 'exam_log.jsonl')
SCR = '/sdcard/ui.xml'          # passed to adb with MSYS path conversion disabled
SERIAL = os.environ.get('ANDROID_SERIAL', '')  # 多设备必须指定，本机还挂着模拟器
BOUNDS_RE = re.compile(r'\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]')
ADB_ENV = dict(os.environ, MSYS_NO_PATHCONV='1')


def adb(*args, timeout=30):
    # uiautomator 偶发卡住（页面重绘/WebView 忙），重试两次再放弃
    last = None
    for attempt in range(3):
        try:
            return subprocess.run(['adb', '-s', SERIAL, *args], capture_output=True,
                                  timeout=timeout, env=ADB_ENV)
        except subprocess.TimeoutExpired as e:
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise last


def dump_ui():
    # WebView 子树会整块从无障碍树里掉出去（实测只剩原生壳的 41 个节点）。
    # 一次小幅拖拽触发重绘即可挂回；往返等距拖拽，长题滚动位置净变化为 0。
    adb('shell', 'input', 'swipe', '620', '1700', '620', '1625', '120')
    adb('shell', 'input', 'swipe', '620', '1625', '620', '1700', '120')
    time.sleep(0.3)
    adb('shell', 'uiautomator', 'dump', SCR)
    adb('pull', SCR, DUMP)
    with open(DUMP, 'rb') as f:
        data = f.read()
    if b'<!DOCTYPE' in data[:4096].upper() or b'<!ENTITY' in data[:4096].upper():
        raise RuntimeError('refused: DTD/ENTITY in dump')
    root = ET.fromstring(data)
    nodes = []
    for n in root.iter('node'):
        m = BOUNDS_RE.match(n.get('bounds') or '')
        if not m:
            continue
        l, t, r, b = map(int, m.groups())
        nodes.append({
            'text': (n.get('text') or '').strip(),
            'desc': (n.get('content-desc') or '').strip(),
            'cls': (n.get('class') or '').split('.')[-1],
            'clickable': n.get('clickable') == 'true',
            'bounds': [l, t, r, b],
            'x': (l + r) // 2, 'y': (t + b) // 2,
        })
    return nodes


def _near_any(text, option_texts, th=0.85):
    """题干候选与某个选项文本几乎相同 → 这是漏认的选项行，不是题干。"""
    tn = re.sub(r'\s+', '', text or '')
    return any(t and difflib.SequenceMatcher(
        None, tn, re.sub(r'\s+', '', t)).ratio() >= th for t in option_texts if t)


def parse_question(nodes):
    texts = [n for n in nodes if n['text']]
    header = next((n['text'] for n in texts if re.search(r'(单选题|多选题|判断题)\s*[（(]\s*共', n['text'])), '')
    pos = next((n['text'] for n in texts if n['text'].startswith('当前第')), '')
    qtype = '单选'
    if '多选题' in header:
        qtype = '多选'
    elif '判断题' in header:
        qtype = '判断'

    # 选项行改用整行宽的 View 容器定位：WebView 漏渲染时字母和文本节点会一起
    # 消失（实测 Q3 的 D 行只剩容器），容器边界却一直在树里，行数和行坐标稳。
    conts = [n for n in nodes if n['cls'] == 'View'
             and n['bounds'][2] - n['bounds'][0] > 1000
             and 120 <= n['bounds'][3] - n['bounds'][1] <= 260
             and n['bounds'][1] > 780]
    conts.sort(key=lambda n: n['bounds'][1])
    opts = []
    for k, c in enumerate(conts):
        inside = [t for t in texts
                  if t['bounds'][1] >= c['bounds'][1] - 5 and t['bounds'][3] <= c['bounds'][3] + 5
                  and t['bounds'][0] < 1150]
        inside.sort(key=lambda t: (round(t['bounds'][1] / 40), t['bounds'][0]))
        # 同一段文案有时被渲染成两层（整行容器 + 行内文本），两个节点文本相同、
        # 边界重叠；直接 join 会拼出 "22"，答案 "2" 就落不到任何选项（实测 Q27）。
        # 文本相同且位置重叠的只保留第一个，内容一样，留哪个都不影响结果。
        ded = []
        for t in inside:
            if any(k['text'] == t['text']
                   and k['bounds'][0] < t['bounds'][2] and t['bounds'][0] < k['bounds'][2]
                   and k['bounds'][1] < t['bounds'][3] and t['bounds'][1] < k['bounds'][3]
                   for k in ded):
                continue
            ded.append(t)
        inside = ded
        letter = next((t['text'] for t in inside if re.fullmatch(r'[A-H]', t['text'])), '')
        rest = ''.join(t['text'] for t in inside if not re.fullmatch(r'[A-H]', t['text']))
        opts.append({'letter': letter or chr(65 + k), 'text': rest.strip(),
                     'x': 620, 'y': (c['bounds'][1] + c['bounds'][3]) // 2,
                     'top': c['bounds'][1]})
    if len(opts) < 2:
        # 兜底：老版页面没有整行容器，只能按单字符字母节点还原
        letters = [n for n in texts if re.fullmatch(r'[A-H]', n['text'])]
        letters.sort(key=lambda n: n['bounds'][1])
        opts = []
        for ln in letters:
            cand = [t for t in texts if t is not ln and t['bounds'][0] > ln['bounds'][0] + 10
                    and (abs(t['bounds'][1] - ln['bounds'][1]) < 40
                         or t['bounds'][1] <= ln['y'] <= t['bounds'][3])]
            cand.sort(key=lambda t: (abs(t['bounds'][1] - ln['bounds'][1]), t['bounds'][0]))
            opts.append({'letter': ln['text'], 'text': cand[0]['text'] if cand else '',
                         'x': 620, 'y': ln['y'], 'top': ln['bounds'][1]})
    if not opts:
        judged = [n for n in texts if n['text'] in ('正确', '错误', '对', '错')]
        if len(judged) >= 2:
            judged.sort(key=lambda n: n['bounds'][1])
            opts = [{'letter': 'AB'[i], 'text': n['text'], 'x': n['x'], 'y': n['y'],
                     'top': n['bounds'][1]} for i, n in enumerate(judged[:2])]
            qtype = qtype or '判断'

    # 题干：排除选项行、头部、按钮后的最长文本
    opt_texts = {o['text'] for o in opts}
    # 长选项（3-4 行）在 UI 树里会作为独立大文本块存在。若第一张选项容器没被
    # 识别出来，first_top 落到 B 行，A 项整段就成了"最长题干"（实测 Q53：
    # 题干被换成 A 项原文，按库键查成另一道判断题，HOLD）。
    skip = {'标记', '上一题', '下一题', '答题卡', '提交', '保存'}
    first_top = min((o['top'] for o in opts), default=10 ** 9)
    pool = [t for t in texts
            if t['text'] not in opt_texts and t['text'] not in skip
            and not _near_any(t['text'], opt_texts)
            and not re.fullmatch(r'.+\s*\(\d{8,}\)', t['text'])   # 顶栏“姓名 (学号)”
            and not t['text'].startswith('当前第')
            and not re.search(r'(单选题|多选题|判断题)\s*[（(]\s*共', t['text'])
            and not re.fullmatch(r'(单选题|多选题|判断题).*', t['text'])
            and not re.fullmatch(r'[A-H]', t['text'])
            and not re.fullmatch(r'\d+[.、]?', t['text'])
            and not t['text'].startswith('（') and not t['text'].endswith('分）')
            and t['bounds'][1] > 420          # 跳过顶栏区域
            and t['y'] < first_top]
    stem = max(pool, key=lambda t: len(t['text']))['text'] if pool else ''
    return {'pos': pos, 'header': header, 'type': qtype, 'stem': stem, 'options': opts}


def load_engine():
    spec = importlib.util.spec_from_file_location('ansmod', os.path.join(HERE, 'answer.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ocr_mod = None


def _load_ocr():
    global _ocr_mod
    if _ocr_mod is None:
        spec = importlib.util.spec_from_file_location('ocrfallback', os.path.join(HERE, 'ocr_exam.py'))
        _ocr_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_ocr_mod)
    return _ocr_mod


def ocr_read(ui_q=None):
    """Screenshot + per-card OCR, for when the WebView drops option rows.

    uiautomator periodically returns only part of the option list (whole row
    missing, not just its text). Card geometry from the screenshot still gives
    the real row count, so multi-select keeps every letter.

    多选补行只需要行数与 y 坐标；题干/题号 UI 树里有且不是漏认的选项行时，
    跳过整屏 OCR（boxes() 是这套流程里最贵的一步，实测多选每题因此多花 2-4s）。
    """
    o = _load_ocr()
    o.grab()
    rows = o.row_options(o.SHOT)
    for r in rows:
        if not r['text']:
            r['text'] = o.reocr_row(r['y'])
    if ui_q and ui_q.get('stem') and len(rows) >= 2 and not _near_any(
            ui_q['stem'], [r['text'] for r in rows if r['text']]):
        return {'pos': ui_q.get('pos') or '', 'type': ui_q.get('type') or '多选',
                'stem': ui_q['stem'], 'options': rows}
    bs = o.boxes(o.SHOT)
    q = o.parse(bs, rows)
    for x in q['options']:
        if not x['text']:
            x['text'] = o.reocr_row(x['y'])
    return q


def card_count():
    """只数截图里的选项卡片行数，不做文字识别（比 OCR 便宜一个数量级）。"""
    o = _load_ocr()
    o.grab()
    return len(o.card_bands(o.SHOT))


def find_button(nodes, label, fallback=True):
    for n in nodes:
        if n['desc'] == label or (n['clickable'] and n['text'] == label):
            return n
    for n in nodes:
        if n['text'] == label:
            return n
    # WebView 偶尔整棵子树都不挂回无障碍树（实测 Q36 只剩选项节点），
    # 底栏按钮是固定位置，节点缺失时按 1080x2400 的固定坐标兜底；
    # 点歪了后面“题号是否变化”的检查会立刻停下，不会连点。
    # 最后一题按钮会变成“下一步”，此时不许兜底——瞎点会走到交卷流程。
    if not fallback:
        return None
    if label == '下一题':
        return {'x': 794, 'y': 2595, 'text': label}
    if label == '上一题':
        return {'x': 197, 'y': 2595, 'text': label}
    return None


def scroll_needed(q):
    for o in q['options']:
        if o['top'] < 300 or o['top'] > 2300:
            return True
    return False


def answer_current(engine, bank, overrides, do_tap, pre_nodes=None):
    """取屏 -> 解析 -> 匹配。切题后 WebView 要 1-2 秒才把子树挂回无障碍树，
    而且换行渲染时经常整行（字母 + 文本）一起丢；字母丢了就取不到该行坐标，
    重取一屏的代价远低于按插值点歪，所以答案字母不在屏上就重来。

    pre_nodes: 上一题翻页校验时已经 dump 过的那屏，直接复用，省一次 dump_ui。
    """
    q, res, hold = {}, None, 'parse failed'
    force_ocr = False
    first = True
    for attempt in range(4):
        nodes = pre_nodes if (first and pre_nodes is not None) else None
        first = False
        q = {} if force_ocr else parse_question(nodes if nodes is not None else dump_ui())
        # 多选不再无条件走整屏 OCR：先只数截图里的卡片行数（不做文字识别），
        # UI 树行数一致且文本齐全就直接用树。少行/空文本才做逐行 OCR。
        # 整行掉落仍会被行数比对抓到（实测 Q60 少了 C 行），误判风险不变。
        need_ocr = force_ocr or not q['stem'] or len(q['options']) < 2
        if not need_ocr and q.get('type') == '多选':
            # 默认先数卡片行数（几何比对，不做文字识别）；要恢复“多选强制 OCR”
            # 的旧行为，设 EXAM_FORCE_OCR_MULTI=1 即可，别的逻辑不动
            if os.environ.get('EXAM_FORCE_OCR_MULTI') == '1':
                need_ocr = True
            else:
                try:
                    n_cards = card_count()
                    need_ocr = (n_cards != len(q['options'])
                                or not all(o['text'] for o in q['options']))
                except Exception:
                    need_ocr = True
        if need_ocr:
            try:
                oq = ocr_read(q if q.get('stem') else None)
                if oq.get('stem') and len(oq['options']) >= 2:
                    # 多选走 OCR 只是为了补齐整行选项；题干仍取 UI 树的那份。
                    # OCR 题干常把页面水印读进来（实测 Q55 尾部多出“赵恺厂”），
                    # override 是按键精确命中的，多这几个字就落不到答案。
                    # UI 树干若本身就是漏认的选项行，不能让它覆盖 OCR 的正确题干
                    if q.get('stem') and not _near_any(
                            q['stem'], [o['text'] for o in oq['options']]):
                        oq['stem'] = q['stem']
                    # 行数一致时文本以 UI 树为准：OCR 会把 “1” 认成 “L”（实测 Q56），
                    # 文本一歪，答案分句就落不到该项。OCR 只贡献行数与 y 坐标。
                    ui_opts = q.get('options') or []
                    if len(ui_opts) == len(oq['options']) and all(o['text'] for o in ui_opts):
                        for dst, src in zip(oq['options'], ui_opts):
                            dst['text'] = src['text']
                    q = oq
            except Exception:
                pass
        if not q['stem'] or len(q['options']) < 2:
            hold = 'parse failed'
            time.sleep(1.0)
            continue
        by_letter = {o['letter']: o for o in q['options']}
        res = engine.handle({'stem': q['stem'],
                             'options': [o['text'] for o in q['options']]}, bank, overrides)
        # 行文本漏渲染时，用题库里该题的选项集合做差集：屏幕上少了哪项，
        # 那个空行就是哪项。只在缺失数与空行数一致时才填，不硬猜。
        empties = [o for o in q['options'] if not o['text']]
        filled = []
        if empties and res.get('matched'):
            entry = next((b for b in bank if b['key'] == engine.norm(res['matched'])), None)
            if entry and entry.get('opts'):
                seen = {engine.norm(o['text']) for o in q['options'] if o['text']}
                miss = [x for x in entry['opts'] if engine.norm(x) not in seen]
                if len(miss) == len(empties):
                    for o, m in zip(empties, miss):
                        o['text'] = m
                        filled.append(o['letter'] + ':' + m)
                    res = engine.handle({'stem': q['stem'],
                                         'options': [o['text'] for o in q['options']]},
                                        bank, overrides)
        out = {'pos': q['pos'], 'type': q['type'], 'stem': q['stem'],
               'options': [o['text'] for o in q['options']], 'result': res}
        if filled:
            out['filled'] = filled
        if not res.get('ok'):
            out['hold'] = 'no match: %s' % res.get('error')
            return out
        if any(l not in by_letter for l in res['letters']):
            hold = 'answer letter missing from screen options'
            if force_ocr:                  # 截图也认不全，交给人处理，不再重试
                out['hold'] = hold
                return out
            force_ocr = True               # 树里少了整行，换 OCR 的完整选项再算
            time.sleep(0.3)
            continue
        if res['score'] < 0.9 or res.get('option_score', 0) < 0.95:
            out['hold'] = 'low confidence, not tapped'
            return out
        # 多选必须每个答案分句都落在不同选项上；少选一项就是错题，
        # 这里宁可不点也不能点半截（实测 Q56 OCR 把 1 认成 L 只剩 B）。
        if q.get('type') == '多选' and not res.get('complete', True):
            out['hold'] = 'incomplete multi-select, not tapped'
            return out
        if do_tap:
            # 多选的多个选项合并成一条 shell 串联执行：每次 adb 调用在 Windows
            # 上是独立进程（0.2-0.4s），4 个选项就是 1s 白等
            cmds = ['input tap %d %d' % (by_letter[l]['x'], by_letter[l]['y'])
                    for l in res['letters']]
            adb('shell', ';'.join(cmds))
            time.sleep(0.15)
            out['tapped'] = res['letters']
        return out
    return {'pos': q.get('pos'), 'type': q.get('type'), 'stem': q.get('stem'),
            'options': [o['text'] for o in q.get('options') or []],
            'result': res or {}, 'hold': hold}


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    engine = load_engine()
    bank = engine.load_bank()
    ov = engine.load_overrides()
    mode = sys.argv[1] if len(sys.argv) > 1 else 'status'
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    pre_nodes = None            # 翻页校验用过的屏，下一题直接复用
    for i in range(limit):
        res = answer_current(engine, bank, ov, do_tap=(mode == 'run'),
                             pre_nodes=pre_nodes)
        pre_nodes = None
        r = res.get('result', {})
        num = re.search(r'第(\d+)', res.get('pos') or '')
        tot = re.search(r'共(\d+)题', res.get('pos') or '')
        # 控制台只输出 ASCII，中文全部落在 UTF-8 日志里
        line = 'Q%s type=%s -> %s score=%s%s' % (
            num.group(1) if num else '?', res.get('type'), r.get('letters', '-'),
            r.get('score', '-'), (' HOLD:' + res['hold']) if 'hold' in res else '')
        sys.stdout.write(line + '\n')
        sys.stdout.flush()
        # 先落日志再决定停不停：HOLD 是提前 break 的，写入放在 break 之后
        # 会让所有 HOLD 题在 exam_log.jsonl 里消失，事后无从复核
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(res, ensure_ascii=False) + '\n')
        if not r.get('ok') or 'hold' in res:
            break
        if mode != 'run':
            continue
        last = bool(num and tot and num.group(1) == tot.group(1))
        if last:
            # 末题按钮是“下一步”，绝不能点；也不再多 dump 一屏去确认
            sys.stdout.write('STOP last question, next not tapped\n')
            break
        if num:
            # 非末题“下一题”位置固定（[395,2548][1193,2604]），直接点，
            # 省掉一次为找按钮而做的 dump_ui；点歪由下面的题号校验兜底
            adb('shell', 'input', 'tap', '794', '2576')
        else:
            nodes = dump_ui()
            nxt = find_button(nodes, '下一题', fallback=True)
            if nxt is None:
                sys.stdout.write('STOP no next button\n')
                break
            adb('shell', 'input', 'tap', str(nxt['x']), str(nxt['y']))
        time.sleep(1.2)
        # 这一次 dump 同时干两件事：校验题号是否 +1、给下一题当读取屏
        nodes2 = dump_ui()
        m2 = re.search(r'第(\d+)', parse_question(nodes2).get('pos') or '')
        if num and m2 and m2.group(1) == num.group(1):
            sys.stdout.write('STOP did not advance (still Q%s)\n' % m2.group(1))
            break
        pre_nodes = nodes2


if __name__ == '__main__':
    main()
