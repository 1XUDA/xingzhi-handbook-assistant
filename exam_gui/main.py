# -*- coding: utf-8 -*-
"""入口：python main.py [--config config.json]

运行前确保 adb 在 PATH，且 config.json 里的 serial 是本机那台手机的序列号。
"""
import json
import os
import pathlib
import subprocess
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def silence_child_consoles():
    """让所有子进程不开控制台窗口。

    打包成 --noconsole 后，本进程没有控制台，但每次 subprocess 启动 adb
    都会新建一个 console 窗口 —— 设备轮询 3 秒一次、每题还有 dump/tap，
    于是满屏黑框闪。CREATE_NO_WINDOW 让子进程完全无窗口。
    挂在 subprocess 模块上，一次覆盖 adb.py / exam.py / scrcpy 启动等所有调用。
    """
    if os.name != 'nt':
        return
    create_no_window = 0x08000000          # subprocess.CREATE_NO_WINDOW
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0             # SW_HIDE

    orig_run = subprocess.run
    orig_popen = subprocess.Popen

    def run(*args, **kwargs):
        kwargs.setdefault('creationflags', create_no_window)
        kwargs.setdefault('startupinfo', startupinfo)
        return orig_run(*args, **kwargs)

    class QuietPopen(orig_popen):           # noqa: N801 - 保持原名语义
        def __init__(self, *args, **kwargs):
            kwargs.setdefault('creationflags', create_no_window)
            kwargs.setdefault('startupinfo', startupinfo)
            super().__init__(*args, **kwargs)

    subprocess.run = run
    subprocess.Popen = QuietPopen


silence_child_consoles()

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox

from core.runtime import seed_file, setup_config
from ui import theme
from ui.main_window import MainWindow


def resolve_config(requested):
    """配置只允许读应用目录内的文件，外部路径直接拒绝（避免被改成读任意文件）。

    打包成 onefile 后，随包数据解压到临时目录，所以「应用目录」有两个：
    exe 所在目录（用户可改的那份）与解压目录（包内默认值）。
    """
    roots = {os.path.realpath(runtime_dir())}
    if HERE:
        roots.add(os.path.realpath(HERE))
    real = os.path.realpath(requested)
    if not any(real == r or real.startswith(r + os.sep) for r in roots):
        raise ValueError('config 必须在应用目录内：%s' % real)
    return real


def load_config(requested):
    real = resolve_config(requested)
    cfg = json.loads(pathlib.Path(real).read_text(encoding='utf-8-sig'))
    return setup_config(cfg, runtime_dir(), HERE, getattr(sys, 'frozen', False))


def runtime_dir():
    """打包成 exe 后，配置放在 exe 同目录（可改），没打包时用脚本目录。

    优先 sys.executable（PyInstaller 下是原始 exe 绝对路径）；
    它在个别版本里也可能指向临时目录，所以再用 _MEIPASS 排除法兜底。
    """
    if not (getattr(sys, 'frozen', False) or '__compiled__' in globals()):
        return HERE
    meipass = os.path.realpath(getattr(sys, '_MEIPASS', '') or '')
    for cand in (sys.executable, sys.argv[0] if sys.argv else ''):
        if not cand:
            continue
        d = os.path.dirname(os.path.realpath(cand))
        if meipass and os.path.realpath(d) == meipass:
            continue                      # 这是解压目录，不是 exe 目录
        return d
    return os.path.dirname(os.path.realpath(sys.executable))


def startup_diag(base, requested, note=''):
    """把路径推断结果写到 <exe目录>/work/startup.log，排障用。"""
    try:
        d = os.path.join(base, 'work')
        os.makedirs(d, exist_ok=True)
        pathlib.Path(os.path.join(d, 'startup.log')).write_text(
            'frozen=%r\nexecutable=%r\nargv0=%r\nMEIPASS=%r\nHERE=%r\nbase=%r\n'
            'requested=%r\nexists=%r\n%s\n'
            % (getattr(sys, 'frozen', False), sys.executable,
               sys.argv[0] if sys.argv else '', getattr(sys, '_MEIPASS', ''),
               HERE, base, requested, os.path.isfile(requested), note),
            encoding='utf-8')
    except Exception:                          # noqa: BLE001
        pass


