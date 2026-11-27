"""内置题库与本地题库的差异预览。"""
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)
from core.bank import storage_key


def read_bank(path):
    value = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('题库格式错误')
    return value


def save_bank(path, data):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent, suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class BankManageDialog(QDialog):
    changed = Signal()

    def __init__(self, exam_dir, norm, parent=None):
        super().__init__(parent)
        self.path = Path(exam_dir) / 'out' / 'bank.json'
        self.norm = norm
        self.rows = []
        self.digest = ''
        self.setWindowTitle('题库管理')
        self.resize(920, 560)
        root = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setWordWrap(True)
        root.addWidget(self.info)
        actions = QHBoxLayout()
        for title, action in (('预览内置题库更新', self.preview),
                              ('合并勾选题目', self.merge),
                              ('恢复上次合并前的题库', self.restore)):
            button = QPushButton(title)
            button.clicked.connect(action)
            actions.addWidget(button)
        actions.addStretch()
        root.addLayout(actions)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['选择', '题干', '选项', '内置答案', '本地状态'])
        for column, width in enumerate((50, 260, 280, 180, 250)):
            self.table.setColumnWidth(column, width)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        root.addWidget(self.table)
        button = QPushButton('关闭')
        button.clicked.connect(self.accept)
        root.addWidget(button, alignment=Qt.AlignRight)
        self.refresh()

    def refresh(self):
        try:
            count = len(read_bank(self.path))
            stamp = datetime.fromtimestamp(self.path.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')
            self.info.setText('题库 %d 条  |  最近修改 %s\\n%s' % (count, stamp, self.path))
        except (ValueError, OSError) as exc:
            self.info.setText('读取题库失败：%s' % exc)

    def preview(self):
        root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
        default = root / 'extract_defaults' / 'out' / 'bank.json'
        if not default.is_file() and not getattr(sys, 'frozen', False):
            default = root.parent / 'extract' / 'out' / 'bank.json'
        try:
            raw = self.path.read_bytes()
            current = json.loads(raw)
            defaults = read_bank(default)
            overrides_path = self.path.parent / 'overrides_build.json'
            overrides = read_bank(overrides_path) if overrides_path.is_file() else {}
            override_keys = {self.norm(k) for k in overrides}
            self.rows = []
            self.digest = hashlib.sha256(raw).hexdigest()
            self.table.setRowCount(0)
            for entry in defaults.values():
                if not all(entry.get(k) for k in ('stem', 'opts', 'answer', 'type')):
                    continue
                key = storage_key(current, entry['stem'], entry['opts'], self.norm)
                previous = current.get(key)
                if previous and set(previous.get('answer', '').split('|')) == set(entry['answer'].split('|')):
                    continue
                state = '新增' if previous is None else '答案不同：' + previous.get('answer', '')
                if self.norm(entry['stem']) in override_keys:
                    state += '；已有 override'
                self.rows.append((key, entry))
                index = self.table.rowCount()
                self.table.insertRow(index)
                check = QTableWidgetItem()
                check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                check.setCheckState(Qt.Unchecked)
                self.table.setItem(index, 0, check)
                for col, value in enumerate((entry['stem'], '\\n'.join(entry['opts']),
                                             entry['answer'], state), 1):
                    cell = QTableWidgetItem(value)
                    cell.setToolTip(value)
                    self.table.setItem(index, col, cell)
            QMessageBox.information(self, '预览完成', '发现 %d 条差异，请核对并勾选。' % len(self.rows))
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, '预览失败', str(exc))

    def merge(self):
        selected = [row for i, row in enumerate(self.rows)
                    if self.table.item(i, 0).checkState() == Qt.Checked]
        if not selected:
            QMessageBox.information(self, '未选择', '请先勾选需要合并的题目。')
            return
        if QMessageBox.question(self, '确认合并', '合并 %d 条，并备份当前题库？' % len(selected)) != QMessageBox.Yes:
            return
        try:
            raw = self.path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != self.digest:
                raise ValueError('题库已变化，请重新预览')
            data = json.loads(raw)
            for key, entry in selected:
                data[key] = entry
            backup = self.path.with_name(self.path.name + '.merge_backup_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
            with backup.open('xb') as stream:
                stream.write(raw)
            if self.path.read_bytes() != raw:
                raise ValueError('题库已变化，请重新预览')
            save_bank(self.path, json.dumps(data, ensure_ascii=False, indent=1).encode('utf-8'))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '合并失败', str(exc))
            return
        self.rows = []
        self.table.setRowCount(0)
        self.refresh()
        self.changed.emit()
        QMessageBox.information(self, '合并完成', '已合并 %d 条，备份于 %s' % (len(selected), backup.name))

    def restore(self):
        backups = sorted(self.path.parent.glob(self.path.name + '.merge_backup_*'))
        if not backups:
            QMessageBox.information(self, '无备份', '尚无内置题库合并备份。')
            return
        if QMessageBox.question(self, '确认恢复', '恢复最近一次合并前的题库？当前题库会另存备份。') != QMessageBox.Yes:
            return
        try:
            old = backups[-1].read_bytes()
            if not isinstance(json.loads(old), dict):
                raise ValueError('备份格式错误')
            current = self.path.read_bytes()
            backup = self.path.with_name(self.path.name + '.before_restore_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
            with backup.open('xb') as stream:
                stream.write(current)
            save_bank(self.path, old)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '恢复失败', str(exc))
            return
        self.rows = []
        self.table.setRowCount(0)
        self.refresh()
        self.changed.emit()
        QMessageBox.information(self, '恢复完成', '恢复前题库已备份为 %s' % backup.name)
