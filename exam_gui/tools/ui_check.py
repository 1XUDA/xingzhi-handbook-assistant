# -*- coding: utf-8 -*-
r"""布局验收：三种分辨率下检查工作区 + 日志区有没有重叠/裁切，并各存一张截图。

用法：
  set QT_QPA_PLATFORM=offscreen
  python tools\ui_check.py

判定项（任一不满足即 FAIL）：
  1. 工作区（题目/投屏/思考流）两两不相交
  2. 状态条在顶部、日志区在底部，两者都不与中间工作区相交
  3. 每个面板的可见高度 >= 200，宽度 >= 200（没被压成一条缝）
  4. 状态条里的按钮全部落在状态条矩形内（没溢出到画面外）
  5. 窗口最小尺寸 1100×700 生效
  6. 分栏比例 saveState/restoreState 往返一致（重启后记得住）
产物： work\shots\ui_<W>x<H>.png
"""
import json
import os
import pathlib
import sys
import time

HERE = os.path.dirname(os.path.realpath(__file__))
APP = os.path.dirname(HERE)
if APP not in sys.path:
    sys.path.insert(0, APP)

from PySide6.QtCore import QCoreApplication, QRect, Qt
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import QApplication

from unittest.mock import patch

from ui import theme
from ui.main_window import MainWindow

SIZES = [(1366, 768), (1920, 1080), (2560, 1440)]
NARROW = [(1100, 700)]        # 最小尺寸：验证按钮确实收进「更多」而不是压字


def rect_of(widget):
    return QRect(widget.mapToGlobal(widget.rect().topLeft()), widget.size())


def wait(app, ms):
    """离屏环境下也要让事件循环真的跑一会儿，否则设备/投屏信号还没回，截图是空壳。"""
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def main():
    cfg = json.loads(pathlib.Path(os.path.join(APP, 'config.json')).read_text(encoding='utf-8'))
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    QCoreApplication.setOrganizationName('ExamAuto')
    # 用独立应用名，避免读到真实用户的窗口/分栏记忆导致测量结果不可复现
    QCoreApplication.setApplicationName('ExamAutoUiCheck')
    for cand in (r'C:\Windows\Fonts\msyh.ttc', r'C:\Windows\Fonts\simhei.ttf'):
        if os.path.isfile(cand):
            QFontDatabase.addApplicationFont(cand)
            break
    app.setFont(QFont('Microsoft YaHei', 9))
    theme.apply(app, 'dark')

    with patch('core.device_monitor.DeviceMonitor.start'):
        win = MainWindow(cfg)
    win.show()
    wait(app, 2500)          # 等设备探测/投屏尝试跑完一轮，截图才是真实首屏

    fails = []
    if win.minimumWidth() != 1100 or win.minimumHeight() != 700:
        fails.append('最小尺寸应为 1100x700，实际 %dx%d'
                     % (win.minimumWidth(), win.minimumHeight()))
    else:
        print('OK   最小尺寸 %dx%d' % (win.minimumWidth(), win.minimumHeight()))

    for w, h in SIZES + NARROW:
        win.split_body.setSizes([480, 800])
        win.split_root.setSizes([560, 210])
        win.resize(w, h)
        wait(app, 500)

        rl, rr = [rect_of(win.split_body.widget(i)) for i in range(2)]
        rs, rt = rect_of(win.status), rect_of(win.tabs)
        win.tabs.setCurrentWidget(win.log_view)
        app.processEvents()

        problems = []
        if rl.intersects(rr):
            problems.append('两栏重叠 %s' % rl.intersected(rr))
        for name, panel in (('投屏', rl), ('题目', rr)):
            if panel.height() < 200:
                problems.append('%s 栏高度只有 %d' % (name, panel.height()))
            if panel.width() < 240:
                problems.append('%s 栏宽度只有 %d' % (name, panel.width()))
        if win.tabs.count() != 3 or win.device_box.width() < 160:
            problems.append('标签或设备选择器缺失')
        if rs.bottom() > rl.top():
            problems.append('状态条压到工作区（%d > %d）' % (rs.bottom(), rl.top()))
        if rt.top() < rl.bottom():
            problems.append('日志区压到工作区（%d < %d）' % (rt.top(), rl.bottom()))
        if rt.height() < 120:
            problems.append('日志区高度只有 %d' % rt.height())

        # 状态条按钮必须整体落在状态条内，否则 1366 下会溢出屏幕右缘
        for btn in win.status.findChildren(type(win.status.btn_start)):
            if not btn.isVisible():
                continue
            rb = QRect(btn.mapTo(win.status, btn.rect().topLeft()), btn.size())
            if rb.right() > win.status.width() + 1:
                problems.append('状态条按钮「%s」溢出（right=%d > %d）'
                                % (btn.text(), rb.right(), win.status.width()))

        # 日志面板：工具条与文本区不能重叠（叠了会把第一行日志切一半）
        lp = win.log_view
        if lp.view.geometry().top() < lp.cb_level.geometry().bottom():
            problems.append('日志文本区压住了工具条（view.top=%d < toolbar.bottom=%d）'
                            % (lp.view.geometry().top(), lp.cb_level.geometry().bottom()))
        if lp.view.viewport().height() < 60:
            problems.append('日志文本区只剩 %d px' % lp.view.viewport().height())
        if win.status.btn_more.isVisible():
            print('     窗口 %dx%d：按钮已收进「更多」' % (w, h))
        elif w < 1230:
            problems.append('窗口 %dx%d 未收起按钮，可能挤压' % (w, h))

        shot = os.path.join(APP, 'work', 'shots', 'ui_%dx%d.png' % (w, h))
        os.makedirs(os.path.dirname(shot), exist_ok=True)
        saved = win.grab().save(shot, 'PNG')
        if problems:
            fails.extend(['%dx%d: %s' % (w, h, p) for p in problems])
            print('FAIL %dx%d 截图=%s' % (w, h, saved))
            for p in problems:
                print('     - %s' % p)
        else:
            print('OK   %dx%d 投屏/题目 %d/%d px，日志区 %d px，截图 %s'
                  % (w, h, rl.width(), rr.width(), rt.height(), saved))

    # --- 分栏记忆往返 ---
    win.resize(1440, 900)
    app.processEvents()
    win.split_body.setSizes([500, 850])
    win._save_splitters()
    before = win.split_body.sizes()
    win.split_body.setSizes([700, 600])
    win._restore_splitters()
    app.processEvents()
    after = win.split_body.sizes()
    if before != after:
        fails.append('分栏比例未记住：%s → %s' % (before, after))
        print('FAIL 分栏记忆 %s → %s' % (before, after))
    else:
        print('OK   分栏比例重启后保持 %s' % after)

    win.close()
    app.processEvents()
    print('UI CHECK %s' % ('FAIL' if fails else 'PASS'))
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
