# -*- coding: utf-8 -*-
"""B 层投屏：adb exec-out screenrecord --output-format=h264 直读管道。

为什么留这一层：scrcpy 的 server 需要 push jar 并起 app_process，
某些 ROM（安全策略/容器化）会拒掉；screenrecord 是系统自带二进制，
成功率更高。代价是单段最长 180 秒（系统硬限制），所以要自动续录：
每段 --time-limit=175，EOF 立刻重开，断流窗口 <0.5 秒，肉眼不可见。
"""
import re

import av

from .base import VideoSource
from .scrcpy_src import _split_nals


class RecordSource(VideoSource):
    layer = 'record'

    def __init__(self, adb, cfg, parent=None):
        super().__init__(adb, cfg, parent)
        self.max_size = int(self.cfg.get('max_size') or 1024)
        self.bitrate = int(self.cfg.get('bitrate') or 4000000)
        self._size = None
        self._proc = None

    # ---- 设备尺寸 ------------------------------------------------------
    def _record_size(self):
        """screenrecord 要求偶数宽高；按 max_size 等比缩小，降一半像素就少一半解码开销。"""
        if self._size:
            return self._size
        try:
            out = self.adb.shell('wm size', timeout=10)
        except Exception:                          # noqa: BLE001
            out = ''
        m = re.search(r'(\d+)\s*x\s*(\d+)', out)
        if not m:
            self._size = '720x1608'
            return self._size
        w, h = int(m.group(1)), int(m.group(2))
        scale = min(1.0, float(self.max_size) / max(w, h))
        w, h = int(w * scale) // 2 * 2, int(h * scale) // 2 * 2
        self._size = '%dx%d' % (max(w, 2), max(h, 2))
        return self._size

    # ---- 主流程 --------------------------------------------------------
    def run(self):
        size = self._record_size()
        first_ok = False
        while not self.stopping():
            try:
                if not self._run_once(size, announce=not first_ok):
                    break
                first_ok = True
            except Exception as e:                 # noqa: BLE001
                if not first_ok:
                    self.fail(str(e) or e.__class__.__name__)
                    return
                # 续录出错：等一下重试，避免忙循环打满 adb
                self.msleep(500)
        self._kill()

    def _run_once(self, size, announce):
        cmd = ('exec-out screenrecord --output-format=h264 --bit-rate=%d '
               '--size=%s --time-limit=175 -' % (self.bitrate, size))
        self._proc = proc = self.adb.popen(*cmd.split(' '))
        got_any = False
        codec = av.CodecContext.create('h264', 'r')
        pending = b''
        try:
            while not self.stopping():
                chunk = proc.stdout.read(65536)
                units, pending = _split_nals(pending + chunk)
                if len(pending) > 4 * 1024 * 1024:
                    raise RuntimeError('screenrecord H.264 数据超出单个 NAL 上限')
                if not chunk:
                    if pending:
                        units.append(pending)
                    units.append(b'')
                for unit in units:
                    for packet in codec.parse(unit):
                        for frame in codec.decode(packet):
                            if announce and not self._first_frame_sent:
                                self.started_ok.emit('%s %dx%d' % (self.layer, frame.width, frame.height))
                            self.emit_frame(self.qimage_from_rgb(frame.to_ndarray(format='rgb24')))
                            got_any = True
                if not chunk:
                    break
        finally:
            self._kill()
        if not got_any:
            # 这一轮一帧都没出：刚启动就判失败（让 manager 降级），续录则继续循环
            if announce:
                raise RuntimeError('screenrecord produced no frame')
            self.msleep(400)
        return True

    def stop(self):
        super().stop()
        self._kill()

    def _kill(self):
        p = self._proc
        self._proc = None
        if p is None:
            return
        try:
            p.kill()
            p.wait(timeout=3)
        except Exception:                          # noqa: BLE001
            pass
