# -*- coding: utf-8 -*-
"""C 层投屏：screencap -p 轮询，2.5fps。

前两层都挂掉时才用：只够看清界面有没有翻页、选项有没有勾上，
不追求流畅。单帧 200KB 左右，400ms 一帧，USB 带宽不是问题。
"""
import time

from PySide6.QtGui import QImage

from .base import VideoSource


class ScreencapSource(VideoSource):
    layer = 'screencap'

    def __init__(self, adb, cfg, parent=None):
        super().__init__(adb, cfg, parent)
        self.interval = float(self.cfg.get('screencap_interval_s') or 0.4)
        self._announced = False

    def run(self):
        fails = 0
        while not self.stopping():
            t0 = time.time()
            try:
                png = self.adb.screencap_png(timeout=20)
                img = QImage.fromData(png, 'PNG')
                if img.isNull():
                    raise RuntimeError('decode png failed')
                if not self._announced:
                    self._announced = True
                    self.started_ok.emit('%s %dx%d' % (self.layer, img.width(), img.height()))
                self.emit_frame(img)
                fails = 0
            except Exception as e:                 # noqa: BLE001
                fails += 1
                if fails >= 3 and not self._announced:
                    self.fail(str(e) or e.__class__.__name__)
                    return
            # 扣除本轮耗时，保持固定节奏
            rest = self.interval - (time.time() - t0)
            if rest > 0:
                self.msleep(int(rest * 1000))
