# -*- coding: utf-8 -*-
"""答题工作台，复用题目、投屏、决策、日志与历史组件。"""
import os
import re
import time

from PySide6.QtCore import QSettings, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QLabel, QMainWindow, QMessageBox, QProgressBar, QPushButton,
                               QSplitter, QTabWidget, QVBoxLayout, QWidget)

from core.adb import Adb
from core.deepseek import DeepSeek
from core.device_monitor import DeviceMonitor
from core.engine_bridge import EngineBridge
from core.grader import Grader, find_log
from core.learner import Learner
from core.runtime import ai_key, write_config
from core.screen import Screen
from core.search import SearchIndex
from core.session import Session
from core.solver import Solver
from core.video.manager import VideoManager
from ui import theme
from ui.bank_search_dialog import BankSearchDialog
from ui.history_panel import HistoryPanel
from ui.live_view import LiveView
from ui.log_panel import LogPanel
from ui.question_panel import QuestionPanel
from ui.settings_dialog import SettingsDialog
from ui.stats_dialog import StatsDialog
from ui.status_panel import StatusPanel
from ui.think_view import ThinkView
from ui.toast import ToastManager
from ui.wrong_entry_dialog import WrongEntryDialog

COLOR_IDLE = '#3b82f6'
COLOR_OK = '#22c55e'
COLOR_HOLD = '#f59e0b'
ALL_LETTERS = 'ABCDEFGH'


def _title(text):
    lbl = QLabel(text)
    lbl.setObjectName('sectionTitle')
    return lbl


class DumpWorker(QThread):
    """读屏是阻塞 adb 调用（1-3 秒），放后台线程，避免界面卡死。"""
    done = Signal(dict)
    error = Signal(str)

    def __init__(self, screen, parent=None):
        super().__init__(parent)
        self.screen = screen

    def run(self):
        try:
            self.done.emit(self.screen.read_question())
        except Exception as e:                     # noqa: BLE001
            self.error.emit(str(e) or e.__class__.__name__)


class TapWorker(QThread):
    """单次 input tap，短命线程，点完即退。"""
    def __init__(self, adb, x, y, parent=None):
        super().__init__(parent)
        self.adb, self.x, self.y = adb, x, y

    def run(self):
        try:
            self.adb.tap(self.x, self.y)
        except Exception:                          # noqa: BLE001
            pass


class OcrWarmWorker(QThread):
    def __init__(self, bridge, parent=None):
        super().__init__(parent)
        self.bridge = bridge

    def run(self):
        try:
            self.bridge.prewarm_ocr()
        except Exception as exc:
            self.bridge.log('OCR 预热失败，首次读题时会重试：%s' % exc)


