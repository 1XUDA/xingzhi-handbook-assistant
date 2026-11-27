# -*- coding: utf-8 -*-
"""读屏增强：先啃无障碍树，啃不动再用截图 OCR。

学习通（com.chaoxing.mobile）的答题页整页塞在 WebView 里。Chromium 默认不把
web 内容挂进无障碍树，`uiautomator dump` 只剩「当前第N题 / 上一题 / 下一题」
三个原生控件，`exam.parse_question` 于是返回空题干 + 0 选项：题库查不到、AI
没有东西可判断，整卷从头到尾 HOLD。

按代价从低到高三级读屏，前一级拿不到正文才走下一条：

  1. 普通 dump（exam.dump_ui，几十毫秒）
  2. dump --compressed：部分 ROM 上 compressed 不裁剪不可见节点，能多拿正文
  3. 截图 OCR：一次整页识别 + 卡片几何定行，把题干/选项还原成 q

第 2 级纯 adb，无额外依赖；第 3 级要 rapidocr_onnxruntime —— 打包时漏掉它，
就会退回到「题干 0 字」并且一声不吭，这正是旧版的表现，所以这里失败必须报错。
"""
import re
from xml.etree import ElementTree as ET

BOUNDS_RE = re.compile(r'\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]')

# 这些是页面外壳文案，不算「读到了题目」；统计正文长度时要排掉
SHELL = {'上一题', '下一题', '答题卡', '提交', '保存', '标记', '收起'}
SHELL_RE = re.compile(r'^(当前第\s*\d+\s*题.*|共\s*\d+\s*题.*|\d+\s*/\s*\d+|'
                      r'(单选题|多选题|判断题).*|[\s\d/]+)$')
# 顶栏「姓名 (学号)」不是题目内容。实测学习通顶栏就是这个格式，两个节点各 17 字，
# 不排掉的话 body_len 直接到 34，判成「无障碍树里有正文」，于是永远不走 OCR，
# 整卷又回到空题干。
STUDENT_RE = re.compile(r'.*[（(]\s*\d{8,}\s*[)）]\s*$')


def _iter_nodes(root):
    for n in root.iter('node'):
        m = BOUNDS_RE.match(n.get('bounds') or '')
        if not m:
            continue
        l, t, r, b = map(int, m.groups())
        yield {
            'text': (n.get('text') or '').strip(),
            'desc': (n.get('content-desc') or '').strip(),
            'cls': (n.get('class') or '').split('.')[-1],
            'clickable': n.get('clickable') == 'true',
            'bounds': [l, t, r, b],
            'x': (l + r) // 2, 'y': (t + b) // 2,
        }


def body_len(nodes):
    """正文长度：只数真正像题目内容的文本，外壳文案与学号顶栏不算。

    判定阈值取 8 字：最短的完整题干（「下列说法正确的是」）都不止 8 字，
    而外壳文案已经被 SHELL / SHELL_RE / STUDENT_RE 排干净，不会误判成「读到了」。
    """
    total = 0
    for n in nodes or []:
        t = n.get('text') or ''
        if not t or t in SHELL or SHELL_RE.match(t) or STUDENT_RE.match(t):
            continue
        if re.fullmatch(r'[\d\s/.:：]+', t):
            continue
        total += len(t)
    return total


def dump_compressed(exam):
    """再抓一次，用 --compressed 关掉节点裁剪。

    Android 的 dump 默认只输出「可见且可交互」的节点，长页面里被自身容器裁掉
    的文本块会整段消失；--compressed 只压属性不裁节点，个别 ROM 上能多拿到
    正文。命令失败（老版本不支持该参数）就当没有，不抛。
    """
    sc = getattr(exam, 'SCR', '/sdcard/window_dump.xml')
    local = getattr(exam, 'DUMP', None)
    if not local:
        raise RuntimeError('exam 模块没有 DUMP 路径')
    try:
        exam.adb('shell', 'uiautomator', 'dump', '--compressed', sc, timeout=30)
    except Exception:                              # noqa: BLE001
        return []
    exam.adb('pull', sc, local, timeout=30)
    with open(local, 'rb') as f:
        data = f.read()
    if b'<!DOCTYPE' in data[:4096].upper() or b'<!ENTITY' in data[:4096].upper():
        raise RuntimeError('refused: DTD/ENTITY in dump')
    return list(_iter_nodes(ET.fromstring(data)))


