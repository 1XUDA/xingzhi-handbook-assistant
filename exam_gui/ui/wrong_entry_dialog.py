# -*- coding: utf-8 -*-
"""录入错题 → AI 整理 → 写回题库。

用途：题库里没有、或答案错了的题，人工把「题干 + 选项 + 正确答案」录进来，
程序用题库同一套 norm 生成键，再走 learner 的写回流程（备份 + 原子替换 +
export_bank + build_overrides + CSV .bakN）。

AI 只做两件事：校验答案是否与选项文本对得上、补一句依据。它不负责改题库键，
也不直接落盘 —— 落盘永远走 learner，保证和「卷后对答案」同一条安全路径。
"""
import json
import re

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QPushButton,
                               QVBoxLayout)

from . import theme

LETTERS = 'ABCDEFGH'


class AiCheckWorker(QThread):
    done = Signal(str, str, str)      # (答案, 依据, 错误)

    def __init__(self, ai, stem, options, answer, parent=None):
        super().__init__(parent)
        self.ai = ai
        self.stem = stem
        self.options = options
        self.answer = answer

    def run(self):
        try:
            lines = ['题干：%s' % self.stem, '选项：']
            for i, o in enumerate(self.options):
                lines.append('  %s. %s' % (LETTERS[i], o))
            lines.append('考生给的答案：%s' % self.answer)
            lines.append('')
            lines.append('请核对答案，只输出 JSON：'
                         '{"answer":"逐字取自选项的答案文本，多个用|分隔","reason":"30字以内依据"}')
            text = self.ai.stream_chat([
                {'role': 'system',
                 'content': '你是校对员，只做答案与选项文本的映射和条款依据补全，不改题干。'},
                {'role': 'user', 'content': '\n'.join(lines)}])
            obj = _json_of(text) or {}
            self.done.emit(str(obj.get('answer') or ''), str(obj.get('reason') or ''), '')
        except Exception as e:                     # noqa: BLE001
            self.done.emit('', '', str(e))


