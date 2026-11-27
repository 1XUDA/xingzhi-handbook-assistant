# -*- coding: utf-8 -*-
"""日志面板：分级 + 关键字过滤 + 导出（A6）。

为什么要自己维护缓冲而不是直接读 QPlainTextEdit 的文本：
过滤/分级是对「一条日志」的语义操作，纯文本里拿不回级别；换成 HTML 重复解析
在 2000 行规模上会明显卡。这里保留结构化缓冲，视图只是渲染结果。

级别不是调用方到处传参（core 里的日志都是裸字符串），而是按关键字推断——
「失败/异常/超时」这类词在现有代码里已经稳定出现，不需要改一遍所有 log 调用。
"""
import html
import os
import time
from collections import deque

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QTextBrowser, QToolButton, QVBoxLayout,
                               QWidget)

from . import icons, theme

ERROR_WORDS = ('失败', '异常', '错误', '超时', 'error', 'ERROR', '不可用', '拒绝')
WARN_WORDS = ('警告', '降级', '掉线', '重试', '未命中', 'HOLD', '暂停', '缺')


def infer_level(msg):
    text = msg or ''
    if any(w in text for w in ERROR_WORDS):
        return 'ERROR'
    if any(w in text for w in WARN_WORDS):
        return 'WARN'
    return 'INFO'


class LogPanel(QWidget):
    def __init__(self, workdir, parent=None):
        super().__init__(parent)
        self.workdir = workdir
        self._rows = deque(maxlen=2000)
        self._level = '全部'
        self._keyword = ''
        self._follow = True

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.cb_level = QComboBox()
        self.cb_level.addItems(['全部', 'INFO', 'WARN', 'ERROR'])
        self.cb_level.setFixedWidth(78)
        self.cb_level.currentTextChanged.connect(self._on_level)
        bar.addWidget(self.cb_level)

        self.ed_filter = QLineEdit()
        self.ed_filter.setPlaceholderText('关键字过滤（题干、题号、层名…）')
        self.ed_filter.setClearButtonEnabled(True)
        self.ed_filter.textChanged.connect(self._on_keyword)
        bar.addWidget(self.ed_filter, 1)

        self.btn_export = QToolButton()
        self.btn_export.setIcon(icons.get('export'))
        self.btn_export.setToolTip('导出当前过滤结果到 work/logs/')
        self.btn_export.clicked.connect(self.export)
        bar.addWidget(self.btn_export)

        self.btn_clear = QToolButton()
        self.btn_clear.setIcon(icons.get('clear'))
        self.btn_clear.setToolTip('清空日志（Ctrl+L）')
        self.btn_clear.clicked.connect(self.clear)
        bar.addWidget(self.btn_clear)

        self.lbl_count = QLabel('0 条')
        self.lbl_count.setObjectName('caption')
        bar.addWidget(self.lbl_count)
        lay.addLayout(bar)

        self.view = QTextBrowser()
        self.view.setObjectName('flat')
        self.view.setReadOnly(True)
        self.view.document().setMaximumBlockCount(3000)
        lay.addWidget(self.view, 1)

        self.view.verticalScrollBar().valueChanged.connect(self._on_scroll)

    # ---- 写入 ----------------------------------------------------------
    def append(self, msg, level=None):
        msg = str(msg or '')
        level = (level or infer_level(msg)).upper()
        stamp = time.strftime('%H:%M:%S')
        self._rows.append((stamp, level, msg))
        if self._match(level, msg):
            self._write_line(stamp, level, msg)
            self.lbl_count.setText('%d 条' % len(self._rows))

    def _match(self, level, msg):
        if self._level != '全部' and level != self._level:
            return False
        if self._keyword and self._keyword.lower() not in (msg or '').lower():
            return False
        return True

    def _write_line(self, stamp, level, msg):
        t = theme.tokens()
        color = {'ERROR': t['err'], 'WARN': t['warn']}.get(level, t['dim'])
        cur = QTextCursor(self.view.document())
        cur.movePosition(QTextCursor.End)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(t['faint']))
        cur.insertText('[%s] ' % stamp, fmt)
        lvl = QTextCharFormat()
        lvl.setForeground(QColor(color))
        lvl.setFontWeight(700 if level != 'INFO' else 400)
        cur.insertText('%-5s ' % level, lvl)
        body = QTextCharFormat()
        body.setForeground(QColor(color if level != 'INFO' else t['text2']))
        cur.insertText(msg + '\n', body)
        if self._follow:
            self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())

    def _rebuild(self):
        self.view.clear()
        for stamp, level, msg in self._rows:
            if self._match(level, msg):
                self._write_line(stamp, level, msg)
        self.lbl_count.setText('%d 条' % len(self._rows))
        if self._follow:
            bar = self.view.verticalScrollBar()
            bar.setValue(bar.maximum())

    # ---- 过滤 ----------------------------------------------------------
    def _on_level(self, text):
        self._level = text
        self._rebuild()

    def _on_keyword(self, text):
        self._keyword = (text or '').strip()
        self._rebuild()

    def _on_scroll(self, value):
        bar = self.view.verticalScrollBar()
        self._follow = value >= bar.maximum() - 6

    # ---- 维护 ----------------------------------------------------------
    def clear(self):
        self._rows.clear()
        self.view.clear()
        self.lbl_count.setText('0 条')

    def export(self, path=None):
        os.makedirs(os.path.join(self.workdir, 'logs'), exist_ok=True)
        default = os.path.join(self.workdir, 'logs',
                               'log_%s.txt' % time.strftime('%Y%m%d_%H%M%S'))
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, '导出日志', default, '文本 (*.txt)')
            if not path:
                return None
        lines = ['[%s] %-5s %s' % (s, l, m) for s, l, m in self._rows
                 if self._match(l, m)]
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))
        self.append('日志已导出：%s（%d 条）' % (path, len(lines)))
        return path

    def refresh_theme(self):
        self._rebuild()

    def rows(self):
        return list(self._rows)


def _esc(text):
    return html.escape(text or '')
