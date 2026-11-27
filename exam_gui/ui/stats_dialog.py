# -*- coding: utf-8 -*-
"""本卷运行统计（B6）：作答数、题库命中率、AI、HOLD、平均耗时。

用非模态 show() 而不是 exec()：答题结束时用户可能还想立刻点「对答案」，
模态框挡住主界面会让流程断一拍（A7 只说人工决策才用模态）。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFrame, QGridLayout,
                               QLabel, QVBoxLayout)

from . import theme


class StatCard(QFrame):
    def __init__(self, title, value, color_key='accent_text', parent=None):
        super().__init__(parent)
        self.setObjectName('card')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(2)
        self.v = QLabel(value)
        self.v.setStyleSheet('font-size:22px;font-weight:700;color:%s;'
                             % theme.color(color_key))
        self.t = QLabel(title)
        self.t.setObjectName('caption')
        lay.addWidget(self.v)
        lay.addWidget(self.t)
        self._color_key = color_key

    def set_value(self, text):
        self.v.setText(text)

    def refresh_theme(self):
        self.v.setStyleSheet('font-size:22px;font-weight:700;color:%s;'
                             % theme.color(self._color_key))


class StatsDialog(QDialog):
    def __init__(self, stats, reason='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('本卷统计')
        self.setMinimumWidth(460)
        self._cards = []

        lay = QVBoxLayout(self)
        head = QLabel('作答 %d 题 · %s' % (stats.get('answered', 0), reason or '收尾'))
        head.setStyleSheet('font-size:13px;font-weight:600;')
        lay.addWidget(head)

        grid = QGridLayout()
        grid.setSpacing(8)
        items = [
            ('题库命中率', '%.1f%%' % stats.get('rate', 0.0), 'ok'),
            ('题库命中', '%d' % stats.get('bank', 0), 'ok'),
            ('AI 作答', '%d' % stats.get('ai', 0), 'info'),
            ('HOLD', '%d' % stats.get('hold', 0), 'warn'),
            ('平均耗时', '%.1fs' % stats.get('avg', 0.0), 'accent_text'),
            ('总耗时', '%.0fs' % stats.get('total_time', 0.0), 'accent_text'),
        ]
        for i, (title, val, ck) in enumerate(items):
            card = StatCard(title, val, ck)
            self._cards.append(card)
            grid.addWidget(card, i // 3, i % 3)
        lay.addLayout(grid)

        tip = QLabel('命中率 = 题库/override 直接作答 ÷ 本卷总作答数；'
                     'HOLD 是题库未命中转 AI 的题数（AI 也可能答对）。')
        tip.setObjectName('hint')
        tip.setWordWrap(True)
        lay.addWidget(tip)

        btns = QDialogButtonBox(QDialogButtonBox.Close)
        btns.rejected.connect(self.reject)
        btns.accepted.connect(self.accept)
        btns.button(QDialogButtonBox.Close).clicked.connect(self.close)
        lay.addWidget(btns)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