class WrongEntryDialog(QDialog):
    saved = Signal(dict)

    def __init__(self, bridge, learner_factory, ai, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.learner_factory = learner_factory      # 传入则用它构造 learner
        self.ai = ai
        self.setWindowTitle('录入错题 · 写回题库')
        self.resize(640, 520)
        self._worker = None

        form = QFormLayout()
        self.ed_stem = QPlainTextEdit()
        self.ed_stem.setPlaceholderText('粘贴题干原文（不含题号）')
        self.ed_stem.setFixedHeight(76)
        form.addRow('题干', self.ed_stem)

        self.ed_opts = QPlainTextEdit()
        self.ed_opts.setPlaceholderText('一行一个选项，按屏幕顺序：\n3\n6\n12\n24')
        self.ed_opts.setFixedHeight(110)
        form.addRow('选项', self.ed_opts)

        self.ed_answer = QLineEdit()
        self.ed_answer.setPlaceholderText('字母（C）或选项文本（12），多选用逗号/A、C')
        form.addRow('正确答案', self.ed_answer)

        self.ed_reason = QLineEdit()
        self.ed_reason.setPlaceholderText('依据（可选，AI 可补）')
        form.addRow('依据', self.ed_reason)

        self.lbl = QLabel('—')
        self.lbl.setWordWrap(True)
        self.lbl.setObjectName('hint')

        btns = QDialogButtonBox()
        self.btn_ai = btns.addButton('AI 校验', QDialogButtonBox.ActionRole)
        self.btn_save = btns.addButton('保存到题库', QDialogButtonBox.AcceptRole)
        btns.addButton('取消', QDialogButtonBox.RejectRole)
        self.btn_ai.clicked.connect(self.on_ai)
        self.btn_save.clicked.connect(self.on_save)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.lbl)
        lay.addStretch(1)
        lay.addWidget(btns)
        self.btn_save.setDefault(True)

    # ---- 解析输入 ------------------------------------------------------
    def _options(self):
        return [ln.strip() for ln in self.ed_opts.toPlainText().splitlines() if ln.strip()]

    def _answer_texts(self, options):
        """把用户输入（字母或文本）统一成 “选项文本|选项文本”。"""
        raw = self.ed_answer.text().strip()
        if not raw:
            return '', '答案为空'
        letters = re.findall(r'[A-Ha-h]', raw)
        # 纯字母（允许 A,C / A、C / AC）→ 映射成选项文本
        if letters and re.fullmatch(r'[\sA-Ha-h,，、;；/|]+', raw):
            picked = []
            for ch in letters:
                idx = ord(ch.upper()) - 65
                if idx >= len(options):
                    return '', '字母 %s 超出选项数（%d 项）' % (ch.upper(), len(options))
                picked.append(options[idx])
            return '|'.join(picked), ''
        # 文本：按分隔符切开，逐段与选项比对；对不上就原样保留（判断题等）
        parts = [p.strip() for p in re.split(r'[|｜]', raw) if p.strip()]
        if len(parts) == 1 and len(options) >= 2:
            # 用户可能只写了一整句，看看是不是某个选项的前缀
            hit = next((o for o in options if o == parts[0]), None)
            if hit is None:
                hit = next((o for o in options if parts[0] in o or o in parts[0]), None)
            if hit:
                parts = [hit]
        return '|'.join(parts), ''

    # ---- AI 校验 -------------------------------------------------------
    def on_ai(self):
        stem = self.ed_stem.toPlainText().strip()
        options = self._options()
        if not stem or len(options) < 2:
            self._set('先填题干和至少 2 个选项', '#ef4444')
            return
        if self.ai is None or not getattr(self.ai, 'ready', lambda: False)():
            self._set('AI 未配置，跳过校验', '#f59e0b')
            return
        self._set('AI 校验中…')
        self.btn_ai.setEnabled(False)
        self._worker = AiCheckWorker(self.ai, stem, options, self.ed_answer.text().strip(), self)
        self._worker.done.connect(self._on_ai_done)
        self._worker.start()

    def _on_ai_done(self, answer, reason, err):
        self.btn_ai.setEnabled(True)
        if err:
            self._set('AI 校验失败：%s' % err, '#ef4444')
            return
        if reason and not self.ed_reason.text().strip():
            self.ed_reason.setText(reason)
        if answer:
            opts = self._options()
            letters = re.findall(r'[A-Ha-h]', answer)
            mapped = ''
            if letters and re.fullmatch(r'[\sA-Ha-h,，、;；/|]+', answer):
                idxs = [ord(c.upper()) - 65 for c in letters]
                if all(i < len(opts) for i in idxs):
                    mapped = '|'.join(opts[i] for i in idxs)
            self._set('AI 给出：%s%s'
                      % (mapped or answer,
                         '（与当前填写不同，可自行决定是否采用）'
                         if (mapped or answer) != self.ed_answer.text().strip() else ''),
                      '#22d3ee')
        else:
            self._set('AI 未给出答案，仅补充依据', '#f59e0b')

    # ---- 保存 ----------------------------------------------------------
    def on_save(self):
        stem = self.ed_stem.toPlainText().strip()
        options = self._options()
        if len(stem) < 4:
            self._set('题干太短，先补全', '#ef4444')
            return
        if len(options) < 2:
            self._set('至少填 2 个选项', '#ef4444')
            return
        answer, err = self._answer_texts(options)
        if err:
            self._set(err, '#ef4444')
            return
        key = self.bridge.engine.norm(stem)
        if not key:
            self._set('题干归一化后为空，检查内容', '#ef4444')
            return

        entry = {
            'num': 0,
            'stem': stem,
            'key': key,
            'answer': answer,
            'note': self.ed_reason.text().strip() or '人工录入',
            'opts': options,
        }
        QApplication.setOverrideCursor(QApplication.overrideCursor() or None)
        try:
            learner = self.learner_factory()
            report = learner.write_back([entry], dry_run=False)
        except Exception as e:                     # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, '写回失败', str(e))
            self._set('写回失败：%s' % e, '#ef4444')
            return
        QApplication.restoreOverrideCursor()

        steps = '；'.join(report.get('steps', []))
        if not report.get('written'):
            self._set('未写入（题库里已有同样条目）：%s' % steps, '#f59e0b')
            return
        self._set('已写入：%s' % steps, '#22c55e')
        self.saved.emit(report)
        QMessageBox.information(self, '已写回题库',
                                '答案：%s\n\n%s' % (answer, steps))
        self.accept()

    def _set(self, text, color='#8b949e'):
        # 调用点传的还是色值（历史代码），这里映射成主题状态，浅色主题才不会白底白字
        state = {'#ef4444': 'err', '#f59e0b': 'warn', '#22c55e': 'ok',
                 '#22d3ee': 'info'}.get(color, 'dim')
        self.lbl.setText(text)
        theme.set_state(self.lbl, state)


def _json_of(text):
    start = (text or '').find('{')
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except json.JSONDecodeError:
                    return None
    return None
