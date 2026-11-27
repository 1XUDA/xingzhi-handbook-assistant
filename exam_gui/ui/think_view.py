# -*- coding: utf-8 -*-
"""AI 思考流：分块（检索 / 请求 / 判定 / 错误）、可折叠、智能跟随滚动。

为什么按「块」而不是纯文本流水（A5）：
- 一次决策包含检索命中、请求、判定三段，纯文本会糊成一坨，回看时找不到边界；
- 块可以单独折叠，长会话里把已看过的请求正文收起来，视线只留在最新一块。
流式仍然按 80ms 合批（原来那套防卡顿的节奏没动），只是把 token 灌进当前块。

自动滚动：默认贴底；用户手动上滚时立刻停止跟随并浮出「回到底部」按钮，
否则每来一个 token 就把人拽回底部，根本没法看历史。
"""
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from . import icons, theme

KIND_ICON = {
    'search': 'search', 'request': 'send', 'decision': 'check', 'error': 'alert',
    'hold': 'pause', 'info': 'info', 'ai': 'send', 'bank': 'check',
    'override': 'check', 'pause': 'pause',
}


def kind_color(kind, t=None):
    t = t or theme.tokens()
    return {
        'search': t['teal'], 'request': t['info'], 'ai': t['info'],
        'decision': t['ok'], 'bank': t['ok'], 'override': t['ok'],
        'hold': t['warn'], 'pause': t['warn'], 'error': t['err'],
    }.get(kind, t['dim'])


class ThinkBlock(QFrame):
    """单块：工具按钮式标题 + 可折叠正文。"""

    toggled = Signal()

    def __init__(self, kind, title, stamp=None, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setObjectName('card')
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)
        outer.setSpacing(2)

        self.head = QToolButton()
        self.head.setObjectName('ghost')
        self.head.setCheckable(True)
        self.head.setChecked(True)
        self.head.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.head.setCursor(Qt.PointingHandCursor)
        self.head.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.head.clicked.connect(self._on_toggle)
        outer.addWidget(self.head)

        self.body = QLabel()
        self.body.setTextFormat(Qt.PlainText)
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.setContentsMargins(22, 0, 4, 2)
        self.body.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        outer.addWidget(self.body)

        self._raw = ''
        self._title = title
        self._stamp = stamp or time.strftime('%H:%M:%S')
        self._apply_style()

    # ---- 外观 ----------------------------------------------------------
    def _apply_style(self):
        t = theme.tokens()
        color = kind_color(self.kind, t)
        self.setStyleSheet('QFrame#card { background:%s; border:1px solid %s;'
                           ' border-left:2px solid %s; border-radius:6px; }'
                           % (t['panel'], t['border'], color))
        arrow = '\u25be' if self.head.isChecked() else '\u25b8'
        self.head.setIcon(icons.get(KIND_ICON.get(self.kind, 'info'), color))
        self.head.setText('  %s %s    %s' % (arrow, self._title, self._stamp))
        self.head.setStyleSheet('QToolButton { color:%s; font-size:11px; text-align:left;'
                                ' border:none; background:transparent; }' % color)
        self.body.setStyleSheet('color:%s; font-size:12px; background:transparent;' % t['text2'])

    def _on_toggle(self):
        self.body.setVisible(self.head.isChecked())
        self._apply_style()
        self.toggled.emit()

    # ---- 内容 ----------------------------------------------------------
    def append(self, text):
        if not text:
            return
        self._raw = (self._raw + text)[-20000:]      # 单块上限，防长会话吃内存
        self.body.setText(self._raw)

    def set_text(self, text):
        self._raw = text or ''
        self.body.setText(self._raw)

    def raw(self):
        return self._raw

    def finish(self):
        self._apply_style()


