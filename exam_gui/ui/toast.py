# -*- coding: utf-8 -*-
"""顶部轻提示（toast）：非阻断错误的统一出口。

设计取舍（A7）：只有需要人工决策的事件才配模态框（AI 失败 / HOLD），
其余「投屏降级、截图失败、导出成功」这类信息用 3 秒淡出的浮动条，
不抢焦点、不需要点「确定」。

实现上不用 QPropertyAnimation 动 geometry（会触发父控件重排），
只动 QGraphicsOpacityEffect 的 opacity，配合 fixed position 定位，
对主窗口布局零影响。
"""
from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QTimer
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QWidget

from . import theme

_MAX_W = 620


class Toast(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('toast')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setMaximumWidth(_MAX_W - 70)
        lay.addWidget(self.icon, 0, Qt.AlignTop)
        lay.addWidget(self.text, 1)
        self.effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.effect)
        self.effect.setOpacity(0.0)
        self._fade = QPropertyAnimation(self.effect, b'opacity', self)
        self._fade.setDuration(180)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self.hide()

    def style_for(self, level):
        t = theme.tokens()
        fg = {'ok': t['ok'], 'warn': t['warn'], 'err': t['err']}.get(level, t['accent_text'])
        self.setStyleSheet(
            'QFrame#toast { background:%s; border:1px solid %s; border-left:3px solid %s;'
            ' border-radius:6px; }' % (t['elevated'], t['border2'], fg))
        self.text.setStyleSheet('color:%s;' % t['text'])
        from . import icons
        self.icon.setPixmap(icons.pixmap(
            {'ok': 'check', 'warn': 'alert', 'err': 'alert'}.get(level, 'info'), 16, fg))

    def show_text(self, text, level, hold_ms):
        self._level = level
        self.style_for(level)
        self.text.setText(text)
        self.adjustSize()
        w = min(_MAX_W, max(220, self.sizeHint().width()))
        self.setFixedWidth(w)
        self.adjustSize()
        self._reposition()
        self.show()
        self.raise_()
        self._fade.stop()
        self._fade.setStartValue(self.effect.opacity())
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self.fade_out)
        self._hold.start(hold_ms)

    def fade_out(self):
        self._fade.stop()
        self._fade.setStartValue(self.effect.opacity())
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._maybe_hide)
        self._fade.start()

    def _maybe_hide(self):
        try:
            self._fade.finished.disconnect(self._maybe_hide)
        except (RuntimeError, TypeError):
            pass
        if self.effect.opacity() < 0.05:
            self.hide()

    def _reposition(self):
        parent = self.parentWidget()
        if parent is None:
            return
        y = getattr(self, 'top_offset', 58)
        x = max(8, (parent.width() - self.width()) // 2)
        self.move(QPoint(x, y))


class ToastManager:
    def __init__(self, parent, top_offset=58):
        self.parent = parent
        self.toast = Toast(parent)
        self.toast.top_offset = top_offset
        self._pending = None

    def show(self, text, level='info', hold_ms=3000):
        self.toast.show_text(text, level, hold_ms)

    def restyle(self):
        """切主题时重上一遍色，否则浅色主题下飘出来还是深色卡片。"""
        level = getattr(self.toast, '_level', 'info')
        self.toast.style_for(level)

    def reposition(self):
        if self.toast.isVisible():
            self.toast._reposition()
