"""Answer the exam page from screenshots (OCR), for when the WebView exposes
no accessibility nodes to uiautomator.

  python -I -X utf8 ocr_exam.py status      # parse current page, print plan
  python -I -X utf8 ocr_exam.py run N       # answer up to N questions
  python -I -X utf8 ocr_exam.py debug       # dump every OCR box with coords

Same bank/override lookup as exam.py (answer.py), so corrections stay shared.
Nothing is tapped when the lookup is weak: the question is reported instead.
"""
import json
import difflib
import os
import re
import subprocess
import sys
import time

# 不注入特定电脑的 Python 库目录，使用当前环境中的依赖。
from rapidocr_onnxruntime import RapidOCR  # noqa: E402

HERE = os.path.dirname(os.path.realpath(__file__))
SHOT = os.path.join(HERE, 'out', 'page.png')
LOG = os.path.join(HERE, 'exam_log.jsonl')
SERIAL = os.environ.get('ANDROID_SERIAL', '')
ADB_ENV = dict(os.environ, MSYS_NO_PATHCONV='1')
WATERMARK = re.compile(r'\d{9,}|^[a-z]?\d{5,}$')
# 逐行 OCR 不能沿用上面那条 5 位数字规则：选项 "10000" 正好 5 位，会被当成
# 学号水印整行丢掉（实测 Q10 的 D 行就这么消失，只剩 3 个选项）
ROW_WM = re.compile(r'\d{9,}')
OPT_LETTER = re.compile(r'^([A-H])[.、]?$')
OPT_MERGED = re.compile(r'^([A-H])[.、]?\s*(.+)$')
QNUM = re.compile(r'^(\d+)[.、]\s*(\(|（)?\s*(\d+(?:\.\d+)?)\s*分?')

_ocr = None


def engine():
    global _ocr
    if _ocr is None:
        _ocr = RapidOCR()
    return _ocr


def adb(*args, timeout=60):
    return subprocess.run(['adb', '-s', SERIAL, *args], capture_output=True,
                          timeout=timeout, env=ADB_ENV)


def grab():
    """Screenshot into out/page.png via a byte pipe (bash here resolves to WSL)."""
    r = adb('exec-out', 'screencap', '-p', timeout=90)
    if r.returncode != 0 or len(r.stdout) < 10000:
        raise RuntimeError('screencap failed rc=%s bytes=%d' % (r.returncode, len(r.stdout)))
    with open(SHOT, 'wb') as f:
        f.write(r.stdout)
    return SHOT


def boxes(path):
    res, _ = engine()(path)
    raw = []
    for box, text, conf in res or []:
        text = (text or '').strip()
        if not text or conf < 0.5 or WATERMARK.search(text):
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        raw.append({'text': text, 'conf': float(conf),
                    'x0': min(xs), 'x1': max(xs), 'y0': min(ys), 'y1': max(ys),
                    'xc': (min(xs) + max(xs)) / 2, 'yc': (min(ys) + max(ys)) / 2})
    # 水印是登录者姓名，每屏铺六处以上；账号一换，旧正则里写死的名字就失效，
    # 水印会被当成选项块插进选项列表、把所有字母整体错位。题库里没有哪个
    # 选项会在一屏内重复三次以上，按频次把短文本水印剔掉。
    from collections import Counter
    freq = Counter(b['text'] for b in raw)
    return [b for b in raw
            if not (len(b['text']) <= 4 and freq[b['text']] >= 3)]
    return out


