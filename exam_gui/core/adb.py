# -*- coding: utf-8 -*-
"""ADB 通道：单设备命令执行 + 设备枚举。

设计要点：
1. 所有命令固定带 -s <serial>，本机同时挂着 emulator-5554，不能靠 adb 自动挑设备。
2. MSYS_NO_PATHCONV 统一注入 env：Git Bash 会把 /sdcard/x 改写成 Windows 路径，
   原生 Windows 下该变量无副作用，因此无条件设置最省事。
3. 二进制输出（screencap）走 bytes，文本输出走 decode('utf-8','replace')，
   避免中文设备名/文件名在 GBK 控制台下炸掉。
"""
import os
import shutil
import subprocess

ADB_BIN = shutil.which('adb') or 'adb'
ADB_ENV = dict(os.environ, MSYS_NO_PATHCONV='1')


class AdbError(RuntimeError):
    """adb 调用失败（非零返回或超时）。"""


def list_devices():
    """返回 [(serial, state)]，state 通常是 device / offline / unauthorized。"""
    try:
        out = subprocess.run([ADB_BIN, 'devices'], capture_output=True,
                             timeout=10, env=ADB_ENV)
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows = []
    for line in out.stdout.decode('utf-8', 'replace').splitlines()[1:]:
        line = line.strip()
        if not line or '\t' not in line:
            continue
        serial, state = line.split('\t', 1)
        rows.append((serial.strip(), state.strip()))
    return rows


def reconnect_offline(serial):
    """设备在 USB 上但 adb 没认到时的标准修法：adb reconnect offline。

    实测（RMX3706）：kill-server 无效，reconnect offline 立刻回来。
    """
    try:
        subprocess.run([ADB_BIN, 'reconnect', 'offline'], capture_output=True,
                       timeout=8, env=ADB_ENV)
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        subprocess.run([ADB_BIN, '-s', serial, 'wait-for-device'], capture_output=True,
                       timeout=6, env=ADB_ENV)
    except (OSError, subprocess.TimeoutExpired):
        pass


class Adb:
    def __init__(self, serial, timeout=30):
        self.serial = serial
        self.timeout = timeout

    def _cmd(self, args):
        return [ADB_BIN, '-s', self.serial] + list(args)

    def run(self, *args, timeout=None):
        """文本模式，返回 decode 后的 stdout。失败抛 AdbError。"""
        try:
            r = subprocess.run(self._cmd(args), capture_output=True,
                               timeout=timeout or self.timeout, env=ADB_ENV)
        except subprocess.TimeoutExpired as e:
            raise AdbError('timeout: %s' % ' '.join(map(str, args))) from e
        if r.returncode != 0:
            raise AdbError((r.stderr or r.stdout).decode('utf-8', 'replace').strip()
                           or 'exit %d' % r.returncode)
        return r.stdout.decode('utf-8', 'replace')

    def run_bytes(self, *args, timeout=None):
        """二进制模式（screencap / exec-out），返回 (returncode, stdout_bytes, stderr_text)。"""
        try:
            r = subprocess.run(self._cmd(args), capture_output=True,
                               timeout=timeout or self.timeout, env=ADB_ENV)
        except subprocess.TimeoutExpired as e:
            raise AdbError('timeout: %s' % ' '.join(map(str, args))) from e
        return r.returncode, r.stdout, (r.stderr or b'').decode('utf-8', 'replace')

    def popen(self, *args, bufsize=0):
        """长驻进程（screenrecord 流）用，stdout 是二进制管道。"""
        return subprocess.Popen(self._cmd(args), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, bufsize=bufsize,
                                env=ADB_ENV)

    def shell(self, cmd, timeout=None):
        return self.run('shell', cmd, timeout=timeout)

    def tap(self, x, y):
        return self.shell('input tap %d %d' % (int(x), int(y)))

    def screencap_png(self, timeout=20):
        code, out, err = self.run_bytes('exec-out', 'screencap', '-p', timeout=timeout)
        if code != 0 or not out.startswith(b'\x89PNG'):
            raise AdbError('screencap failed: %s' % (err or 'no png header'))
        return out

    def push(self, local, remote):
        return self.run('push', local, remote, timeout=60)

    def forward(self, local, remote):
        return self.run('forward', local, remote)

    def forward_remove(self, local):
        try:
            self.run('forward', '--remove', local, timeout=10)
        except AdbError:
            pass