class MainWindow(QMainWindow):
    background_log = Signal(str)

    def __init__(self, cfg, cfg_path=None):
        super().__init__()
        self.cfg = cfg
        self.cfg_path = cfg_path or os.path.join(os.path.dirname(os.path.dirname(
            os.path.realpath(__file__))), 'config.json')
        self.serial = cfg.get('serial') or ''
        self.workdir = os.path.join(os.path.dirname(os.path.realpath(self.cfg_path)), 'work')
        os.makedirs(self.workdir, exist_ok=True)
        os.makedirs(os.path.join(self.workdir, 'shots'), exist_ok=True)
        os.makedirs(os.path.join(self.workdir, 'logs'), exist_ok=True)

        self.setWindowTitle('浙师大行知学生手册自动化答题程序')
        self.setMinimumSize(1100, 700)
        self.resize(1440, 900)

        self.adb = Adb(self.serial)
        self.screen = Screen(self.adb, self.workdir,
                             cfg.get('exam_project_dir') or '.')
        self.video = VideoManager(self.adb, cfg.get('video') or {}, self)
        self.session = Session(self.workdir)

        self.bridge = None
        self.solver = None
        self.search = None
        self.ai = None
        self.runner = None
        self._stats = {'bank': 0, 'ai': 0, 'hold': 0}
        self._last_payload = None
        self._pending_decision = None
        self._question = None
        self._ocr_workers = []
        self._dump_worker = None
        self._tap_workers = []
        self._fs_dialog = None
        self._fs_view = None
        self._resume_from = None
        self._device_online = False
        self._closing = False
        self._settings = QSettings()

        self._build_ui()
        self.background_log.connect(self._log, Qt.QueuedConnection)
        self._wire()
        self._shortcuts()
        self._start_device_monitor()
        self._restore_splitters()

        # 等主窗口真正显示后再弹恢复提示，避免和首帧投屏抢时间
        QTimer.singleShot(700, self._check_resume)
        QTimer.singleShot(1200, self._check_env)

    # ---- 界面 ----------------------------------------------------------
    def _build_ui(self):
        central = QWidget()
        central.setObjectName('workbench')
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        name = QLabel('浙师大行知学生手册自动化答题程序')
        name.setObjectName('workspaceTitle')
        header.addWidget(name)
        header.addStretch(1)
        self.lbl_run_state = QLabel('等待连接')
        self.lbl_run_state.setObjectName('workspaceState')
        header.addWidget(self.lbl_run_state)
        self.device_box = QComboBox()
        self.device_box.setAccessibleName('ADB 设备')
        self.device_box.setMinimumWidth(192)
        self.device_box.addItem('选择 ADB 设备', '')
        self.device_box.activated.connect(self._switch_device)
        header.addWidget(self.device_box)
        root.addLayout(header)

        self.status = StatusPanel()
        root.addWidget(self.status)

        self.split_body = QSplitter(Qt.Horizontal)
        self.split_body.setChildrenCollapsible(False)
        self.split_body.setHandleWidth(8)

        preview = QWidget()
        preview.setObjectName('workspaceCard')
        pv = QVBoxLayout(preview)
        pv.setContentsMargins(12, 8, 12, 12)
        bar = QHBoxLayout()
        bar.addWidget(_title('设备投屏'))
        bar.addStretch(1)
        self.btn_shot = QPushButton('截图')
        self.btn_full = QPushButton('全屏')
        self.btn_full.setToolTip('F11 进入 / Esc 退出')
        bar.addWidget(self.btn_shot)
        bar.addWidget(self.btn_full)
        pv.addLayout(bar)
        self.live = LiveView()
        pv.addWidget(self.live, 1)
        self.split_body.addWidget(preview)

        question = QWidget()
        question.setObjectName('workspaceCard')
        qv = QVBoxLayout(question)
        qv.setContentsMargins(16, 10, 16, 12)
        qv.setSpacing(8)
        qhead = QHBoxLayout()
        qhead.addWidget(_title('当前题目'))
        qhead.addStretch(1)
        self.lbl_pace = QLabel('')
        self.lbl_pace.setObjectName('mono')
        qhead.addWidget(self.lbl_pace)
        qv.addLayout(qhead)
        self.progress = QProgressBar()
        self.progress.setAccessibleName('当前题号进度')
        self.progress.setTextVisible(False)
        self.progress.setMaximumHeight(4)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        qv.addWidget(self.progress)
        self.qpanel = QuestionPanel()
        qv.addWidget(self.qpanel, 1)
        self.split_body.addWidget(question)

        self.split_body.setStretchFactor(0, 37)
        self.split_body.setStretchFactor(1, 63)
        self.split_body.setSizes([480, 800])

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        activity = QWidget()
        activity.setObjectName('workspaceCard')
        av = QVBoxLayout(activity)
        av.setContentsMargins(8, 0, 8, 8)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.btn_think_clear = QPushButton('清空')
        self.btn_think_clear.setObjectName('ghost')
        self.btn_think_clear.clicked.connect(lambda: self.think.clear())
        actions.addWidget(self.btn_think_clear)
        av.addLayout(actions)
        self.think = ThinkView()
        av.addWidget(self.think, 1)
        self.activity = activity
        self.log_view = LogPanel(self.workdir)
        self.history = HistoryPanel(self.workdir)
        self.tabs.addTab(activity, '决策过程')
        self.tabs.addTab(self.log_view, '运行日志')
        self.tabs.addTab(self.history, '答题历史')
        self.tabs.setMinimumHeight(155)

        self.split_root = QSplitter(Qt.Vertical)
        self.split_root.setChildrenCollapsible(False)
        self.split_root.setHandleWidth(8)
        self.split_root.addWidget(self.split_body)
        self.split_root.addWidget(self.tabs)
        self.split_root.setStretchFactor(0, 1)
        self.split_root.setStretchFactor(1, 0)
        self.split_root.setSizes([580, 220])
        root.addWidget(self.split_root, 1)
        self.setCentralWidget(central)
        self.toast = ToastManager(self, top_offset=96)

    # ---- 接线 ----------------------------------------------------------
    def _wire(self):
        self.video.frame.connect(self._on_frame)
        self.video.layer_changed.connect(self._on_layer)
        self.video.fps_changed.connect(self._on_fps)
        self.video.log.connect(self._log)

        self.status.read_clicked.connect(self.read_question)
        self.status.grade_clicked.connect(self.on_grade)
        self.status.settings_clicked.connect(self.on_settings)
        self.status.wrong_clicked.connect(self.on_wrong_entry)
        self.status.bank_clicked.connect(self.on_bank_search)
        self.status.reconnect_clicked.connect(self.reconnect_device)
        self.status.start_clicked.connect(self.on_start)
        self.status.pause_clicked.connect(self.on_pause)
        self.status.stop_clicked.connect(self.on_stop)
        self.status.reverse_toggled.connect(self._on_reverse)

        self.live.tapped.connect(self._on_tap)
        self.live.double_clicked.connect(self.toggle_fullscreen)
        self.btn_shot.clicked.connect(self.save_shot)
        self.btn_full.clicked.connect(self.toggle_fullscreen)

    def _shortcuts(self):
        """A8：快捷键集中在窗口上，弹窗里也能用（QShortcut 默认 WindowShortcut）。"""
        def add(seq, fn):
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(fn)
            return sc

        self._sc = [
            add('F5', self.toggle_run),
            add('Ctrl+R', self.read_question),
            add('Ctrl+G', self.on_grade),
            add('Ctrl+W', self.on_wrong_entry),
            add('Ctrl+,', self.on_settings),
            add('Ctrl+F', self.on_bank_search),
            add('F11', self.toggle_fullscreen),
            add('Ctrl+L', self.log_view.clear),
            add('Ctrl+Shift+R', self.reconnect_device),
        ]

    # ---- 主题 ----------------------------------------------------------
    def apply_theme(self, name=None):
        theme.apply(QApplication.instance(), name)
        for w in (self.status, self.qpanel, self.think, self.live,
                  self.log_view, self.history):
            try:
                w.refresh_theme()
            except Exception:                      # noqa: BLE001
                pass
        self.toast.restyle()

    # ---- 分栏记忆 ------------------------------------------------------
    def _restore_splitters(self):
        for key, sp in (('workspace/split_body', self.split_body),
                        ('workspace/split_root', self.split_root)):
            state = self._settings.value(key)
            if state is not None:
                try:
                    sp.restoreState(state)
                except Exception:                  # noqa: BLE001
                    pass

    def _save_splitters(self):
        self._settings.setValue('workspace/split_body', self.split_body.saveState())
        self._settings.setValue('workspace/split_root', self.split_root.saveState())

    # ---- 设备 / 投屏 ---------------------------------------------------
    def _start_device_monitor(self):
        self.monitor = DeviceMonitor(self.serial)
        self.monitor.changed.connect(self._on_device)
        self.monitor.inventory.connect(self._update_devices)
        self.monitor.start()

    def _update_devices(self, devices):
        self.device_box.blockSignals(True)
        self.device_box.clear()
        self.device_box.addItem('选择 ADB 设备', '')
        forbidden = set(self.cfg.get('forbidden_serials') or ())
        for serial, state in devices:
            if serial not in forbidden:
                self.device_box.addItem('%s · %s' % (serial, state), serial)
        if self.serial and self.device_box.findData(self.serial) < 0:
            self.device_box.addItem('%s · 未连接' % self.serial, self.serial)
        self.device_box.setCurrentIndex(max(0, self.device_box.findData(self.serial)))
        self.device_box.blockSignals(False)
        if not self.serial and len(devices) == 1 and devices[0][0] not in forbidden:
            self.device_box.setCurrentIndex(1)
            self._switch_device(1)

    def _switch_device(self, index):
        serial = self.device_box.itemData(index) or ''
        if not serial or serial == self.serial or (self.runner and self.runner.isRunning()):
            self.device_box.setCurrentIndex(max(0, self.device_box.findData(self.serial)))
            return
        self.video.stop()
        self._device_online = False
        self.serial = self.adb.serial = self.monitor.serial = serial
        self.cfg['serial'] = serial
        self.bridge = None
        self.solver = None
        self.lbl_run_state.setText('正在连接')
        self.monitor.request_reconnect()
        try:
            write_config(self.cfg_path, self.cfg)
        except OSError as exc:
            self._log('无法保存设备选项：%s' % exc)

    def _on_device(self, online, state, detail):
        if self._closing or (online and detail != self.serial):
            return
        self.status.set_device(state, detail)
        self._log('设备 %s：%s' % ('在线' if online else state, detail))
        self._device_online = online
        if not (self.runner and self.runner.isRunning()):
            self.lbl_run_state.setText('设备就绪' if online else '等待连接')
        if online:
            w, h = self.screen.device_size()
            self.live.set_device_size(w, h)
            self.live.set_empty_hint('')
            if not self.video._running:
                self._start_video()
            elif not self.video.current_layer:
                # 掉线时链路已降级到底，设备回来要主动重建，而不是等下一次超时
                self.video.reconnect()
            self.qpanel.set_hint(None)
        else:
            if self.runner and self.runner.isRunning():
                self.runner.request_pause()
            self.live.set_empty_hint('设备当前不可见：%s' % (detail or state))
            if state == 'unauthorized':
                self.qpanel.set_hint('手机未授权 USB 调试：在手机上点「允许」后会自动恢复。',
                                     'warn')
            elif state == 'offline':
                self.qpanel.set_hint('设备掉线：检查数据线后点「重新连接」，程序也会自动重试。',
                                     'warn', '重新连接', self.reconnect_device)

    def _start_video(self):
        self.video.start()

    def reconnect_device(self):
        if not self.serial:
            self.device_box.showPopup()
            return
        self.toast.show('正在重新连接设备与投屏…', 'info', 2000)
        self._log('手动重连：adb reconnect + 重启投屏链路')
        try:
            self.monitor.request_reconnect()
        except Exception as e:                     # noqa: BLE001
            self._log('重连请求失败：%s' % e)
        self.video.reconnect()

    def _on_frame(self, img: QImage):
        self.live.set_frame(img)
        if self._fs_view is not None:
            self._fs_view.set_frame(img)

    def _on_layer(self, layer, detail):
        self.status.set_video(layer, detail)
        self.live.set_status(layer=layer or '', detail=detail)
        if self._fs_view is not None:
            self._fs_view.set_status(layer=layer or '', detail=detail)
        if not layer:
            self._log('投屏无信号：%s' % (detail or ''))

    def _on_fps(self, fps):
        self.status.set_fps(fps)
        self.live.set_status(fps=fps)
        if self._fs_view is not None:
            self._fs_view.set_status(fps=fps)

    def _on_reverse(self, on):
        self.live.set_reverse(on)
        if self._fs_view is not None:
            self._fs_view.set_reverse(on)
        self._log('反控 %s' % ('已开启（点画面即点手机）' if on else '已锁定'))

    def _on_tap(self, x, y):
        if not self._device_online or (self.runner and self.runner.isRunning()):
            return
        self.live.mark_tap(x, y, ok=True)
        t = TapWorker(self.adb, x, y, self)
        t.finished.connect(lambda: self._reap(t))
        self._tap_workers.append(t)
        t.start()
        self._log('反控点击 (%d, %d)' % (x, y))

    def _reap(self, worker):
        if worker in self._tap_workers:
            self._tap_workers.remove(worker)

    # ---- 引擎 ----------------------------------------------------------
    def _ensure_engine(self):
        if self.bridge is not None:
            return True
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.bridge = EngineBridge(self.cfg.get('exam_project_dir') or '.',
                                       self.serial, log=self.background_log.emit).load()
            worker = OcrWarmWorker(self.bridge, self)
            self._ocr_workers.append(worker)
            worker.finished.connect(lambda: self._ocr_workers.remove(worker))
            worker.start()
            ai_cfg = dict(self.cfg.get('ai') or {})
            ai_cfg['api_key'] = ai_key(ai_cfg)
            self.ai = DeepSeek(ai_cfg)
            scfg = dict(self.cfg.get('search') or {})
            files = [os.path.join(self.cfg.get('exam_project_dir') or '.', rel)
                     for rel in (scfg.get('files') or [])]
            self.search = SearchIndex(files, min_len=12)
            if scfg.get('enabled', True):
                self.search.load()
                self._log('检索语料：%d 行' % len(self.search.lines))
            self.solver = Solver(self.ai, self.search,
                                 {'min_confidence': ai_cfg.get('min_confidence', 0.3),
                                  'use_search': ai_cfg.get('use_search', True)},
                                 log=self.background_log.emit)
            ok, detail = self.ai.probe()
            self.think.add('引擎就绪：题库 %d 条，override %d 条；DeepSeek %s（%s）'
                           % (len(self.bridge.bank), len(self.bridge.overrides),
                              '就绪' if ok else '不可用', detail),
                           'bank' if ok else 'hold', '引擎')
            if not ok:
                self.qpanel.set_hint('AI 不可用（%s）：题库未命中的题会暂停等你处理。'
                                     % detail, 'warn', '去设置', self.on_settings)
            self._log('DeepSeek %s（%s）' % ('就绪' if ok else '不可用', detail))
            return True
        except Exception as e:                     # noqa: BLE001
            self._log('引擎加载失败：%s' % e)
            QMessageBox.critical(self, '引擎加载失败', str(e))
            self.bridge = None
            return False
        finally:
            QApplication.restoreOverrideCursor()

    # ---- 首次运行检查 --------------------------------------------------
    def _check_env(self):
        ai_cfg = dict(self.cfg.get('ai') or {})
        key = ai_key(ai_cfg)
        if not key:
            self.qpanel.set_hint('还没配 DeepSeek API Key：题库未命中的题会暂停等你手动处理。',
                                 'warn', '去设置', self.on_settings)
            self.toast.show('未配置 API Key —— 题库以外的题会停下来等你', 'warn', 4200)
        elif not self._device_online:
            self.qpanel.set_hint('设备未连接：插好数据线并在手机上允许 USB 调试，'
                                 '程序每 3 秒自动重试。', 'warn', '重新连接', self.reconnect_device)
        else:
            self.qpanel.set_hint(None)

    # ---- 崩溃恢复 ------------------------------------------------------
    def _check_resume(self):
        info = self.session.resume_info()
        if not info:
            return
        nxt, done = info
        box = QMessageBox(self)
        box.setWindowTitle('未完成会话')
        box.setText('检测到上一次没跑完的会话：\n已答 %d 题，记录停在第 %d 题。\n'
                    '要从第 %d 题继续吗？' % (done, nxt - 1, nxt))
        btn_yes = box.addButton('从第 %d 题继续' % nxt, QMessageBox.AcceptRole)
        btn_no = box.addButton('忽略并清空', QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is btn_yes:
            self._resume_from = nxt
            for row in self.session.rows():
                self.history.add_row(row)
            st = self.history.stats()
            self._stats = {'bank': st['bank'], 'ai': st['ai'], 'hold': st['hold']}
            self.status.set_stats(self._stats['bank'], self._stats['ai'], self._stats['hold'])
            self.think.add('恢复会话：已答 %d 题，将从第 %d 题继续（屏幕题号不同则按屏幕走）'
                           % (done, nxt), 'info', '恢复')
            self.toast.show('已恢复上次会话：第 %d 题' % nxt, 'ok')
        else:
            self.session.clear()
            self._log('已清空未完成会话')

    # ---- 录入错题 ------------------------------------------------------
    def on_wrong_entry(self):
        if not self._ensure_engine():
            return
        exam_dir = self.cfg.get('exam_project_dir') or '.'

        def factory():
            return Learner(self.ai if self.ai and self.ai.ready() else None,
                           exam_dir, log=self._log,
                           norm_fn=self.bridge.engine.norm)

        dlg = WrongEntryDialog(self.bridge, factory, self.ai, self)
        dlg.saved.connect(lambda rep: self._log('错题已写回：%s' % rep.get('steps')))
        dlg.exec()

    # ---- 题库检索 ------------------------------------------------------
    def on_bank_search(self):
        if self.runner and self.runner.isRunning():
            self.toast.show('请停止答题后再编辑题库', 'warn')
            return
        if not self._ensure_engine():
            return
        dlg = BankSearchDialog(self.cfg.get('exam_project_dir') or '.',
                               norm_fn=self.bridge.engine.norm, parent=self)
        dlg.log.connect(self._log)
        dlg.added.connect(self._reload_overrides)
        dlg.manage_requested.connect(self.on_bank_manage)
        dlg.exec()

    def on_bank_manage(self):
        from ui.bank_manage_dialog import BankManageDialog
        dialog = BankManageDialog(self.cfg.get('exam_project_dir') or '.',
                                  self.bridge.engine.norm, self)
        def reload_bank():
            self.bridge._bank = self.bridge.engine.load_bank()
            self._log('题库已重载，共 %d 条' % len(self.bridge.bank))
        dialog.changed.connect(reload_bank)
        dialog.exec()

    def _reload_overrides(self, key, answer):
        try:
            self.bridge._ovr = self.bridge.engine.load_overrides()
            self._log('override 已重载（%d 条）' % len(self.bridge._ovr))
            self.toast.show('override 已生效：%s' % answer[:24], 'ok')
        except Exception as exc:
            self._log('override 重载失败：%s' % exc)

    def on_settings(self):
        dlg = SettingsDialog(self.cfg, self.cfg_path, self)
        dlg.saved.connect(self._apply_cfg)
        dlg.exec()

    def _apply_cfg(self, cfg):
        """保存后立刻生效：主题、投屏参数、DeepSeek 客户端都重建。"""
        old_theme = theme.current_name()
        self.cfg = cfg
        ai_cfg = dict(cfg.get('ai') or {})
        ai_cfg['api_key'] = ai_key(ai_cfg)
        try:
            self.ai = DeepSeek(ai_cfg)
            if self.solver is not None:
                self.solver.ai = self.ai
                self.solver.min_conf = float(ai_cfg.get('min_confidence') or 0.3)
                self.solver.use_search = bool(ai_cfg.get('use_search', True))
            ok, detail = self.ai.probe()
            self.think.add('AI 配置已更新：%s / %s · %s'
                           % (ai_cfg.get('model'),
                              'Key ' + ('已填' if ai_cfg.get('api_key') else '空'),
                              '连接正常' if ok else ('连接失败：' + detail)),
                           'ai' if ok else 'error', '设置')
            if ok:
                self.qpanel.set_hint(None)
        except Exception as e:                     # noqa: BLE001
            self._log('AI 配置应用失败：%s' % e)

        vid = dict(cfg.get('video') or {})
        try:
            self.video.apply_cfg(vid)
        except Exception as e:                     # noqa: BLE001
            self._log('投屏设置应用失败：%s' % e)
        ui = dict(cfg.get('ui') or {})
        new_theme = ui.get('theme') or theme.current_name()
        if new_theme != old_theme:
            self.apply_theme(new_theme)
            self._log('主题切换为 %s' % new_theme)
        self.status.chk_reverse.setChecked(bool(ui.get('reverse_default')))
        self.toast.show('设置已保存', 'ok')

    # ---- 答题 ----------------------------------------------------------
    def toggle_run(self):
        if self.runner is not None and self.runner.isRunning():
            self.on_pause()
        else:
            self.on_start()

    def on_start(self):
        if self.runner is not None and self.runner.isRunning():
            return
        if not self._device_online:
            self.toast.show('设备未连接：先插好数据线、允许 USB 调试', 'err', 4000)
            self.qpanel.set_hint('设备未连接，无法开始答题。插好后点「重新连接」。',
                                 'err', '重新连接', self.reconnect_device)
            return
        if not self._ensure_engine():
            return
        if not self.video._running:
            self._start_video()
        from core.runner import AnswerRunner
        acfg = dict(self.cfg.get('answer') or {})
        self.runner = AnswerRunner(self.bridge, self.solver, acfg,
                                   limit=acfg.get('limit') or 200, parent=self,
                                   session=self.session, start_num=self._resume_from,
                                   paper='exam-%s' % time.strftime('%Y%m%d'))
        self.runner.q_started.connect(self._on_q_started)
        self.runner.decided.connect(self._on_decided)
        self.runner.tapped.connect(self._on_tapped)
        self.runner.answered.connect(self._on_answered)
        self.runner.held.connect(self._on_held)
        self.runner.ai_step.connect(lambda s: self.think.add(s, 'search', '检索'))
        self.runner.ai_token.connect(self._on_ai_token)
        self.runner.paused.connect(self._on_paused)
        self.runner.log.connect(self._log)
        self.runner.finished_all.connect(self._on_finished)
        if self._resume_from:
            self.think.add('从第 %d 题继续（屏幕题号不一致时按屏幕走）'
                           % self._resume_from, 'info', '恢复')
        self.status.set_running(True)
        self.device_box.setEnabled(False)
        self.lbl_run_state.setText('答题运行中')
        self.think.add('开始答题：题库优先，未命中转 DeepSeek', 'info', '启动')
        self.qpanel.set_hint(None)
        self.tabs.setCurrentWidget(self.activity)
        self.runner.start()

    def on_pause(self):
        if getattr(self, '_paused_for_user', False):
            self._continue_run()
            return
        if self.runner is not None and self.runner.isRunning():
            self.runner.request_pause()
            self._log('已请求暂停（当前题完成后停）')
            self.toast.show('已请求暂停：当前题跑完就停', 'info')
        else:
            self.video.stop()
            self.status.set_running(False)
            self._log('已暂停：投屏已停')

    def on_stop(self):
        if self.runner is not None and self.runner.isRunning():
            self.runner.stop()
            self._log('已请求停止…')
            self.lbl_run_state.setText('正在停止')
        self.video.stop()
        self.status.set_running(False)

    # ---- runner 信号 ---------------------------------------------------
    def _on_q_started(self, d):
        self._pending_decision = None
        self.progress.setRange(0, d.get('total') or 1)
        self.progress.setValue(d.get('num') or 0)
        num, total = d.get('num'), d.get('total')
        if num:
            self.status.set_question(num, total)
        self.think.add('Q%s [%s] %s' % (num, d.get('type') or '?', d.get('stem') or ''),
                       'info', '读题')
        self._render_question(d)

    def _render_question(self, d, answer='', source='', confidence=None):
        self._last_payload = d
        self.qpanel.set_question(d, answer, source, confidence)
        boxes = []
        bounds = d.get('bounds') or []
        for i, b in enumerate(bounds):
            boxes.append({'x': 32, 'y': max(0, (b.get('y') or 0) - 100), 'w': 1176,
                          'h': 190, 'label': b.get('letter') or chr(65 + i),
                          'color': COLOR_IDLE})
        badge = ''
        if d.get('num'):
            badge = '%s/%s' % (d.get('num'), d.get('total') or '?')
        self.live.set_overlay(boxes=boxes, badge=badge)
        if self._fs_view is not None:
            self._fs_view.set_overlay(boxes=boxes, badge=badge)

    def _on_decided(self, d):
        letters = d.get('letters') or ''
        src = d.get('source') or ''
        kind = 'ai' if src == 'ai' else 'bank'
        try:
            score_txt = '%.2f' % float(d.get('score'))
        except (TypeError, ValueError):
            score_txt = '-'
        self.think.add('Q%s → 拟选 %s（%s，score %s）%s'
                       % (d.get('num'), letters, src, score_txt,
                          (' · ' + d.get('reason')) if d.get('reason') else ''),
                       kind, '决策')
        self.think.stream_end()
        self._pending_decision = d

    def _on_tapped(self, d):
        decision = self._pending_decision
        if not decision or decision.get('num') != d.get('num'):
            return
        letters = d.get('letters') or ''
        if self._last_payload:
            self._render_question(self._last_payload, letters, decision.get('source') or '',
                                  decision.get('score'))
        self.live.mark_options(letters, COLOR_OK)
        if self._fs_view is not None:
            self._fs_view.mark_options(letters, COLOR_OK)

    def _on_answered(self, row):
        """统计与历史表都只认这一个信号，避免两套计数打架。"""
        self.history.add_row(row)
        src = row.get('source') or ''
        if row.get('hold'):
            self._stats['hold'] += 1
        if src == 'ai':
            self._stats['ai'] += 1
        elif src:
            self._stats['bank'] += 1
        self.status.set_stats(self._stats['bank'], self._stats['ai'], self._stats['hold'])
        self.lbl_pace.setText('Q%s · %.1fs' % (row.get('num'), float(row.get('elapsed') or 0)))
        self._log('Q%s 已点击 %s（%s，%.1fs）'
                  % (row.get('num'), row.get('letters'), src, float(row.get('elapsed') or 0)))

    def _on_held(self, d):
        self.think.add('Q%s HOLD（%s）' % (d.get('num'), d.get('reason')), 'hold', 'HOLD')
        self.live.mark_options(ALL_LETTERS, COLOR_HOLD)
        if self._fs_view is not None:
            self._fs_view.mark_options(ALL_LETTERS, COLOR_HOLD)
        if self._last_payload:
            self.qpanel.set_decision('', 'hold', None)
        self.think.stream_begin('DeepSeek 思考中')

    def _on_ai_token(self, token):
        self.think.stream(token)

    def _on_paused(self, reason):
        if self._closing:
            return
        try:
            self.think.stream_end()
        except Exception:                          # noqa: BLE001
            pass
        self.think.add(reason, 'error', '暂停')
        self.log_view.append(reason, 'WARN')
        self.lbl_run_state.setText('等待人工处理')
        self.qpanel.set_hint(reason, 'warn', '继续', self._continue_run)
        self.status.btn_pause.setText('继续')
        self._paused_for_user = True

    def _continue_run(self):
        if self.runner and self.runner.isRunning():
            self._paused_for_user = False
            self.status.btn_pause.setText('暂停')
            self.lbl_run_state.setText('答题运行中')
            self.qpanel.set_hint(None)
            self.runner.resume()
            self.think.add('继续答题', 'info')

    def _on_finished(self, d):
        try:
            self.think.stream_end()
        except Exception:                          # noqa: BLE001
            pass
        self.status.set_running(False)
        self.status.btn_pause.setText('暂停')
        self._paused_for_user = False
        self.device_box.setEnabled(True)
        self.lbl_run_state.setText(d.get('reason') or '已停止')
        self._resume_from = None
        if self._closing:
            return
        st = self.history.stats()
        self.think.add('结束：作答 %s 题，HOLD %s，暂停 %s，原因 %s'
                       % (d.get('answered'), d.get('holds'), d.get('paused'), d.get('reason')),
                       'info', '收尾')
        self._log('答题结束：%s' % d)
        self.tabs.setCurrentWidget(self.history)
        self.toast.show('本次结束：作答 %d 题，题库命中 %.1f%%'
                        % (st['answered'], st['rate']), 'ok', 4500)
        dlg = StatsDialog(st, d.get('reason') or '收尾', self)
        dlg.show()

    # ---- 只读读题（不点） ----------------------------------------------
    def read_question(self):
        if self._dump_worker and self._dump_worker.isRunning():
            return
        if not self._device_online:
            self.toast.show('设备未连接，读不到屏幕', 'err')
            return
        self._log('读屏中…')
        self._dump_worker = DumpWorker(self.screen, self)
        self._dump_worker.done.connect(self._on_question)
        self._dump_worker.error.connect(self._on_dump_error)
        self._dump_worker.start()

    def _on_dump_error(self, err):
        self._log('读屏失败：%s' % err)
        self.toast.show('读屏失败：%s' % err, 'err')
        self.qpanel.set_hint('读屏失败：%s。确认手机停在考试页、USB 调试已授权。'
                             % err, 'err', '重新连接', self.reconnect_device)

    def _on_question(self, q):
        self._question = q
        pos = q.get('pos') or ''
        m = re.search(r'第\s*(\d+)\s*题.*?共\s*(\d+)\s*题', pos)
        if m:
            self.status.set_question(int(m.group(1)), int(m.group(2)))
        elif not q.get('stem'):
            # 读到了屏但没解析出题号/题干，通常是没打开考试页
            self.toast.show('没读到题号：请先在手机上打开考试页', 'err', 4000)
            self.qpanel.set_hint('没解析出题号和题干 —— 手机可能还停在列表页/首页。'
                                 '打开考试页后按 Ctrl+R 重读。', 'warn')
            return
        payload = {'num': m.group(1) if m else None, 'total': m.group(2) if m else None,
                   'type': q.get('type'), 'stem': q.get('stem') or '',
                   'options': [o.get('text') for o in q.get('options') or []],
                   'bounds': [{'letter': o.get('letter'), 'x': o.get('x'), 'y': o.get('y')}
                              for o in q.get('options') or []]}
        self._render_question(payload)
        self.think.add('读题：%s 选项 %d 节点 %s'
                       % (pos or '?', len(q.get('options') or []), q.get('nodes')),
                       'info', '读题')
        self._log('读题：%s 选项=%d' % (pos or '?', len(q.get('options') or [])))

    # ---- 卷后对答案 ----------------------------------------------------
    def on_grade(self):
        exam_dir = self.cfg.get('exam_project_dir') or '.'
        log_path = find_log(exam_dir)
        if not log_path:
            QMessageBox.warning(self, '对答案', '找不到 exam_log.jsonl：%s' % exam_dir)
            return
        path, _ = QFileDialog.getOpenFileName(
            self, '选择官方答案文件（txt：每行「题号. 答案」）',
            exam_dir, '答案文件 (*.txt);;所有文件 (*.*)')
        if not path:
            self._log('对答案：未选择文件，取消')
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            g = Grader()
            mine = g.from_log(log_path)          # 默认最后一卷
            official = g.from_answer_file(path)
            res = g.compare(mine, official)
        except Exception as e:                   # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, '对答案失败', str(e))
            return
        finally:
            QApplication.restoreOverrideCursor()

        self.think.add(g.report(res), 'info', '对答案')
        self._log('对答案：核对 %d 题，错 %d' % (res['checked'], len(res['wrong'])))
        if not res['wrong']:
            QMessageBox.information(self, '对答案', '没有错题，无需回写。')
            return
        if self.bridge is None and not self._ensure_engine():
            return
        lr = Learner(self.ai if self.ai and self.ai.ready() else None, exam_dir,
                     log=self._log, norm_fn=self.bridge.engine.norm)
        sums = lr.summarize(res['wrong'],
                            options_by_num={w['num']: w.get('options') or []
                                            for w in res['wrong']},
                            on_token=self._on_ai_token)
        self.think.stream_end()
        entries = lr.build_entries(res['wrong'], sums,
                                   options_by_num={w['num']: w.get('options') or []
                                                   for w in res['wrong']})
        preview = lr.write_back(entries, dry_run=True)
        self.think.add('拟回写 %d 条（跳过 %d）：%s'
                       % (len(preview['written']), len(preview['skipped']),
                          ', '.join('Q%s→%s' % (n, a) for n, _k, a in preview['written'])),
                       'info', '回写预览')
        if not preview['written']:
            return
        ans = QMessageBox.question(
            self, '回写题库',
            '把 %d 条错题写回题库？\n会先备份三份 JSON，再跑 export_bank/build_overrides，'
            'CSV 另存 .bakN。' % len(preview['written']),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            self._log('回写：已取消')
            return
        rep = lr.write_back(entries, dry_run=False)
        for step in rep['steps']:
            self._log('回写：%s' % step)
        for num, sim, key in rep.get('suspects', []):
            self.think.add('Q%s 与已有条目相似 %.3f（%s），未自动合并，需人工确认'
                           % (num, sim, key), 'hold', '疑似重复')
        QMessageBox.information(self, '回写完成',
                                '写入 %d 条\n%s'
                                % (len(rep['written']), '\n'.join(rep['steps'])))

    # ---- 其他动作 ------------------------------------------------------
    def save_shot(self):
        img = self.live.current_image()
        if img.isNull():
            self.toast.show('截图失败：还没有画面', 'warn')
            return
        name = time.strftime('shot_%Y%m%d_%H%M%S.png')
        path = os.path.join(self.workdir, 'shots', name)
        if img.save(path, 'PNG'):
            self._log('截图已存：%s' % path)
            self.toast.show('截图已保存：%s' % os.path.basename(path), 'ok')
        else:
            self.toast.show('截图保存失败', 'err')

    def toggle_fullscreen(self):
        if self._fs_dialog is not None and self._fs_dialog.isVisible():
            self._fs_dialog.close()
            return
        dlg = QDialog(self)
        dlg.setWindowTitle('投屏 — 全屏（Esc 退出）')
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(0, 0, 0, 0)
        view = LiveView()
        view.set_reverse(self.status.chk_reverse.isChecked())
        view.tapped.connect(self._on_tap)
        view.double_clicked.connect(dlg.close)
        lay.addWidget(view)
        esc = QShortcut(QKeySequence('Esc'), dlg)
        esc.activated.connect(dlg.close)
        dlg.resize(520, 1000)
        dlg.finished.connect(self._on_fs_closed)
        self._fs_dialog = dlg
        self._fs_view = view
        img = self.live.current_image()
        if not img.isNull():
            view.set_frame(img)
            view.set_device_size(*self.live._device)
        view.set_status(layer=self.video.current_layer or '')
        dlg.show()

    def _on_fs_closed(self, *_):
        self._fs_dialog = None
        self._fs_view = None

    # ---- 杂项 ----------------------------------------------------------
    def _log(self, msg):
        self.log_view.append(msg)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if getattr(self, 'toast', None) is not None:
            self.toast.reposition()

    def closeEvent(self, ev):
        self._closing = True
        self._save_splitters()
        if self.runner is not None and self.runner.isRunning():
            self.runner.stop()
            if not self.runner.wait(100):
                ev.ignore()
                QTimer.singleShot(250, self.close)
                return
        workers = [*self._ocr_workers, self._dump_worker, *self._tap_workers]
        if any(worker and worker.isRunning() for worker in workers):
            ev.ignore()
            QTimer.singleShot(250, self.close)
            return
        try:
            self.monitor.stop()
            # 一次 _probe 最坏能卡 24 秒（adb devices + reconnect + wait-for-device 各自的超时叠加），
            # 等不到就 terminate：QThread 在运行中被析构会 abort 整个进程，比留一个 adb 子进程更糟。
            if not self.monitor.wait(3000):
                self.monitor.terminate()
                self.monitor.wait(1000)
        except Exception:                          # noqa: BLE001
            pass
        try:
            self.video.stop()
        except Exception:                          # noqa: BLE001
            pass
        super().closeEvent(ev)