# ---- 截图 OCR ----------------------------------------------------------
def rows_from_bands(ocr, shot, boxes):
    """按卡片几何切行，行文本从整页 OCR 结果里按 y 落桶取。

    ocr_exam.row_options 是逐行裁切再各自 OCR（8 行 = 8 次推理，实测多花 6-9s）。
    这里复用同一次整页 OCR 的框：卡片带（card_bands 纯像素几何，50ms）负责
    「有几行、行中心在哪」，框的 y 落在带内就归这一行。整页 OCR 认漏的行文本
    会是空的，由调用方对空行单独 reocr_row 补一次 —— 只有漏认才付这份钱。
    """
    bands = ocr.card_bands(shot)[:8]
    rows = []
    for k, (a, b) in enumerate(bands):
        inside = [x for x in boxes if a - 6 <= x['yc'] <= b + 6]
        inside.sort(key=lambda x: (round(x['y0'] / 45), x['x0']))
        text = ''.join(x['text'] for x in inside).strip()
        text = re.sub(r'^[A-H][.、]?\s*', '', text)     # 块里混进的字母前缀
        rows.append({'letter': 'ABCDEFGH'[k], 'text': text, 'x': 620,
                     'y': (a + b) // 2, 'top': a})
    return rows


def _preload_ocr():
    """冻结环境里先把 rapidocr 拉进 sys.modules。

    ocr_exam.py 第 19 行写死了 `sys.path.insert(0, ...\\Roaming\\Python312\\site-packages)`，
    打包版执行这句后，磁盘上的另一份 rapidocr / numpy / cv2 会盖过包里自带的，
    两份 ABI 混用就直接 `No module named 'numpy.core.multiarray'`（实测）。
    先 import 一次，后面那句 path.insert 再插也抢不走已在 sys.modules 里的模块。
    """
    import sys as _sys
    if not getattr(_sys, 'frozen', False):
        return
    import rapidocr_onnxruntime  # noqa: F401


def read_ocr(exam, ui_q=None):
    """截图读题：一次整页 OCR + 卡片几何，返回 {pos,type,stem,options}。

    ui_q 有题干时（多选补行场景）沿用 UI 树的题干，只借 OCR 的行数与坐标 ——
    与 ocr_exam 的取舍一致：OCR 会把水印读进题干、把「1」认成「L」。
    """
    _preload_ocr()
    ocr = exam._load_ocr()                     # 和 exam.ocr_read 共用同一个实例
    ocr.SERIAL = getattr(exam, 'SERIAL', ocr.SERIAL)
    ocr.grab()
    boxes = ocr.boxes(ocr.SHOT)
    if len(boxes) < 4:
        raise RuntimeError('截图 OCR 只认出 %d 段文字，页面可能还没渲染完' % len(boxes))
    rows = rows_from_bands(ocr, ocr.SHOT, boxes)
    for r in rows:
        if not r['text']:
            r['text'] = ocr.reocr_row(r['y'])
    q = ocr.parse(boxes, rows)
    if ui_q and ui_q.get('stem') and len(rows) >= 2 and not _near_any(
            ui_q['stem'], [r['text'] for r in rows if r['text']]):
        q['stem'] = ui_q['stem']
    return q


def _near_any(text, option_texts, th=0.85):
    """题干候选与某个选项几乎同文 → 那是漏认的选项行，不是题干。"""
    import difflib
    tn = re.sub(r'\s+', '', text or '')
    return any(t and difflib.SequenceMatcher(
        None, tn, re.sub(r'\s+', '', t)).ratio() >= th for t in option_texts if t)
