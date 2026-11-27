# -*- coding: utf-8 -*-
"""答题历史表（B1）：可筛选、可导出 CSV。

数据只有 runner 的信号一个来源，避免「历史」和「思考流」两套计数对不上。
导出用 utf-8-sig：不带 BOM 的话 Excel 打开中文列名是乱码，这是唯一
必须迁就的下游。
"""
import csv
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QTableWidget,
                               QTableWidgetItem, QToolButton, QVBoxLayout,
                               QWidget)

from . import icons, theme

HEADERS = ['题号', '题型', '答案', '来源', 'score', '耗时(s)', 'HOLD', '题干']


class HistoryPanel(QWidget):
    def __init__(self, workdir, parent=None):
        super().__init__(parent)
        self.workdir = workdir
        self._rows = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.cb_source = QComboBox()
        self.cb_source.addItems(['全部来源', '题库', 'AI', 'HOLD'])
        self.cb_source.setFixedWidth(96)
        self.cb_source.currentTextChanged.connect(lambda _t: self._refresh())
        bar.addWidget(self.cb_source)

        self.ed_filter = QLineEdit()
        self.ed_filter.setPlaceholderText('按题号/题干关键字过滤')
        self.ed_filter.setClearButtonEnabled(True)
        self.ed_filter.textChanged.connect(lambda _t: self._refresh())
        bar.addWidget(self.ed_filter, 1)

        self.chk_hold = QCheckBox('只看 HOLD')
        self.chk_hold.toggled.connect(lambda _b: self._refresh())
        bar.addWidget(self.chk_hold)

        self.btn_csv = QToolButton()
        self.btn_csv.setIcon(icons.get('export'))
        self.btn_csv.setToolTip('导出 work/history_YYYYMMDD.csv')
        self.btn_csv.clicked.connect(self.export_csv)
        bar.addWidget(self.btn_csv)

        self.lbl = QLabel('0 题')
        self.lbl.setObjectName('caption')
        bar.addWidget(self.lbl)
        lay.addLayout(bar)

        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        hh = self.table.horizontalHeader()
        for i in range(len(HEADERS) - 1):
            hh.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        # 最后一列吃满剩余宽度：否则 HOLD 列被拉得老长，右边一大片空白
        hh.setSectionResizeMode(len(HEADERS) - 1, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)

    # ---- 数据 ----------------------------------------------------------
    def add_row(self, row):
        """row: {num,type,letters,source,score,elapsed,hold,stem}"""
        self._rows.append(dict(row))
        self._refresh()
        self.table.scrollToBottom()

    def clear(self):
        self._rows = []
        self._refresh()

    def rows(self):
        return list(self._rows)

    def _visible(self):
        kw = (self.ed_filter.text() or '').strip().lower()
        src = self.cb_source.currentText()
        only_hold = self.chk_hold.isChecked()
        out = []
        for r in self._rows:
            src_name = r.get('source') or ''
            if src == '题库' and src_name in ('', 'ai', 'hold'):
                continue
            if src == 'AI' and src_name != 'ai':
                continue
            if src == 'HOLD' and not r.get('hold'):
                continue
            if only_hold and not r.get('hold'):
                continue
            if kw:
                hay = ' '.join(str(r.get(k, '')) for k in
                               ('num', 'type', 'letters', 'source', 'stem')).lower()
                if kw not in hay:
                    continue
            out.append(r)
        return out

    def _refresh(self):
        rows = self._visible()
        self.table.setRowCount(len(rows))
        t = theme.tokens()
        for i, r in enumerate(rows):
            score = r.get('score')
            cells = [
                str(r.get('num') or '—'),
                r.get('type') or '',
                r.get('letters') or '',
                r.get('source') or '',
                ('%.2f' % float(score)) if isinstance(score, (int, float)) else '—',
                ('%.1f' % float(r.get('elapsed') or 0)),
                '是' if r.get('hold') else '',
                (r.get('stem') or '')[:70],
            ]
            for j, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignCenter if j not in (2, 7) else Qt.AlignLeft)
                if j == 6 and r.get('hold'):
                    item.setForeground(theme_pick(t['warn']))
                elif j == 3:
                    item.setForeground(theme_pick(
                        t['ok'] if r.get('source') not in (None, '', 'ai', 'hold') else t['info']))
                self.table.setItem(i, j, item)
        self.lbl.setText('%d / %d 题' % (len(rows), len(self._rows)))

    # ---- 统计 ----------------------------------------------------------
    def stats(self):
        rows = self._rows
        total = len(rows)
        bank = sum(1 for r in rows if (r.get('source') not in (None, '', 'ai', 'hold')))
        ai = sum(1 for r in rows if r.get('source') == 'ai')
        hold = sum(1 for r in rows if r.get('hold'))
        elapsed = [float(r.get('elapsed') or 0) for r in rows if r.get('elapsed')]
        return {
            'answered': total,
            'bank': bank,
            'ai': ai,
            'hold': hold,
            'rate': (bank / total * 100.0) if total else 0.0,
            'avg': (sum(elapsed) / len(elapsed)) if elapsed else 0.0,
            'total_time': sum(elapsed),
        }

    # ---- 导出 ----------------------------------------------------------
    def export_csv(self, path=None):
        os.makedirs(self.workdir, exist_ok=True)
        path = path or os.path.join(self.workdir, 'history_%s.csv'
                                    % __import__('time').strftime('%Y%m%d'))
        rows = self._visible()
        with open(path, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            w.writerow(['题号', '题型', '答案', '来源', 'score', '耗时s', 'HOLD', '题干'])
            for r in rows:
                score = r.get('score')
                w.writerow([r.get('num'), r.get('type'), r.get('letters'),
                            r.get('source'),
                            ('%.3f' % float(score)) if isinstance(score, (int, float)) else '',
                            ('%.2f' % float(r.get('elapsed') or 0)),
                            'Y' if r.get('hold') else '',
                            r.get('stem') or ''])
        return path

    def refresh_theme(self):
        self._refresh()


def theme_pick(color):
    from PySide6.QtGui import QBrush, QColor
    return QBrush(QColor(color))
