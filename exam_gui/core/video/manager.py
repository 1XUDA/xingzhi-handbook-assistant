# -*- coding: utf-8 -*-
"""投屏调度：按 fallback_order 逐层试，首帧超时/中途卡死就降级，全部失败后定时重试。

降级判据（三条各自独立）：
  1. 源主动 failed（push 失败、socket 连不上、screenrecord 无帧）
  2. probe_timeout 内没收到首帧
  3. 运行中 stall_timeout 没有新帧（画面冻结，通常是 adb 断线或 server 被杀）

全失败后每 5 秒从第一层重试，插回数据线能自动恢复，不用重启程序。
"""
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

import time

from .record_src import RecordSource
from .scrcpy_src import ScrcpySource
from .screencap_src import ScreencapSource

SOURCES = {
    'scrcpy': ScrcpySource,
    'record': RecordSource,
    'screencap': ScreencapSource,
}


class VideoManager(QObject):
    frame = Signal(QImage)
    layer_changed = Signal(str, str)      # (层名, 详情)  层名为空 = 无投屏
    fps_changed = Signal(float)
    log = Signal(str)

    def __init__(self, adb, cfg, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.cfg = dict(cfg or {})
        self.order = list(self.cfg.get('fallback_order') or ['scrcpy', 'record', 'screencap'])
        fixed = self.cfg.get('layer') or 'auto'
        if fixed != 'auto' and fixed in SOURCES:
            self.order = [fixed]
        self.probe_ms = int(self.cfg.get('probe_timeout_ms') or 6000)
        self.stall_s = float(self.cfg.get('stall_timeout_s') or 8.0)
        self.retry_ms = int(self.cfg.get('retry_ms') or 5000)
        self._idx = 0
        self._src = None
        self._running = False
        self._current = ''
        self._stall_timer = QTimer(self)
        self._stall_timer.setInterval(1000)
        self._stall_timer.timeout.connect(self._check_stall)

    # ---- 对外 ----------------------------------------------------------
    @property
    def current_layer(self):
        return self._current

    def start(self):
        if self._running:
            return
        self._running = True
        self._idx = 0
        self._launch()

    def stop(self):
        self._running = False
        self._stall_timer.stop()
        self._teardown()
        self._current = ''
        self.layer_changed.emit('', 'stopped')

    def reconnect(self):
        """强制重连（B3 的按钮 / 设备热插拔回来时用）。

        与 stop()+start() 的区别：不广播 layer_changed('', 'stopped')，
        界面不会闪一下「无投屏」，重连成功后直接切到新层。
        """
        self.log.emit('强制重连投屏')
        self._stall_timer.stop()
        self._teardown()
        self._running = True
        self._idx = 0
        self._launch()

    def apply_cfg(self, cfg):
        """设置面板改完立刻生效；只有真的变了才重启链路，避免无谓黑屏。"""
        new = dict(cfg or {})
        old_layer = (self.cfg.get('layer') or 'auto')
        old_fps = float(self.cfg.get('max_fps') or 0)
        self.cfg = new
        fixed = new.get('layer') or 'auto'
        order = list(new.get('fallback_order') or ['scrcpy', 'record', 'screencap'])
        if fixed != 'auto' and fixed in SOURCES:
            order = [fixed]
        self.order = order
        self.probe_ms = int(new.get('probe_timeout_ms') or 6000)
        self.stall_s = float(new.get('stall_timeout_s') or 8.0)
        self.retry_ms = int(new.get('retry_ms') or 5000)
        if (fixed != old_layer or float(new.get('max_fps') or 0) != old_fps) \
                and self._running:
            self.reconnect()

    # ---- 内部 ----------------------------------------------------------
    def _launch(self):
        if not self._running:
            return
        if self._idx >= len(self.order):
            self.log.emit('投屏全部失败，5 秒后重试')
            self.layer_changed.emit('', 'all failed')
            QTimer.singleShot(self.retry_ms, self._retry_from_top)
            return
        name = self.order[self._idx]
        cls = SOURCES.get(name)
        if cls is None:
            self._idx += 1
            return self._launch()
        self._teardown()
        src = cls(self.adb, self.cfg, self)
        src.frame_ready.connect(self.frame)
        src.fps_changed.connect(self.fps_changed)
        src.started_ok.connect(self._on_ready)
        src.failed.connect(self._on_failed)
        src.log.connect(self.log)
        self._src = src
        self.log.emit('投屏尝试 %s' % name)
        src.start()
        QTimer.singleShot(self.probe_ms, self._probe)

    def _retry_from_top(self):
        if not self._running:
            return
        self._idx = 0
        self._launch()

    def _on_ready(self, detail):
        if self._src is None:
            return
        self._current = self._src.layer
        self.layer_changed.emit(self._current, detail)
        self.log.emit('投屏就绪：%s' % detail)
        self._stall_timer.start()

    def _on_failed(self, msg):
        if not self._running:
            return
        self.log.emit('投屏失败：%s' % msg)
        self._idx += 1
        self._launch()

    def _probe(self):
        """首帧超时检查：源还活着但没出图，直接降级。"""
        src = self._src
        if not self._running or src is None:
            return
        if not src._first_frame_sent:
            self.log.emit('投屏 %s 首帧超时，降级' % src.layer)
            self._idx += 1
            self._launch()

    def _check_stall(self):
        src = self._src
        if not self._running or src is None or not self._current:
            return
        age = time.time() - (src.last_frame_ts or 0)
        if age > self.stall_s:
            self.log.emit('投屏 %s 断流 %.1fs，降级' % (src.layer, age))
            self._stall_timer.stop()
            self._idx += 1
            self._launch()

    def _teardown(self):
        src = self._src
        self._src = None
        if src is None:
            return
        try:
            src.stop()
            # 必须等线程真的退出：QThread 在运行中被 GC 会直接 abort 整个进程
            if not src.wait(2500):
                src.wait(1500)
        except Exception:                          # noqa: BLE001
            pass
        self._current = ''
