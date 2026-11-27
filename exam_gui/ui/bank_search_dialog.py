# -*- coding: utf-8 -*-
"""题库检索和人工 override。"""
import datetime
import json
import os
import pathlib
import shutil
import tempfile

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from . import theme


def _atomic_json(path, data):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix='.tmp')
    os.close(fd)
    pathlib.Path(tmp).write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                 encoding='utf-8')
    os.replace(tmp, path)


# 题库里的 source 是导出脚本的标记（da/doc/tiku…），直接显示对用户没意义
SRC_LABEL = {'da': '题库', 'doc': '题库', 'tiku': '题库', 'daan': '题库',
             'override': 'override', 'ai-review': '错题回写'}


class BankSearchDialog(QDialog):
    added = Signal(str, str)          # (key, answer)
    log = Signal(str)
    manage_requested = Signal()

    def __init__(self, exam_dir, norm_fn=None, parent=None):
        super().__init__(parent)
        self.exam_dir = exam_dir
        self.norm = norm_fn or (lambda s: ''.join((s or '').split()))
        self.setWindowTitle('题库检索 · 加入 override')
        self.resize(820, 560)
        self._items = []
        self._load()

        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.ed = QLineEdit()
        self.ed.setPlaceholderText('输入题干关键字（2 字以上），回车或边打边筛')
        self.ed.textChanged.connect(self._refresh)
        self.ed.returnPressed.connect(self._refresh)
        row.addWidget(self.ed, 1)
        self.btn_add = QPushButton('加入 override')
        self.btn_add.setObjectName('primary')
        self.btn_add.clicked.connect(self.on_add)
        row.addWidget(self.btn_add)
        manage = QPushButton('题库管理')
        manage.clicked.connect(self.manage_requested)
        row.addWidget(manage)
        lay.addLayout(row)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['题干', '答案', '来源'])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.setColumnWidth(0, 520)
        self.table.setColumnWidth(1, 200)
        self.table.setColumnWidth(2, 90)
        self.table.itemDoubleClicked.connect(lambda _i: self.on_copy())
        lay.addWidget(self.table, 1)

        foot = QHBoxLayout()
        self.lbl = QLabel('共 %d 条' % len(self._items))
        self.lbl.setObjectName('caption')
        foot.addWidget(self.lbl)
        foot.addStretch(1)
        btn_copy = QPushButton('复制答案')
        btn_copy.clicked.connect(self.on_copy)
        foot.addWidget(btn_copy)
        btn_close = QPushButton('关闭')
        btn_close.clicked.connect(self.accept)
        foot.addWidget(btn_close)
        lay.addLayout(foot)

        self._refresh()

    # ---- 载入 ----------------------------------------------------------
    def _load(self):
        bank_path = os.path.join(self.exam_dir, 'out', 'bank.json')
        ovr_build = os.path.join(self.exam_dir, 'out', 'overrides_build.json')
        ovr_src = os.path.join(self.exam_dir, 'overrides.json')
        bank = self._read_json(bank_path)
        ovr = self._read_json(ovr_build)
        ovr_human = self._read_json(ovr_src)
        self._ovr = {self.norm(k): v for k, v in ovr.items() if isinstance(v, dict)}
        self._ovr_src = {self.norm(k): v for k, v in ovr_human.items() if isinstance(v, dict)}
        for key, v in bank.items():
            if not isinstance(v, dict):
                continue
            k = self.norm(v.get('stem') or key)
            ov = self._ovr.get(k) or self._ovr.get(key)
            answer = (ov or {}).get('answer') or v.get('answer') or ''
            raw = 'override' if ov else (v.get('source') or 'bank')
            self._items.append({'key': k, 'stem': v.get('stem') or '', 'answer': answer,
                                'source': raw, 'source_label': SRC_LABEL.get(raw, raw)})
        stems = {i['stem'] for i in self._items}
        for k, v in self._ovr.items():
            if not isinstance(v, dict):
                continue
            stem = v.get('stem') or ''
            if stem and stem in stems:
                continue
            self._items.append({'key': k, 'stem': stem or k, 'answer': v.get('answer') or '',
                                'source': 'override', 'source_label': 'override'})

    @staticmethod
    def _read_json(path):
        if not os.path.isfile(path):
            return {}
        try:
            return json.loads(pathlib.Path(path).read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            return {}

    # ---- 过滤 ----------------------------------------------------------
    def _refresh(self):
        kw = (self.ed.text() or '').strip()
        rows = []
        for it in self._items:
            if kw and kw not in it['stem'] and kw not in it['answer'] \
                    and kw.lower() not in it['stem'].lower():
                continue
            rows.append(it)
            if len(rows) >= 300:
                break
        self.table.setRowCount(len(rows))
        t = theme.tokens()
        for i, it in enumerate(rows):
            for j, text in enumerate((it['stem'], it['answer'],
                                      it.get('source_label') or it['source'])):
                cell = QTableWidgetItem(text)
                cell.setData(Qt.UserRole, it)
                if j == 2:
                    cell.setForeground(QBrush(QColor(t['ok'] if it['source'] == 'override'
                                                     else t['dim'])))
                self.table.setItem(i, j, cell)
        self.lbl.setText('匹配 %d / 共 %d 条' % (len(rows), len(self._items)))

    def _selected(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        cell = self.table.item(row, 0)
        return cell.data(Qt.UserRole) if cell else None

    # ---- 动作 ----------------------------------------------------------
    def on_copy(self):
        it = self._selected()
        if not it:
            return
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(it['answer'])
        self.lbl.setText('已复制答案：%s' % it['answer'][:40])

    def on_add(self):
        it = self._selected()
        if not it:
            QMessageBox.information(self, '加入 override', '先在表里选中一行')
            return
        if it['source'] == 'override':
            QMessageBox.information(self, '加入 override',
                                    '这条已经在 override 里了：\n%s' % it['answer'])
            return
        ok, msg, stamp = self.write_override(it)
        if not ok:
            QMessageBox.critical(self, '写入失败', msg)
            return
        self._refresh()
        QMessageBox.information(self, '已加入 override',
                                '已写入 out/overrides_build.json 与 overrides.json\n'
                                '备份后缀：.bak_%s\n\n下次遇到同一题干会直接命中。' % stamp)

    def write_override(self, it):
        """在人工修正源文件与引擎使用的版本中保存同一条记录。"""
        answer = (it or {}).get('answer') or ''
        if not answer:
            return False, '这条没有答案文本，无法写入', ''
        key = it['key']
        note = '手工检索加入 %s' % datetime.date.today().isoformat()
        ovr_build_path = os.path.join(self.exam_dir, 'out', 'overrides_build.json')
        ovr_src_path = os.path.join(self.exam_dir, 'overrides.json')
        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        try:
            for path in (ovr_build_path, ovr_src_path):
                if os.path.isfile(path):
                    shutil.copy2(path, path + '.bak_' + stamp)
            build = self._read_json(ovr_build_path)
            build[key] = {'answer': answer, 'note': note}
            _atomic_json(ovr_build_path, build)
            src = self._read_json(ovr_src_path)
            src[key] = {'answer': answer, 'note': note}
            _atomic_json(ovr_src_path, src)
        except Exception as e:
            return False, str(e), stamp
        it['source'] = 'override'
        it['source_label'] = 'override'
        self.log.emit('override 已加入：%s → %s（备份 .bak_%s）'
                      % ((it.get('stem') or '')[:24], answer[:24], stamp))
        self.added.emit(key, answer)
        return True, 'ok', stamp