class ThinkView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._buf = ''
        self._stream_block = None
        self._follow = True
        self._blocks = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.host = QWidget()
        self.host.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.vbox = QVBoxLayout(self.host)
        self.vbox.setContentsMargins(2, 2, 2, 2)
        self.vbox.setSpacing(4)
        self.placeholder = QLabel(
            'AI 思考流会按块显示：检索命中、DeepSeek 请求、判定结果、错误。\n\n'
            '· 点块标题可以折叠\n'
            '· 向上滚动后自动跟随会暂停，右下角出现「回到底部」\n'
            '· 题库直接命中的题不会请求 AI，这里只出现一行判定')
        self.placeholder.setWordWrap(True)
        self.placeholder.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.placeholder.setContentsMargins(10, 10, 10, 10)
        self.placeholder.setObjectName('hint')
        self.vbox.addWidget(self.placeholder)
        self.vbox.addStretch(1)
        self.scroll.setWidget(self.host)
        lay.addWidget(self.scroll)

        self.btn_bottom = QPushButton('\u2193 回到底部', self.scroll.viewport())
        self.btn_bottom.setObjectName('chip')
        self.btn_bottom.hide()
        self.btn_bottom.clicked.connect(self._jump_bottom)

        bar = self.scroll.verticalScrollBar()
        bar.valueChanged.connect(self._on_scroll)
        bar.rangeChanged.connect(self._on_range)

        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._flush)
        self.refresh_theme()

    # ---- 块输出 --------------------------------------------------------
    def add(self, text, kind='info', title='', fold=False):
        self._flush()
        blk = ThinkBlock(kind, title or self._default_title(kind))
        self._insert(blk)
        blk.set_text(text or '')
        if fold:
            blk.head.setChecked(False)
            blk._on_toggle()
        return blk

    @staticmethod
    def _default_title(kind):
        return {
            'search': '检索', 'request': '请求', 'decision': '判定',
            'error': '错误', 'hold': 'HOLD', 'bank': '题库', 'pause': '暂停',
        }.get(kind, '信息')

    def _insert(self, blk):
        self.placeholder.hide()
        blk.toggled.connect(lambda: self._schedule_follow())
        self.vbox.insertWidget(self.vbox.count() - 1, blk)
        self._blocks.append(blk)
        # 超过上限丢最老的：长会话里早期块没人回看，留着只会拖慢重排
        while len(self._blocks) > 400:
            old = self._blocks.pop(0)
            old.setParent(None)
            old.deleteLater()
        self._schedule_follow()

    # ---- 流式 ----------------------------------------------------------
    def stream_begin(self, title='DeepSeek'):
        self._flush()
        self._stream_block = ThinkBlock('request', title)
        self._insert(self._stream_block)
        self._timer.start()

    def stream(self, token):
        if self._stream_block is None:
            self.stream_begin()
        self._buf += token or ''
        if not self._timer.isActive():
            self._timer.start()

    def stream_end(self):
        self._flush()
        if self._stream_block is not None:
            self._stream_block.finish()
        self._stream_block = None

    def _flush(self):
        if not self._buf:
            return
        text, self._buf = self._buf, ''
        if self._stream_block is None:
            self.stream_begin('DeepSeek')
        self._stream_block.append(text)
        self._schedule_follow()

    # ---- 滚动跟随 ------------------------------------------------------
    def _on_scroll(self, value):
        bar = self.scroll.verticalScrollBar()
        at_bottom = value >= bar.maximum() - 8
        # 只有滚到最底才恢复跟随；用户上滚查看历史时保持静止
        self._follow = at_bottom
        self.btn_bottom.setVisible(not at_bottom)

    def _on_range(self, _lo, _hi):
        if self._follow:
            self._jump_bottom()

    def _schedule_follow(self):
        if self._follow:
            QTimer.singleShot(0, self._jump_bottom)

    def _jump_bottom(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._follow = True
        self.btn_bottom.hide()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        vp = self.scroll.viewport()
        self.btn_bottom.adjustSize()
        self.btn_bottom.move(vp.width() - self.btn_bottom.width() - 16,
                             vp.height() - self.btn_bottom.height() - 12)

    # ---- 维护 ----------------------------------------------------------
    def clear(self):
        self._buf = ''
        self._stream_block = None
        for b in self._blocks:
            b.setParent(None)
            b.deleteLater()
        self._blocks = []
        self.placeholder.show()

    def refresh_theme(self):
        t = theme.tokens()
        self.placeholder.setStyleSheet('color:%s;font-size:11px;background:transparent;'
                                       % t['dim'])
        for b in self._blocks:
            b._apply_style()

    def export_text(self):
        out = []
        for b in self._blocks:
            out.append('[%s] %s\n%s\n' % (b.kind, b.head.text().strip(), b.raw()))
        return '\n'.join(out)
