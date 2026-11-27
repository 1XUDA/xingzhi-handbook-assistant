# -*- coding: utf-8 -*-
"""读屏：uiautomator dump → 节点列表 → 复用 exam.py 的 parse_question。

为什么直接复用 exam.py 的解析：选项行容器定位、选项文本去重、题干被长选项
顶替的守卫（_near_any）都在那里面，线上跑过一整卷 100 分，重写一遍只会引入
新的漏认分支。这里只负责 dump 与节点整形，解析逻辑一行不复制。

注意：WebView 子树会整块从无障碍树掉出去（只剩原生壳），dump 前做一次往返
等距拖拽触发重绘，净位移为 0，不会滚动题目。
"""
import importlib.util
import os
import re
from xml.etree import ElementTree as ET

BOUNDS_RE = re.compile(r'\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]')
REMOTE_DUMP = '/sdcard/gui_ui.xml'


class Screen:
    def __init__(self, adb, workdir, exam_project_dir, pre_swipe=True):
        self.adb = adb
        self.workdir = workdir
        self.exam_project_dir = exam_project_dir
        self.pre_swipe = pre_swipe
        self._exam = None
        self._size = None

    # ---- exam.py 挂载 ---------------------------------------------------
    def exam(self):
        if self._exam is None:
            path = os.path.join(self.exam_project_dir, 'exam.py')
            spec = importlib.util.spec_from_file_location('exam_core', path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            self._exam = mod
        return self._exam

    # ---- dump ----------------------------------------------------------
    def _kick_webview(self):
        # 往返等距拖拽：把掉出无障碍树的 WebView 子树拉回来，长题滚动位置不变
        self.adb.shell('input swipe 620 1700 620 1625 120', timeout=15)
        self.adb.shell('input swipe 620 1625 620 1700 120', timeout=15)

    def dump_nodes(self):
        if self.pre_swipe:
            self._kick_webview()
        local = os.path.join(self.workdir, 'ui.xml')
        self.adb.shell('uiautomator dump %s' % REMOTE_DUMP, timeout=30)
        self.adb.run('pull', REMOTE_DUMP, local, timeout=30)
        root = ET.parse(local).getroot()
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

    def read_question(self):
        nodes = self.dump_nodes()
        q = self.exam().parse_question(nodes)
        q['nodes'] = len(nodes)
        return q

    # ---- 设备尺寸 ------------------------------------------------------
    def device_size(self):
        if self._size:
            return self._size
        try:
            out = self.adb.shell('wm size', timeout=10)
        except Exception:                          # noqa: BLE001
            out = ''
        m = re.search(r'(\d+)\s*x\s*(\d+)', out)
        self._size = (int(m.group(1)), int(m.group(2))) if m else (1240, 2772)
        return self._size
