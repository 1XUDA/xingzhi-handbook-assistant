# -*- coding: utf-8 -*-
"""设备在线监控：3 秒一轮，掉线自动 reconnect。

状态机：
  online       adb devices 里能找到且 state=device
  connecting   连续 1 次找不到，正在 reconnect（黄灯）
  offline      连续 miss_threshold 次找不到（红灯）
  unauthorized USB 调试未授权（红，提示去手机上点允许）

只做“发现 + 自动 reconnect”，不碰驱动、不重启 adb server ——
实测 kill-server 反而更慢，reconnect offline 才是有效手段。
"""
from PySide6.QtCore import QThread, Signal

import threading

from .adb import list_devices, reconnect_offline


class DeviceMonitor(QThread):
    inventory = Signal(list)
    changed = Signal(bool, str, str)   # (是否在线, 状态名, 详情)

    def __init__(self, serial, interval_s=3.0, miss_threshold=2, parent=None):
        super().__init__(parent)
        self.serial = serial
        self.interval = float(interval_s)
        self.miss_threshold = int(miss_threshold)
        self._stop = False
        self._miss = 0
        self._last_state = None
        self._devices = None
        self._kick = threading.Event()
        # 单独的唤醒事件：stop() 用它打断轮询间的等待，不必干等满一个 interval
        self._wake = threading.Event()

    def stop(self):
        self._stop = True
        self._wake.set()

    def request_reconnect(self):
        """界面上的「重新连接」：不等下一轮轮询，立刻重连并重新广播状态。

        用 Event 而不是直接调 adb：monitor 是独立线程，从主线程调 adb 会阻塞界面。
        """
        self._kick.set()
        self._wake.set()

    def run(self):
        while not self._stop:
            if self._kick.is_set():
                self._kick.clear()
                if self.serial:
                    reconnect_offline(self.serial)
                self._last_state = None          # 强制下一轮重新 emit，界面能立刻刷新
            state, detail = self._probe()
            if (state, detail) != self._last_state:
                self._last_state = (state, detail)
                self.changed.emit(state == 'online', state, detail)
            # 用 Event.wait 代替 msleep：stop() 立刻唤醒，关窗口时不会卡一个轮询周期。
            # 一次 _probe 最坏要 24s（adb devices 10s + reconnect 8s + wait-for-device 6s），
            # 只靠 msleep 的话 stop() 后线程还要多活一轮，QThread 析构会 abort 整个进程。
            self._wake.wait(self.interval)
            self._wake.clear()

    def _probe(self):
        if self._stop:
            # 已经要求退出：不要再发两三条 adb，否则线程要多挂 14 秒
            return 'offline', 'stopping'
        devices = list_devices()
        if devices != self._devices:
            self._devices = devices
            self.inventory.emit(devices)
        if not self.serial:
            return 'offline', '请选择 ADB 设备'
        devices = dict(devices)
        st = devices.get(self.serial)
        if st == 'device':
            self._miss = 0
            return 'online', self.serial
        if st in ('offline', 'unauthorized'):
            self._miss += 1
            if st == 'unauthorized':
                return 'unauthorized', '手机未授权 USB 调试'
            # offline 也算“看得见”，先 reconnect 再判死
            if self._stop:                       # list_devices 可能已经耗掉几秒，这里再确认一次
                return 'offline', 'stopping'
            reconnect_offline(self.serial)
            return 'connecting', 'offline，重连中'
        self._miss += 1
        if self._miss <= 1 and not self._stop:
            reconnect_offline(self.serial)
            return 'connecting', '掉线，reconnect 中'
        return 'offline', '未发现 %s' % self.serial
