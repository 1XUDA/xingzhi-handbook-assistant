# -*- coding: utf-8 -*-
"""A 层投屏：scrcpy-server + adb forward + H.264 裸流解码。

协议（scrcpy-server 2.x，实测 RMX3706 / Android 13）：
    [设备名 64 字节定长][codec 4 字节 "h264"][4 字节][宽 4 字节] 然后 Annex-B H.264
头部长度随版本略有差异，所以这里不按固定偏移切，而是扫第一个起始码
00 00 00 01，之前的字节全部丢弃 —— 换 scrcpy 版本也不会解析错位。

两个必须知道的坑：
1. jar 必须每次用“内容哈希命名”的路径，固定文件名会命中 dalvik-cache 里的旧
   oat，症状是 app_process 直接 SIGABRT 并报 ClassNotFoundException（实测）。
2. adb forward 在 server 还没 listen 时会先接上再立刻断开，必须“连上读不到
   meta 就重连”，连一次判死会误降级。

control=false 是刻意的：不启用 scrcpy 的注入通道，反控统一走 adb input tap，
与答题器同一条点击路径，避免两套坐标互相打架。
"""
import hashlib
import os
import secrets
import pathlib
import socket
import subprocess
import threading
import time

import av

from .base import VideoSource

START_CODE = b'\x00\x00\x00\x01'
START_CODE3 = b'\x00\x00\x01'
MARKER = b'\x00\x00\x01'


def _split_nals(buf):
    """按 00 00 01 切 NAL。返回 (完整 NAL 列表, 末尾未完整的部分)。

    H.264 的 slice 数据里 00 00 01 会被 emulation prevention（00 00 03）转义，
    所以裸扫起始码不会误切。
    """
    pos = []
    i = 0
    while True:
        j = buf.find(MARKER, i)
        if j < 0:
            break
        pos.append(j)
        i = j + 3
    if len(pos) < 2:
        return [], buf
    out = []
    for k in range(len(pos) - 1):
        nal = buf[pos[k]:pos[k + 1]]
        if len(nal) > 4:
            out.append(nal)
    return out, buf[pos[-1]:]


