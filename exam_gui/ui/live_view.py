# -*- coding: utf-8 -*-
"""投屏控件：等比缩放显示 + 叠加层 + 点按反控。

坐标换算两套：
  帧坐标（解码出来的图，可能是 1024 宽）
  设备坐标（input tap 用，1240x2772）
两者比例 = device_w / frame_w，叠加层与点击都要走这个比例，否则点会整体偏。

叠加层只画在控件上，不进帧数据，所以截图/录制永远是干净画面。
所有颜色来自 theme.tokens()，切浅色主题时画面底色与角标一起跟随（A10）。
"""
from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import theme


class LiveView(QWidget):
    tapped = Signal(int, int)          # 已换算成设备坐标
    double_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(240, 420)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self._img = QImage()
        self._device = (1240, 2772)
        self._boxes = []
        self._badge = ''
        self._marker = None
        self._marker_ok = True
        self._reverse = False
        self._fps = 0.0
        self._layer = ''
        self._detail = ''
        self._empty_hint = ''
        self._marker_timer = QTimer(self)
        self._marker_timer.setSingleShot(True)
        self._marker_timer.timeout.connect(self._clear_marker)

    # ---- 数据入口 ------------------------------------------------------
    def set_frame(self, img: QImage):
        self._img = img
        self.update()

    def set_device_size(self, w, h):
        self._device = (max(1, int(w)), max(1, int(h)))

    def set_overlay(self, boxes=None, badge=None):
        if boxes is not None:
            self._boxes = list(boxes)
        if badge is not None:
            self._badge = badge
        self.update()

    def set_status(self, layer='', fps=None, detail=''):
        if layer is not None:
            self._layer = layer
        if fps is not None:
            self._fps = float(fps)
        if detail:
            self._detail = detail
        self.update()

    def set_empty_hint(self, text=''):
        self._empty_hint = text or ''
        self.update()

    def set_reverse(self, on: bool):
        self._reverse = bool(on)
        self.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)
        self.update()

    def refresh_theme(self):
        self.update()

    def mark_options(self, letters, color):
        """按字母给选项框上色：绿=已答、橙=HOLD。"""
        want = set(letters or '')
        for b in self._boxes:
            if (b.get('label') or '') in want:
                b['color'] = color
        self.update()

    def reversal(self):
        return self._reverse

    def current_image(self):
        return self._img

    def mark_tap(self, x, y, ok=True):
        self._marker = (x, y)
        self._marker_ok = ok
        self._marker_timer.start(700)
        self.update()

    def _clear_marker(self):
        self._marker = None
        self.update()

    # ---- 几何换算 ------------------------------------------------------
    def _image_rect(self):
        """图片在控件内的等比放置矩形（letterbox）。"""
        if self._img.isNull():
            return QRectF(0, 0, self.width(), self.height())
        iw, ih = self._img.width(), self._img.height()
        scale = min(self.width() / iw, self.height() / ih)
        w, h = iw * scale, ih * scale
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def _device_to_widget(self, x, y):
        r = self._image_rect()
        dw, dh = self._device
        return QPoint(int(r.x() + x * r.width() / dw), int(r.y() + y * r.height() / dh))

    def _widget_to_device(self, pos):
        r = self._image_rect()
        if r.width() <= 0 or r.height() <= 0:
            return None
        if not r.contains(pos.x(), pos.y()):
            return None
        dw, dh = self._device
        x = (pos.x() - r.x()) * dw / r.width()
        y = (pos.y() - r.y()) * dh / r.height()
        return int(round(x)), int(round(y))

    # ---- 事件 ----------------------------------------------------------
    def mousePressEvent(self, ev):
        if ev.button() != Qt.LeftButton:
            return
        dev = self._widget_to_device(ev.position())
        if dev is None:
            return
        if self._reverse:
            self.tapped.emit(dev[0], dev[1])
        else:
            self.mark_tap(dev[0], dev[1], ok=False)

    def mouseDoubleClickEvent(self, ev):
        self.double_clicked.emit()

    # ---- 绘制 ----------------------------------------------------------
    def paintEvent(self, _ev):
        t = theme.tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor(t['canvas']))

        r = self._image_rect()
        if not self._img.isNull():
            p.drawImage(r, self._img)
            # 细边框：把画面和控件底色区分开，浅色主题下也不会糊成一片
            pen = QPen(QColor(t['border2']))
            pen.setWidth(1)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(r.x() + 0.5, r.y() + 0.5, r.width() - 1, r.height() - 1))
        else:
            self._paint_empty(p, r, t)

        # 选项框：绿=已选/已答，橙=HOLD，蓝=待答
        for b in self._boxes:
            x1, y1 = self._device_to_widget(b['x'], b['y'])
            x2, y2 = self._device_to_widget(b['x'] + b['w'], b['y'] + b['h'])
            pen = QPen(QColor(b.get('color', t['accent'])))
            pen.setWidth(2)
            p.setPen(pen)
            p.drawRoundedRect(QRectF(x1, y1, x2 - x1, y2 - y1), 4, 4)
            label = b.get('label') or ''
            if label:
                p.fillRect(QRect(x1, y1, 18, 18), QColor(b.get('color', t['accent'])))
                p.setPen(QColor('#ffffff'))
                p.drawText(QRect(x1, y1, 18, 18), Qt.AlignCenter, label)

        # 题号气泡
        if self._badge:
            p.setFont(QFont('Microsoft YaHei', 10, QFont.Bold))
            fm = p.fontMetrics()
            w = fm.horizontalAdvance(self._badge) + 16
            box = QRect(int(r.x()) + 8, int(r.y()) + 8, w, 24)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 160))
            p.drawRoundedRect(box, 6, 6)
            p.setPen(QColor('#ffffff'))
            p.drawText(box, Qt.AlignCenter, self._badge)
            p.setBrush(Qt.NoBrush)

        # 右上角角标：层名 · 分辨率 · fps（A4）
        if not self._img.isNull():
            self._paint_corner(p, r, t)

        # 最近一次点击落点
        if self._marker:
            mx, my = self._device_to_widget(*self._marker)
            color = QColor(t['ok']) if self._marker_ok else QColor(t['err'])
            pen = QPen(color)
            pen.setWidth(2)
            p.setPen(pen)
            p.drawEllipse(QPoint(mx, my), 12, 12)
            p.drawLine(mx - 18, my, mx + 18, my)
            p.drawLine(mx, my - 18, mx, my + 18)

        # 左下角反控状态
        p.setFont(QFont('Microsoft YaHei', 8))
        p.setPen(QColor(255, 255, 255, 130) if t['name'] == 'dark' else QColor(0, 0, 0, 110))
        tag = '反控已开（点画面即点手机）' if self._reverse else '反控锁定'
        p.drawText(QRect(int(r.x()) + 8, int(r.bottom()) - 24, int(r.width()) - 16, 18),
                   Qt.AlignLeft | Qt.AlignVCenter, tag)
        p.end()

    def _paint_corner(self, p, r, t):
        layer = self._layer or '—'
        size = '%d×%d' % (self._img.width(), self._img.height())
        fps = '%.0ffps' % self._fps if self._fps else '—'
        text = '%s · %s · %s' % (layer, size, fps)
        p.setFont(QFont('Consolas', 8))
        fm = p.fontMetrics()
        w = fm.horizontalAdvance(text) + 14
        box = QRect(int(r.right()) - w - 8, int(r.y()) + 8, w, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 150) if t['name'] == 'dark' else QColor(255, 255, 255, 210))
        p.drawRoundedRect(box, 5, 5)
        p.setPen(QColor(230, 230, 230) if t['name'] == 'dark' else QColor(40, 44, 52))
        p.drawText(box, Qt.AlignCenter, text)
        p.setBrush(Qt.NoBrush)

    def _paint_empty(self, p, r, t):
        """无信号引导（A4）：只说「等待投屏…」用户不知道下一步做什么。"""
        pen = QPen(QColor(t['border2']))
        pen.setWidth(1)
        pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(r.x() + 6, r.y() + 6, r.width() - 12, r.height() - 12), 8, 8)

        p.setFont(QFont('Microsoft YaHei', 12, QFont.Bold))
        p.setPen(QColor(t['text2']))
        title_rect = QRect(int(r.center().x()) - 160, int(r.center().y()) - 66, 320, 24)
        p.drawText(title_rect, Qt.AlignCenter, '无投屏信号')

        p.setFont(QFont('Microsoft YaHei', 9))
        p.setPen(QColor(t['dim']))
        lines = ['① 检查 USB 线是否插紧，手机上是否点了「允许 USB 调试」',
                 '② 点顶部「重新连接」，程序也会每 5 秒自动重试',
                 '③ 首次连接需要 adb devices 能看到这台设备']
        y = int(r.center().y()) - 34
        for line in lines:
            p.drawText(QRect(int(r.center().x()) - 220, y, 440, 22),
                       Qt.AlignCenter, line)
            y += 22
        if self._empty_hint:
            p.setPen(QColor(t['warn']))
            p.drawText(QRect(int(r.center().x()) - 220, y + 6, 440, 22),
                       Qt.AlignCenter, self._empty_hint)