def cluster_options(body, header_re):
    """Group OCR rows into option blocks by vertical gaps.

    Long options wrap onto 2-3 lines (row gap ~25px) while neighbours sit ~150px
    apart, so one pass of gap clustering recovers the real option boundaries
    without trusting letters (which OCR drops half the time).
    """
    cand = [b for b in body
            if 80 < b['x0'] < 700        # 选项文本左对齐；水印碎片都在右侧
            and b['y0'] > 800 and b['y1'] < 2420
            and not WATERMARK.search(b['text'])
            and not header_re.search(b['text'])
            and b['text'] not in ('单选题', '多选题', '判断题')
            and '标记' not in b['text']
            and not OPT_LETTER.match(b['text'])
            # 只挡 "55." 这种带分隔符的题号；纯数字 "1.8" 是正常选项
            and not re.fullmatch(r'\d+[.、]', b['text'])]
    cand.sort(key=lambda b: b['y0'])
    blocks = []
    for b in cand:
        if blocks and b['y0'] - blocks[-1][-1]['y1'] < 45:
            blocks[-1].append(b)
        else:
            blocks.append([b])
    # 低置信度的 1-3 字符碎片（"01"、水印掉字）会横在两个选项之间把块粘起来，
    # 单框成块时直接丢掉；真正的短选项（"1.8"、"4"）置信度都在 0.9 以上
    blocks = [blk for blk in blocks
              if not (len(blk) == 1 and len(blk[0]['text']) <= 3 and blk[0]['conf'] < 0.7)]
    # 学号水印被截成 "202" 这类三位整数时置信度反而很高，位置又贴着题干末行。
    # 用后两块的真实选项行距做尺子：首块离第二块明显更近，就不是选项
    if len(blocks) >= 3 and re.fullmatch(r'\d{3}', blocks[0][0]['text']):
        gap = blocks[2][0]['y0'] - blocks[1][0]['y0']
        if gap > 100 and blocks[1][0]['y0'] - blocks[0][0]['y0'] < gap * 0.75:
            blocks.pop(0)
    return blocks


def card_bands(path, x=60, y0=640, y1=2500):
    """Vertical bands of the option cards, from pixel runs at a fixed column.

    The card fill is #FCFCFC while the page behind it is #FFFFFF, so a column
    running through the card's left padding (x=60, left of every letter) gives
    one continuous dark run per option — even when OCR drops a whole row, and
    even when the row is selected (border/fill change keeps it non-white).
    """
    import numpy as np
    from PIL import Image
    col = np.array(Image.open(path).convert('L'))[:, x]
    runs, start = [], None
    for y in range(y0, min(y1, len(col))):
        if col[y] < 254:
            if start is None:
                start = y
        elif start is not None:
            runs.append((start, y - 1))
            start = None
    if start is not None:
        runs.append((start, min(y1, len(col)) - 1))
    merged = []
    for a, b in runs:
        if merged and a - merged[-1][1] <= 18:   # 圆角/描边会造成 1-2px 断口
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return [(a, b) for a, b in merged if 80 <= b - a + 1 <= 360]


def _fix_l_confusion(opts):
    """OCR 把单字符选项 "1" 认成 "L"/"l"/"I"（实测 Q17、Q56）。

    只在同题其他选项是纯数字时才改，避免误伤正经的字母选项。
    """
    texts = [o.get('text') or '' for o in opts]
    if any(re.fullmatch(r'\d+', t) for t in texts):
        for o in opts:
            if o.get('text') in ('L', 'l', 'I', '|', '!', '１'):
                o['text'] = '1'
    return opts