def selftest(base, requested):
    """`ExamAuto.exe --selftest [图片]`：不开界面，逐环验证「能不能读到题」。

    打包版是 windowed，没有控制台，print 无处可去，所以结果同时写进
    <exe目录>/work/selftest.txt。存在的意义：学习通整页在 WebView 里，
    少了 OCR 依赖程序不会报错、只会一路 HOLD，用这个命令能一眼看出缺哪一环。
    """
    import traceback
    lines = []

    def say(msg):
        lines.append(str(msg))

    say('exe      : %s' % sys.executable)
    say('frozen   : %r' % getattr(sys, 'frozen', False))
    say('config   : %s (exists=%r)' % (requested, os.path.isfile(requested)))
    code = 0
    try:
        cfg = load_config(requested)
    except Exception as e:                         # noqa: BLE001
        say('配置读取失败：%s' % e)
        code = 2
        cfg = None

    if cfg:
        say('exam_dir : %s' % (cfg.get('exam_project_dir')))
        # 1) exam.py 能不能挂上、题库能不能读
        bridge = None
        try:
            from core.engine_bridge import EngineBridge
            bridge = EngineBridge(cfg.get('exam_project_dir') or '',
                                  str(cfg.get('serial') or ''), log=say).load()
            say('题库      : %d 条，override %d 条'
                % (len(bridge.bank), len(bridge.overrides)))
        except Exception as e:                     # noqa: BLE001
            say('引擎加载失败：%s' % e)
            code = code or 3
        # 2) OCR 依赖在不在（学习通网页题的命门）
        try:
            import rapidocr_onnxruntime as R
            say('rapidocr : OK  %s' % os.path.dirname(R.__file__))
        except Exception as e:                     # noqa: BLE001
            say('rapidocr : 缺失（%s）→ WebView 题只能 HOLD' % e)
            code = code or 4
        try:
            import onnxruntime as O
            say('ort      : %s  %s' % (O.__version__, O.get_available_providers()))
        except Exception as e:                     # noqa: BLE001
            say('onnxruntime : 缺失（%s）' % e)
            code = code or 5
        # 3) 真跑一次 OCR（给了图片才跑，没图就只证明模型能加载）
        img = sys.argv[sys.argv.index('--selftest') + 1] if len(sys.argv) > \
            sys.argv.index('--selftest') + 1 else ''
        if bridge is not None and img and not img.startswith('-') and os.path.isfile(img):
            try:
                import time as _t
                from core import a11y
                ex = bridge.exam
                ex._load_ocr()                     # 触发模型加载
                o = ex._load_ocr()
                o.SHOT = img                       # 直接吃本地图，不连设备
                t0 = _t.time()
                bs = o.boxes(img)
                rows = a11y.rows_from_bands(o, img, bs)
                for r in rows:
                    if not r['text']:
                        r['text'] = o.reocr_row(r['y'])
                q = o.parse(bs, rows)
                say('OCR      : %.2fs  字符块 %d  %s' % (_t.time() - t0, len(bs), img))
                say('  题号   : %s' % q.get('pos'))
                say('  题型   : %s' % q.get('type'))
                say('  题干   : %s' % (q.get('stem') or '')[:80])
                for r in q.get('options') or []:
                    say('    %s  %s' % (r['letter'], (r['text'] or '')[:40]))
                if not q.get('stem') or len(q.get('options') or []) < 2:
                    say('  → 题干或选项不完整，这张图可能不是答题页')
                    code = code or 6
            except Exception as e:                 # noqa: BLE001
                say('OCR 实跑失败：%s' % e)
                say(traceback.format_exc())
                code = code or 7
        else:
            say('OCR      : 需要有效题图和已加载的引擎')
            code = code or 8

    say('RESULT   : %s' % ('OK' if code == 0 else 'FAIL(%d)' % code))
    text = '\n'.join(lines)
    try:
        os.makedirs(os.path.join(base, 'work'), exist_ok=True)
        pathlib.Path(os.path.join(base, 'work', 'selftest.txt')
                     ).write_text(text, encoding='utf-8')
    except Exception:                              # noqa: BLE001
        pass
    if sys.stdout is not None:                     # 源码运行时也打到控制台
        try:
            sys.stdout.reconfigure(encoding='utf-8')
        except Exception:                          # noqa: BLE001
            pass
        print(text)
    return code


def main():
    base = runtime_dir()
    requested = os.path.join(base, 'config.json')
    note = ''
    if not os.path.isfile(requested):
        try:
            seed_file(pathlib.Path(HERE) / 'config.defaults.json', pathlib.Path(requested))
            note = 'seeded ok'
        except OSError as e:
            note = 'seed failed: %s' % e
    startup_diag(base, requested, note)

    if '--selftest' in sys.argv:
        return selftest(base, requested)

    for i, a in enumerate(sys.argv):
        if a == '--config' and i + 1 < len(sys.argv):
            requested = sys.argv[i + 1]

    # 125%/150% 缩放下不做整数取整，否则控件尺寸被四舍五入后文字被裁（A9）
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)

    app = QApplication(sys.argv[:1])
    # QSettings 默认用组织/应用名定位注册表路径；不设的话分栏比例会写到随机位置
    QCoreApplication.setOrganizationName('ExamAuto')
    QCoreApplication.setApplicationName('ExamAutoLegacy')
    app.setFont(QFont('Microsoft YaHei', 9))

    try:
        real_path = resolve_config(requested)
        cfg = load_config(requested)
    except Exception as e:                        # noqa: BLE001
        QMessageBox.critical(None, '配置读取失败', '%s\n%s' % (requested, e))
        return 1

    theme_name = theme.load_saved((cfg.get('ui') or {}).get('theme') or 'dark')
    theme.apply(app, theme_name)

    win = MainWindow(cfg, real_path)
    win.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
