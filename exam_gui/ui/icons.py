# -*- coding: utf-8 -*-
"""矢量图标：用 QPainter 画字形，再打包成多尺寸 QIcon。

为什么不放 png：125%/150% 缩放下位图图标必然糊或裁切（A9 的验收点）。
同一个字形按 16/20/24/32/48/64 各渲染一遍交给 QIcon，Qt 会按实际 DPR 挑最大
可用的一张，缩放时不会重新采样小图。

颜色跟主题走：调用方传 tokens()['text'] 之类，缓存键里带上色值，
切主题后自动重画。
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QIcon, QPainter, QPainterPath, QPen,
                           QPixmap, QPolygonF)

SIZES = (16, 20, 24, 32, 48, 64)
_cache = {}


def _pen(p, color, w):
    pen = QPen(QColor(color))
    pen.setWidthF(w)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    return pen


def _glyph_play(p, s, c):
    _pen(p, c, s * 0.0)
    p.setBrush(QColor(c))
    p.drawPolygon(QPolygonF([QPointF(s * 0.32, s * 0.22), QPointF(s * 0.32, s * 0.78),
                             QPointF(s * 0.78, s * 0.5)]))


def _glyph_pause(p, s, c):
    p.setBrush(QColor(c))
    _pen(p, c, 0)
    w = s * 0.14
    p.drawRoundedRect(QRectF(s * 0.3, s * 0.24, w, s * 0.52), 1.5, 1.5)
    p.drawRoundedRect(QRectF(s * 0.56, s * 0.24, w, s * 0.52), 1.5, 1.5)


def _glyph_stop(p, s, c):
    p.setBrush(QColor(c))
    _pen(p, c, 0)
    p.drawRoundedRect(QRectF(s * 0.3, s * 0.3, s * 0.4, s * 0.4), 2, 2)


def _glyph_read(p, s, c):
    _pen(p, c, s * 0.07)
    p.drawRoundedRect(QRectF(s * 0.24, s * 0.16, s * 0.52, s * 0.68), 2.5, 2.5)
    for i, y in enumerate((0.36, 0.5, 0.64)):
        p.drawLine(QPointF(s * 0.35, s * y), QPointF(s * (0.65 if i < 2 else 0.55), s * y))


def _glyph_grade(p, s, c):
    _pen(p, c, s * 0.07)
    path = QPainterPath()
    path.moveTo(s * 0.28, s * 0.52)
    path.lineTo(s * 0.44, s * 0.68)
    path.lineTo(s * 0.74, s * 0.32)
    p.drawPath(path)


def _glyph_wrong(p, s, c):
    _pen(p, c, s * 0.07)
    path = QPainterPath()
    path.moveTo(s * 0.24, s * 0.74)
    path.lineTo(s * 0.3, s * 0.54)
    path.lineTo(s * 0.66, s * 0.18)
    path.lineTo(s * 0.82, s * 0.34)
    path.lineTo(s * 0.46, s * 0.7)
    path.closeSubpath()
    p.drawPath(path)


def _glyph_settings(p, s, c):
    _pen(p, c, s * 0.07)
    r = s * 0.16
    p.drawEllipse(QPointF(s * 0.5, s * 0.5), r, r)
    import math
    for i in range(8):
        a = math.pi * 2 * i / 8
        x1, y1 = s * 0.5 + math.cos(a) * s * 0.27, s * 0.5 + math.sin(a) * s * 0.27
        x2, y2 = s * 0.5 + math.cos(a) * s * 0.37, s * 0.5 + math.sin(a) * s * 0.37
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))


def _glyph_more(p, s, c):
    p.setBrush(QColor(c))
    _pen(p, c, 0)
    for x in (0.32, 0.5, 0.68):
        p.drawEllipse(QPointF(s * x, s * 0.5), s * 0.055, s * 0.055)


def _glyph_refresh(p, s, c):
    """双向箭头而不是圆弧箭头：16px 下圆弧+箭头必然糊成一个「C」，
    两条直线段加两个三角头在任何尺寸都能看清，语义是「换一条链路重试」。"""
    _pen(p, c, s * 0.09)
    p.drawLine(QPointF(s * 0.16, s * 0.34), QPointF(s * 0.70, s * 0.34))
    p.drawLine(QPointF(s * 0.84, s * 0.66), QPointF(s * 0.30, s * 0.66))
    p.setBrush(QColor(c))
    p.setPen(Qt.NoPen)
    p.drawPolygon(QPolygonF([QPointF(s * 0.70, s * 0.22), QPointF(s * 0.90, s * 0.34),
                             QPointF(s * 0.70, s * 0.46)]))
    p.drawPolygon(QPolygonF([QPointF(s * 0.30, s * 0.54), QPointF(s * 0.10, s * 0.66),
                             QPointF(s * 0.30, s * 0.78)]))


def _glyph_device(p, s, c):
    _pen(p, c, s * 0.07)
    p.drawRoundedRect(QRectF(s * 0.32, s * 0.14, s * 0.36, s * 0.72), s * 0.09, s * 0.09)
    p.drawLine(QPointF(s * 0.44, s * 0.76), QPointF(s * 0.56, s * 0.76))


def _glyph_video(p, s, c):
    _pen(p, c, s * 0.07)
    p.drawRoundedRect(QRectF(s * 0.14, s * 0.26, s * 0.52, s * 0.44), 2.5, 2.5)
    path = QPainterPath()
    path.moveTo(s * 0.68, s * 0.4)
    path.lineTo(s * 0.86, s * 0.3)
    path.lineTo(s * 0.86, s * 0.7)
    path.lineTo(s * 0.68, s * 0.6)
    p.drawPath(path)


def _glyph_search(p, s, c):
    _pen(p, c, s * 0.08)
    p.drawEllipse(QPointF(s * 0.44, s * 0.44), s * 0.22, s * 0.22)
    p.drawLine(QPointF(s * 0.61, s * 0.61), QPointF(s * 0.82, s * 0.82))


def _glyph_export(p, s, c):
    _pen(p, c, s * 0.08)
    p.drawLine(QPointF(s * 0.5, s * 0.16), QPointF(s * 0.5, s * 0.6))
    p.drawLine(QPointF(s * 0.34, s * 0.45), QPointF(s * 0.5, s * 0.62))
    p.drawLine(QPointF(s * 0.66, s * 0.45), QPointF(s * 0.5, s * 0.62))
    path = QPainterPath()
    path.moveTo(s * 0.2, s * 0.72)
    path.lineTo(s * 0.2, s * 0.84)
    path.lineTo(s * 0.8, s * 0.84)
    path.lineTo(s * 0.8, s * 0.72)
    p.drawPath(path)


def _glyph_clear(p, s, c):
    _pen(p, c, s * 0.08)
    p.drawLine(QPointF(s * 0.3, s * 0.3), QPointF(s * 0.7, s * 0.7))
    p.drawLine(QPointF(s * 0.7, s * 0.3), QPointF(s * 0.3, s * 0.7))


def _glyph_theme(p, s, c):
    _pen(p, c, s * 0.08)
    p.drawEllipse(QPointF(s * 0.5, s * 0.5), s * 0.3, s * 0.3)
    p.setBrush(QColor(c))
    p.setPen(Qt.NoPen)
    path = QPainterPath()
    path.moveTo(s * 0.5, s * 0.2)
    path.arcTo(QRectF(s * 0.2, s * 0.2, s * 0.6, s * 0.6), 90, -180)
    path.closeSubpath()
    p.drawPath(path)


def _glyph_alert(p, s, c):
    _pen(p, c, s * 0.08)
    p.drawEllipse(QPointF(s * 0.5, s * 0.5), s * 0.3, s * 0.3)
    p.drawLine(QPointF(s * 0.5, s * 0.34), QPointF(s * 0.5, s * 0.55))
    p.setBrush(QColor(c))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(s * 0.5, s * 0.66), s * 0.045, s * 0.045)


def _glyph_check(p, s, c):
    _glyph_grade(p, s, c)


def _glyph_info(p, s, c):
    _pen(p, c, s * 0.08)
    p.drawEllipse(QPointF(s * 0.5, s * 0.5), s * 0.3, s * 0.3)
    p.drawLine(QPointF(s * 0.5, s * 0.46), QPointF(s * 0.5, s * 0.66))
    p.setBrush(QColor(c))
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(s * 0.5, s * 0.36), s * 0.04, s * 0.04)


def _glyph_send(p, s, c):
    _pen(p, c, s * 0.07)
    path = QPainterPath()
    path.moveTo(s * 0.18, s * 0.3)
    path.lineTo(s * 0.82, s * 0.5)
    path.lineTo(s * 0.18, s * 0.7)
    path.lineTo(s * 0.3, s * 0.5)
    path.closeSubpath()
    p.drawPath(path)


def _glyph_history(p, s, c):
    _pen(p, c, s * 0.08)
    p.drawEllipse(QPointF(s * 0.5, s * 0.5), s * 0.3, s * 0.3)
    p.drawLine(QPointF(s * 0.5, s * 0.32), QPointF(s * 0.5, s * 0.52))
    p.drawLine(QPointF(s * 0.5, s * 0.52), QPointF(s * 0.64, s * 0.6))


_GLYPHS = {
    'play': _glyph_play, 'pause': _glyph_pause, 'stop': _glyph_stop,
    'read': _glyph_read, 'grade': _glyph_grade, 'wrong': _glyph_wrong,
    'settings': _glyph_settings, 'more': _glyph_more, 'refresh': _glyph_refresh,
    'device': _glyph_device, 'video': _glyph_video, 'search': _glyph_search,
    'export': _glyph_export, 'clear': _glyph_clear, 'theme': _glyph_theme,
    'alert': _glyph_alert, 'check': _glyph_check, 'info': _glyph_info,
    'send': _glyph_send, 'history': _glyph_history,
}


def pixmap(name, size, color):
    """单个尺寸的位图：按 1x 逻辑尺寸画，再交给 QIcon 组合。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    fn = _GLYPHS.get(name)
    if fn is not None:
        fn(p, float(size), color)
    p.end()
    pm.setDevicePixelRatio(1.0)
    return pm


def get(name, color='#c9d1d9'):
    key = (name, color)
    if key in _cache:
        return _cache[key]
    icon = QIcon()
    for s in SIZES:
        icon.addPixmap(pixmap(name, s, color))
    _cache[key] = icon
    return icon


def clear_cache():
    _cache.clear()