def row_options(path):
    """OCR each card band separately; row count comes from geometry, not OCR."""
    import numpy as np
    from PIL import Image
    im = Image.open(path).convert('RGB')
    opts = []
    for k, (a, b) in enumerate(card_bands(path)[:8]):
        crop = im.crop((150, a + 8, 1190, b - 6))    # x>=150 跳过字母列，字母按行序补
        crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
        res, _ = engine()(np.array(crop))
        parts = []
        for box, text, conf in res or []:
            text = (text or '').strip()
            if not text or conf < 0.5 or ROW_WM.search(text):
                continue
            parts.append((box[0][1], box[0][0], text))
        parts.sort(key=lambda p: (round(p[0] / 40), p[1]))
        txt = ''.join(p[2] for p in parts).strip()
        txt = re.sub(r'^[A-H][.、]?\s*', '', txt)
        opts.append({'letter': 'ABCDEFGH'[k], 'text': txt,
                     'x': 620, 'y': (a + b) // 2, 'top': a})
    return _fix_l_confusion(opts)


def parse(bs, rows=None):
    """Return {pos, type, stem, options[{letter,text,x,y}]} from OCR boxes."""
    body = [b for b in bs if b['y0'] > 470]
    pos = ''
    top_txt = ' '.join(b['text'] for b in bs if b['y0'] < 470)
    m = re.search(r'第\s*(\d+)\s*题', top_txt)
    if m:
        pos = '当前第%s 题' % m.group(1)
    else:
        # 进度条 OCR 出来是 "10/85"（没有"第N题"字样）
        m = re.search(r'\b(\d+)\s*/\s*(\d+)\b', top_txt)
        if m:
            pos = '当前第%s 题; 共%s题' % (m.group(1), m.group(2))
    qtype = ''
    for b in body:
        if '多选题' in b['text']:
            qtype = '多选'
        elif '判断题' in b['text']:
            qtype = '判断'
        elif '单选题' in b['text']:
            qtype = '单选'
    header_re = re.compile(r'[（(]\s*共\s*\d+\s*题')
    blocks = cluster_options(body, header_re)
    opts = list(rows or [])
    if not opts:
        for k, blk in enumerate(blocks[:8]):
            blk_sorted = sorted(blk, key=lambda b: (round(b['y0'] / 45), b['x0']))
            text = ''.join(x['text'] for x in blk_sorted)
            text = re.sub(r'^[A-H][.、]?\s*', '', text).strip()   # 块里混进的字母前缀
            top = blk[0]['y0']
            bottom = max(x['y1'] for x in blk)
            opts.append({'letter': 'ABCDEFGH'[k], 'text': text,
                         'x': 620, 'y': int((top + bottom) / 2), 'top': int(top)})
    opts = _fix_l_confusion(opts)
    if len(opts) < 2:
        judged = [b for b in body if b['text'] in ('正确', '错误', '对', '错')]
        if len(judged) >= 2:
            judged.sort(key=lambda b: b['y0'])
            opts = [{'letter': 'AB'[i], 'text': b['text'], 'x': int(b['xc']),
                     'y': int(b['yc']), 'top': int(b['y0'])}
                    for i, b in enumerate(judged[:2])]
            qtype = qtype or '判断'
    if not opts:
        return {'pos': pos, 'type': qtype, 'stem': '', 'options': []}
    first_top = min(o['top'] for o in opts)
    opt_texts = {o['text'] for o in opts}
    # 长选项会被整段当成题干：A 项文本在 body 里另有一份（与逐行 OCR 的结果
    # 差一两个字），精确比对拦不住，normalized 相似度 >0.85 的块直接从题干池剔除
    # （实测 Q53 题干被替换成 A 项原文，题库按键查不到，HOLD）
    opt_norms = [re.sub(r'\s+', '', t) for t in opt_texts if t]
    skip = {'标记', '上一题', '下一题', '答题卡', '提交', '保存'}
    pool = [b for b in body
            if 470 < b['y0'] < first_top - 5
            and b['x0'] < 800            # 水印碎片在右侧，题干行都从左边起
            and b['text'] not in opt_texts and b['text'] not in skip
            and '标记' not in b['text']
            and not OPT_LETTER.match(b['text'])
            and not header_re.search(b['text'])
            and b['text'] not in ('单选题', '多选题', '判断题')
            and not re.fullmatch(r'\d+(\.\d+)?[.、]?', b['text'])
            and not any(
                difflib.SequenceMatcher(None, re.sub(r'\s+', '', b['text']), o).ratio() >= 0.85
                for o in opt_norms)]
    # 同一行常被 OCR 拆成几块（题号 / 首段文字），先按 y 分桶再按 x 排，
    # 否则题号会被插进句子中间、题号剥离正则跟着失效
    pool.sort(key=lambda b: (round(b['y0'] / 45), b['x0']))
    stem = ''.join(b['text'] for b in pool)
    stem = re.sub(r'^\d+\s*[.．、]?\s*[（(]?\s*\d+(?:\.\d+)?\s*分\s*[）)]?\s*', '', stem)
    return {'pos': pos, 'type': qtype or '单选', 'stem': stem, 'options': opts}


def reocr_row(yc):
    """Re-read one option row from the saved screenshot, cropped and upscaled.

    Single-character options ("1", "2") are routinely dropped by the detector at
    1240px; a 2x crop of just that row brings them back.
    """
    import numpy as np
    from PIL import Image
    im = Image.open(SHOT).convert('RGB')
    top = max(0, int(yc) - 55)
    bottom = min(im.height, int(yc) + 55)
    crop = im.crop((0, top, min(im.width, 620), bottom))
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
    res, _ = engine()(np.array(crop))
    parts = []
    for box, text, conf in res or []:
        text = (text or '').strip()
        if conf < 0.4 or not text or ROW_WM.search(text):
            continue
        if OPT_LETTER.match(text):
            continue
        parts.append(text)
    parts.sort(key=len, reverse=True)
    return parts[0] if parts else ''


def load_engine():
    import importlib.util
    spec = importlib.util.spec_from_file_location('ansmod', os.path.join(HERE, 'answer.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def click(x, y):
    adb('shell', 'input', 'tap', str(int(x)), str(int(y)))


def next_button(bs):
    for b in bs:
        if '下一题' in b['text'] and b['y0'] > 2000:
            return b
    for b in bs:
        if '下一题' in b['text']:
            return b
    return None


def answer_once(eng, bank, ov, do_tap):
    grab()
    bs = boxes(SHOT)
    q = parse(bs, row_options(SHOT))
    if not q['stem'] or len(q['options']) < 2:
        return {'ok': False, 'error': 'parse failed', 'q': q, 'boxes': bs}
    # 整行 OCR 掉落（常见于单字符选项）时，裁那一行放大重读
    for o in q['options']:
        if not o['text']:
            o['text'] = reocr_row(o['y'])
    res = eng.handle({'stem': q['stem'], 'options': [o['text'] for o in q['options']]}, bank, ov)
    out = {'pos': q['pos'], 'type': q['type'], 'stem': q['stem'],
           'options': [o['text'] for o in q['options']], 'result': res,
           'boxes': [{'t': b['text'], 'y': int(b['y0'])} for b in bs if b['y0'] > 470]}
    if not res.get('ok'):
        out['hold'] = 'no match: %s' % res.get('error')
        return out
    # 双门限照旧：题干相似度 >=0.9 且答案文本落到选项 >=0.95，否则 HOLD
    if res['score'] < 0.9 or res.get('option_score', 0) < 0.95:
        out['hold'] = 'low confidence'
        return out
    by = {o['letter']: o for o in q['options']}
    if any(l not in by for l in res['letters']):
        out['hold'] = 'letter missing on screen'
        return out
    if do_tap:
        for l in res['letters']:
            click(by[l]['x'], by[l]['y'])
            time.sleep(0.3)
        out['tapped'] = res['letters']
        nb = next_button(bs)
        if nb is None:
            out['hold'] = 'no next button'
            return out
        time.sleep(0.5)
        click(nb['xc'], nb['yc'])
        out['advanced'] = True
        time.sleep(1.9)
    return out


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    mode = sys.argv[1] if len(sys.argv) > 1 else 'status'
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    if mode == 'debug':
        grab()
        for b in boxes(SHOT):
            print('%4d %4d %4d %4d  %.2f  %s' % (b['x0'], b['y0'], b['x1'], b['y1'],
                                                 b['conf'], b['text']))
        return
    eng = load_engine()
    bank = eng.load_bank()
    ov = eng.load_overrides()
    for _ in range(limit):
        res = answer_once(eng, bank, ov, do_tap=(mode == 'run'))
        r = res.get('result') or {}
        num = re.search(r'第(\d+)', res.get('pos') or '')
        print('Q%s %s -> %s score=%s%s' % (
            num.group(1) if num else '?', res.get('type'),
            r.get('letters', '-'), r.get('score', '-'),
            (' HOLD:%s' % res['hold']) if 'hold' in res else ''))
        if 'hold' in res or not r.get('ok'):
            with open(LOG, 'a', encoding='utf-8') as f:
                f.write(json.dumps(res, ensure_ascii=False) + '\n')
            break
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(res, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    main()
