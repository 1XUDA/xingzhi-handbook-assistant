# -*- coding: utf-8 -*-
"""投屏源基类：三个实现（scrcpy / screenrecord / screencap）共用一套信号与限速逻辑。

线程模型：
- 每个源是一个 QThread，内部阻塞读流、解码，把 QImage 通过信号抛回主线程。
- QImage 在跨线程传递时只读，Qt 里是隐式共享，不需要加锁。
- 帧率上限由 max_fps 控制：解码比上限快时主动丢帧，避免占满 UI 事件循环。
"""
import time

import numpy as np

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage


class VideoSource(QThread):
    frame_ready = Signal(QImage)
    started_ok = Signal(str)      # 收到首帧后才发，代表这一层真的通了
    failed = Signal(str)          # 该层不可用，manager 立刻降级
    fps_changed = Signal(float)
    log = Signal(str)             # 诊断用：推送结果、服务器 stderr 等

    layer = 'base'

    def __init__(self, adb, cfg, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.cfg = dict(cfg or {})
        self.max_fps = float(self.cfg.get('max_fps') or 30)
        self._stop = False
        self._first_frame_sent = False
        self.last_frame_ts = 0.0
        self.frame_count = 0
        self._fps_window = []
        self._last_emit = 0.0

    # ---- 生命周期 ------------------------------------------------------
    def stop(self):
        self._stop = True

    def stopping(self):
        return self._stop

    # ---- 供子类调用 ----------------------------------------------------
    def emit_frame(self, img):
        """限速 + 统计 + 首帧通知。返回是否真的发出去了。"""
        if self._stop or img is None or img.isNull():
            return False
        now = time.time()
        min_gap = 1.0 / self.max_fps if self.max_fps > 0 else 0.0
        if self._last_emit and (now - self._last_emit) < min_gap * 0.9:
            return False          # 丢帧，保持输出帧率稳定
        self._last_emit = now
        self.last_frame_ts = now
        self.frame_count += 1
        self._fps_window.append(now)
        # 只统计最近 2 秒
        cutoff = now - 2.0
        self._fps_window = [t for t in self._fps_window if t >= cutoff]
        if len(self._fps_window) >= 2:
            span = self._fps_window[-1] - self._fps_window[0]
            if span > 0:
                self.fps_changed.emit((len(self._fps_window) - 1) / span)
        if not self._first_frame_sent:
            self._first_frame_sent = True
            self.layer_ready()
        self.frame_ready.emit(img)
        return True

    def layer_ready(self):
        self.started_ok.emit(self.layer)

    def fail(self, msg):
        if not self._stop:
            self.failed.emit('%s: %s' % (self.layer, msg))

    def say(self, msg):
        """诊断日志：链路出错时能直接看到 adb/服务器原始输出。"""
        self.log.emit('%s | %s' % (self.layer, msg))

    # ---- 工具 ----------------------------------------------------------
    @staticmethod
    def qimage_from_rgb(arr):
        """numpy rgb24 数组 → QImage（必须 copy，否则底层 buffer 释放后画面撕裂）。

        to_ndarray() 给回来的数组可能带行填充（非 C 连续），QImage 构造会抛
        BufferError，所以先 ascontiguousarray 规整一遍。
        """
        arr = np.ascontiguousarray(arr)
        h, w = arr.shape[0], arr.shape[1]
        stride = arr.strides[0]
        img = QImage(arr.data, w, h, stride, QImage.Format_RGB888)
        return img.copy()