class ScrcpySource(VideoSource):
    layer = 'scrcpy'

    def __init__(self, adb, cfg, parent=None):
        super().__init__(adb, cfg, parent)
        self.port = int(self.cfg.get('forward_port') or 27183)
        self.jar = self.cfg.get('scrcpy_jar') or 'assets/scrcpy-server-v2.7.jar'
        self.version = str(self.cfg.get('scrcpy_version') or '2.7')
        self.max_size = int(self.cfg.get('max_size') or 0)
        self.bitrate = int(self.cfg.get('bitrate') or 8000000)
        self.connect_timeout = float(self.cfg.get('connect_timeout_s') or 6.0)
        self._srv = None
        self._sock = None
        self._forwarded = False
        self.device_name = ''

    # ---- 主流程 --------------------------------------------------------
    def run(self):
        pipe = None
        try:
            self._setup()
            self._sock = self._wait_stream()
        except Exception as e:                      # noqa: BLE001 - 统一转降级信号
            self.fail(str(e) or e.__class__.__name__)
            self._cleanup(None)
            return
        try:
            pipe = self._decode()
        except Exception as e:                      # noqa: BLE001
            self.fail(str(e) or e.__class__.__name__)
        finally:
            self._cleanup(pipe)

    # ---- 准备 ----------------------------------------------------------
    def _local_jar(self):
        jar = self.jar
        if not os.path.isabs(jar):
            jar = os.path.join(os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.realpath(__file__)))), jar)
        if not os.path.isfile(jar):
            raise RuntimeError('jar missing: %s' % jar)
        return jar

    def _remote_jar(self, local):
        """每次启动换一个新路径。

        实测（RMX3706 / Android 13）：app_process 第一次加载会往
        /data/local/tmp/dalvik-cache 写 oat；进程如果被中途杀掉，oat 会残缺，
        之后**同一个路径**再启动就直接 SIGABRT 报 ClassNotFoundException，
        换路径立刻恢复。所以文件名带上内容哈希 + 随机后缀，宁可留几个小文件
        也不能复用路径。
        """
        digest = hashlib.sha256(pathlib.Path(local).read_bytes()).hexdigest()[:10]
        return '/data/local/tmp/scrcpy-%s-%05d.jar' % (digest, secrets.randbelow(100000))

    def _sweep_old_jars(self, keep):
        """清掉上一轮留下的 jar，避免 /data/local/tmp 越堆越多。"""
        try:
            listing = self.adb.shell('ls /data/local/tmp/scrcpy-*.jar 2>/dev/null || true',
                                     timeout=10)
        except Exception:                          # noqa: BLE001
            return
        for line in listing.split():
            if line.endswith('.jar') and line != keep:
                try:
                    self.adb.shell('rm -f %s' % line, timeout=8)
                except Exception:                  # noqa: BLE001
                    pass

    def _setup(self):
        local = self._local_jar()
        remote = self._remote_jar(local)
        try:
            self.adb.shell('pkill -f genymobile[.]scrcpy || true', timeout=8)
        except Exception:                          # noqa: BLE001
            pass
        self.adb.push(local, remote)
        want = os.path.getsize(local)
        st = self.adb.shell('ls -l %s 2>/dev/null || true' % remote, timeout=10).strip()
        if str(want) not in st:
            # 个别 ROM 首推会落空，重推一次再校验
            self.adb.push(local, remote)
            st = self.adb.shell('ls -l %s 2>/dev/null || true' % remote, timeout=10).strip()
        self.say('jar %s (%s)' % (remote, st or 'missing'))
        if str(want) not in st:
            raise RuntimeError('jar 未落盘（期望 %d 字节）' % want)

        self.adb.forward_remove('tcp:%d' % self.port)
        self.adb.forward('tcp:%d' % self.port, 'localabstract:scrcpy')
        self._forwarded = True

        args = ('CLASSPATH=%s app_process / com.genymobile.scrcpy.Server %s '
                'log_level=info tunnel_forward=true audio=false control=false '
                'send_dummy_byte=false send_frame_meta=false '
                'max_fps=%d' % (remote, self.version, int(self.max_fps)))
        if self.max_size > 0:
            # max_size=0 时不传该参数，保持设备原始分辨率（考试文字要看得清）
            args += ' max_size=%d bit_rate=%d' % (self.max_size, self.bitrate)
        # app_process 常驻；stderr 单独抽走，aborted 时才能在日志里看到原因
        self._srv = subprocess.Popen(
            ['adb', '-s', self.adb.serial, 'shell', args],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=dict(os.environ, MSYS_NO_PATHCONV='1'))
        threading.Thread(target=self._drain_server, name='scrcpy-log',
                         daemon=True).start()
        self._sweep_old_jars(remote)

    def _drain_server(self):
        proc = self._srv
        if proc is None or proc.stdout is None:
            return
        try:
            while not self.stopping():
                line = proc.stdout.readline()
                if not line:
                    break
                self.say('server: %s' % line.decode('utf-8', 'replace').strip())
        except Exception:                          # noqa: BLE001
            pass

    # ---- 连接 + 跳过头部 ------------------------------------------------
    def _wait_stream(self):
        waited = 0.0
        last = None
        while waited < self.connect_timeout and not self.stopping():
            sock = None
            try:
                sock = socket.create_connection(('127.0.0.1', self.port), timeout=2.0)
                sock.settimeout(3.0)
                self._skip_header(sock)
                sock.settimeout(None)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                return sock
            except (OSError, RuntimeError) as e:
                last = e
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
            self.msleep(150)
            waited += 0.15
        raise RuntimeError('server 未就绪（%.1fs）：%s' % (self.connect_timeout, last))

    def _skip_header(self, sock):
        """读到达第一个 Annex-B 起始码为止；顺带把设备名解出来做日志。"""
        buf = b''
        while not self.stopping():
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError('socket closed before stream start')
            buf += chunk
            idx = buf.find(START_CODE)
            if idx < 0:
                idx = buf.find(START_CODE3)
            if idx >= 0:
                head = buf[:idx]
                if not self.device_name and len(head) >= 8:
                    name = head[:64].split(b'\x00')[0]
                    self.device_name = name.decode('utf-8', 'replace').strip()
                # 起始码之后的字节不能丢：塞回 socket 不方便，改为挂到实例上
                self._prefetch = buf[idx:]
                self.say('header %d 字节, 设备 %s' % (idx, self.device_name or '?'))
                return
            if len(buf) > 8192:
                raise RuntimeError('未找到 H.264 起始码（头部异常）')

    # ---- 解码 ----------------------------------------------------------
    def _decode(self):
        """不用 av.open：管道不可 seek，libavformat 的探测会失败（实测 Errno 22）。
        这里自己按起始码切 NAL，逐包喂 CodecContext，SPS/PPS 随码流内带。"""
        codec = av.CodecContext.create('h264', 'r')
        buf = getattr(self, '_prefetch', b'')
        self._prefetch = b''
        n_nals = n_frames = n_err = 0
        last_report = time.time()
        while not self.stopping():
            try:
                chunk = self._sock.recv(65536)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            nals, buf = _split_nals(buf)
            for nal in nals:
                n_nals += 1
                try:
                    for frame in codec.decode(av.Packet(nal)):
                        n_frames += 1
                        arr = frame.to_ndarray(format='rgb24')
                        self.emit_frame(self.qimage_from_rgb(arr))
                except av.error.InvalidDataError:
                    n_err += 1          # SPS/PPS 等非图像 NAL，正常现象
                except Exception:       # noqa: BLE001
                    n_err += 1
            if len(buf) > 4 * 1024 * 1024:
                buf = buf[-65536:]      # 异常情况下防止无限增长
            now = time.time()
            if now - last_report >= 2.0:
                self.say('nals=%d frames=%d err=%d buf=%d'
                         % (n_nals, n_frames, n_err, len(buf)))
                last_report = now
        return None

    # ---- 清理 ----------------------------------------------------------
    def _cleanup(self, pipe):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._forwarded:
            self.adb.forward_remove('tcp:%d' % self.port)
            self._forwarded = False
        if self._srv is not None:
            try:
                self._srv.terminate()
                self._srv.wait(timeout=3)
            except Exception:                      # noqa: BLE001
                pass
            self._srv = None
        # app_process 可能比 adb shell 活得久，按类名再清一遍
        try:
            self.adb.shell('pkill -f genymobile[.]scrcpy || true', timeout=8)
        except Exception:                          # noqa: BLE001
            pass
