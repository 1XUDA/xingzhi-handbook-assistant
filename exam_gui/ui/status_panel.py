# -*- coding: utf-8 -*-
"""顶部状态条：设备 / 投屏 / 题号 / 统计 / 操作按钮，三组用竖线隔开（A2）。

窄窗口策略：窗口最小宽度 1100，把 6 个按钮全塞进去在 1100 下必然压字。
所以按宽度分级——空间够就平铺，不够就把次要按钮收进「更多」菜单。
菜单里始终保留全部次要项，避免「收起来的功能找不到」。
"""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QSizePolicy, QToolButton, QWidget)

from . import icons, theme

COLORS = {
    'online': '#22c55e',
    'connecting': '#eab308',
    'offline': '#ef4444',
    'unauthorized': '#ef4444',
    'idle': '#6b7280',
}

INLINE_W = 1230          # 低于这个宽度开始收按钮
COMPACT_W = 1000         # 再低就把统计压成短格式


class Dot(QLabel):
    def __init__(self, size=9):
        super().__init__()
        self.setFixedSize(size, size)
        self.set_state('idle')

    def set_state(self, state):
        c = COLORS.get(state, COLORS['idle'])
        self.setStyleSheet('background:%s;border-radius:%dpx;' % (c, self.width() // 2))


class StatusPanel(QWidget):
    read_clicked = Signal()
    grade_clicked = Signal()
    wrong_clicked = Signal()
    settings_clicked = Signal()
    bank_clicked = Signal()
    reconnect_clicked = Signal()
    start_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    reverse_toggled = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('statusPanel')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(44)
        self._dev_text = '设备 —'
        self._vid_text = '投屏 —'
        self._compact_stats = False
        self._collapsed = False
        self._stats = (0, 0, 0)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(8)
        self._lay = lay

        # --- 组 1：设备 + 投屏 ---
        self.dot_dev = Dot()
        self.lbl_dev = QLabel(self._dev_text)
        self.lbl_dev.setMinimumWidth(70)
        self.dot_vid = Dot()
        self.lbl_vid = QLabel(self._vid_text)
        self.lbl_vid.setMinimumWidth(70)
        self.lbl_fps = QLabel('—')
        self.lbl_fps.setObjectName('mono')
        self.lbl_fps.setFixedWidth(52)
        self.btn_reconnect = QToolButton()
        self.btn_reconnect.setIcon(icons.get('refresh'))
        self.btn_reconnect.setToolTip('强制重连设备并重启投屏（Ctrl+Shift+R）')
        self.btn_reconnect.clicked.connect(self.reconnect_clicked)
        for w in (self.dot_dev, self.lbl_dev, self._sep(), self.dot_vid, self.lbl_vid,
                  self.lbl_fps, self.btn_reconnect):
            lay.addWidget(w)

        lay.addWidget(self._sep())

        # --- 组 2：进度 + 统计 ---
        self.lbl_q = QLabel('第 —/— 题')
        self.lbl_q.setMinimumWidth(96)
        lay.addWidget(self.lbl_q)
        self.chip_bank = self._chip('题库 0')
        self.chip_ai = self._chip('AI 0')
        self.chip_hold = self._chip('HOLD 0')
        for c in (self.chip_bank, self.chip_ai, self.chip_hold):
            lay.addWidget(c)

        lay.addStretch(1)

        # --- 组 3：按钮 ---
        self.chk_reverse = QCheckBox('反控')
        self.chk_reverse.setToolTip('打开后可直接点投屏画面操作手机（答题运行时建议关闭）')
        self.chk_reverse.toggled.connect(self.reverse_toggled)
        lay.addWidget(self.chk_reverse)

        self.btn_read = self._btn('读取当前题', 'read', self.read_clicked, 'Ctrl+R')
        self.btn_grade = self._btn('对答案', 'grade', self.grade_clicked, 'Ctrl+G')
        self.btn_wrong = self._btn('录入错题', 'wrong', self.wrong_clicked, 'Ctrl+W')
        self.btn_bank = self._btn('题库检索', 'search', self.bank_clicked, 'Ctrl+F')
        self.btn_settings = self._btn('AI 设置', 'settings', self.settings_clicked, 'Ctrl+,')

        self.btn_more = QToolButton()
        self.btn_more.setText('更多')
        self.btn_more.setIcon(icons.get('more'))
        self.btn_more.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_more.setPopupMode(QToolButton.InstantPopup)
        self.btn_more.setToolTip('窗口变窄时次要按钮收在这里')
        menu = QMenu(self.btn_more)
        for b, sc in ((self.btn_read, 'Ctrl+R'), (self.btn_grade, 'Ctrl+G'),
                      (self.btn_wrong, 'Ctrl+W'), (self.btn_bank, 'Ctrl+F'),
                      (self.btn_settings, 'Ctrl+,')):
            # 快捷键写在文案里而不 setShortcut：窗口上已有同名 QShortcut，
            # 再注册一次会变成 ambiguous shortcut，两边都不触发
            act = menu.addAction('%s    %s' % (b.text(), sc))
            act.triggered.connect(b.click)
        menu.addSeparator()
        act_rec = menu.addAction('重新连接设备')
        act_rec.triggered.connect(self.reconnect_clicked)
        self.btn_more.setMenu(menu)
        self.btn_more.hide()
        lay.addWidget(self.btn_more)

        self.btn_start = self._btn('开始', 'play', self.start_clicked, 'F5', primary=True)
        self.btn_pause = self._btn('暂停', 'pause', self.pause_clicked, 'F5')
        self.btn_pause.setEnabled(False)
        self.btn_stop = self._btn('停止', 'stop', self.stop_clicked, '')
        self.btn_stop.setEnabled(False)

        self._secondary = (self.btn_read, self.btn_grade, self.btn_wrong,
                           self.btn_bank, self.btn_settings)

    # ---- 构件 ----------------------------------------------------------
    def _btn(self, text, icon, signal, shortcut='', primary=False):
        b = QPushButton(text)
        b.setIcon(icons.get(icon))
        b.setIconSize(icons.pixmap(icon, 16, theme.color('text2')).size())
        if primary:
            b.setObjectName('primary')
        if shortcut:
            b.setToolTip('%s（%s）' % (text, shortcut))
        b.clicked.connect(signal)
        self._lay.addWidget(b)
        return b

    def _chip(self, text):
        lab = QLabel(text)
        lab.setObjectName('chip')
        lab.setAlignment(Qt.AlignCenter)
        lab.setMinimumWidth(52)
        return lab

    @staticmethod
    def _sep():
        f = QFrame()
        f.setFrameShape(QFrame.VLine)
        f.setFixedWidth(1)
        f.setStyleSheet('background:%s;border:none;' % theme.color('border'))
        f.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        return f

    # ---- 更新入口 ------------------------------------------------------
    def set_device(self, state, detail):
        self.dot_dev.set_state(state)
        self._dev_text = '设备 %s' % (detail or '—')
        self.lbl_dev.setToolTip(detail or '')
        self._apply_elide()

    def set_video(self, layer, detail=''):
        if layer:
            self.dot_vid.set_state('online')
            self._vid_text = '投屏 %s' % layer
        else:
            self.dot_vid.set_state('idle')
            self._vid_text = '投屏 —'
        self.lbl_vid.setToolTip(detail or '')
        self._apply_elide()

    def set_fps(self, fps):
        self.lbl_fps.setText('%.0ffps' % fps if fps else '—')

    def set_question(self, idx=None, total=None):
        if idx is None:
            self.lbl_q.setText('第 —/— 题')
        else:
            self.lbl_q.setText('第 %s/%s 题' % (idx, total or '—'))

    def set_stats(self, bank, ai, hold):
        t = theme.tokens()
        self._stats = (bank, ai, hold)
        self.chip_bank.setText('题库 %d' % bank if not self._compact_stats else '库%d' % bank)
        self.chip_ai.setText('AI %d' % ai)
        self.chip_hold.setText('HOLD %d' % hold)
        self.chip_bank.setStyleSheet('color:%s;font-size:11px;' % t['ok'])
        self.chip_ai.setStyleSheet('color:%s;font-size:11px;' % t['info'])
        self.chip_hold.setStyleSheet('color:%s;font-size:11px;' % t['warn'])

    def set_running(self, running):
        self.btn_start.setEnabled(not running)
        self.btn_pause.setEnabled(running)
        self.btn_stop.setEnabled(running)
        self.btn_read.setEnabled(not running)
        # F5 在运行中是「暂停」，按钮文案跟着变，避免按了没反应
        self.btn_start.setText('开始')
        self.btn_pause.setText('暂停')

    def refresh_theme(self):
        for w in self.findChildren(QFrame):
            if w.frameShape() == QFrame.VLine:
                w.setStyleSheet('background:%s;border:none;' % theme.color('border'))
        self._retheme_icons()
        self.set_stats(*self._stats)

    def _retheme_icons(self):
        t = theme.tokens()
        for b, name in ((self.btn_read, 'read'), (self.btn_grade, 'grade'),
                        (self.btn_wrong, 'wrong'), (self.btn_bank, 'search'),
                        (self.btn_settings, 'settings'), (self.btn_start, 'play'),
                        (self.btn_pause, 'pause'), (self.btn_stop, 'stop'),
                        (self.btn_more, 'more'), (self.btn_reconnect, 'refresh')):
            b.setIcon(icons.get(name, t['text2']))

    # ---- 自适应 --------------------------------------------------------
    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._relayout()

    def _relayout(self):
        w = self.width()
        collapsed = w < INLINE_W
        if collapsed != self._collapsed:
            self._collapsed = collapsed
            for b in self._secondary:
                b.setVisible(not collapsed)
            self.btn_more.setVisible(collapsed)
        compact = w < COMPACT_W
        if compact != self._compact_stats:
            self._compact_stats = compact
            self.chip_bank.setMinimumWidth(38 if compact else 52)
            self.chip_hold.setText(self.chip_hold.text())
        self._apply_elide()

    def _apply_elide(self):
        # 标签宽度固定会给布局撑破，这里按可用宽度截断文本
        avail = 108 if self.width() >= COMPACT_W else 78
        for label, text in ((self.lbl_dev, self._dev_text), (self.lbl_vid, self._vid_text)):
            fm = label.fontMetrics()
            label.setText(fm.elidedText(text, Qt.ElideRight, avail))
