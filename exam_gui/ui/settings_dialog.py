# -*- coding: utf-8 -*-
"""设置：AI（DeepSeek）+ 界面主题 + 投屏（B4/A10）。

设计取舍：
- Base URL 固定官方地址，不给改 —— 避免中转站/任意域名把 key 带去第三方。
- 模型不预设型号（官方上新/改名很快），一律「自动识别」拉列表后选；
  拉不到时才允许手输兜底。
- 主题与投屏参数写进 config.json（跟 AI 同一份，用户只维护一个文件），
  同时写 QSettings 里的主题副本，保证 config 被替换后界面仍然是上次选的色。
"""
from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSpinBox,
                               QTabWidget, QVBoxLayout, QWidget)

from core.deepseek import DeepSeek
from core.runtime import ai_key, write_config

from . import theme

OFFICIAL_BASE = 'https://api.deepseek.com'
OFFICIAL_HOST = 'api.deepseek.com'
LAYERS = [('自动（scrcpy → screenrecord → screencap）', 'auto'),
          ('scrcpy（最流畅，需要 server jar）', 'scrcpy'),
          ('screenrecord（系统自带，180 秒续录）', 'record'),
          ('screencap（2.5fps 兜底）', 'screencap')]


class ModelsWorker(QThread):
    done = Signal(list, str)          # (模型 id 列表, 错误文本)

    def __init__(self, ai_cfg, parent=None):
        super().__init__(parent)
        self.ai_cfg = ai_cfg

    def run(self):
        try:
            self.done.emit(DeepSeek(self.ai_cfg).list_models(), '')
        except Exception as e:                     # noqa: BLE001
            self.done.emit([], str(e))


class ProbeWorker(QThread):
    done = Signal(bool, str)

    def __init__(self, ai_cfg, parent=None):
        super().__init__(parent)
        self.ai_cfg = ai_cfg

    def run(self):
        try:
            ok, detail = DeepSeek(self.ai_cfg).probe()
            self.done.emit(ok, detail)
        except Exception as e:                     # noqa: BLE001
            self.done.emit(False, str(e))


class SettingsDialog(QDialog):
    saved = Signal(dict)

    def __init__(self, cfg, cfg_path, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.cfg_path = cfg_path
        self.setWindowTitle('设置')
        self.resize(560, 470)
        self._models_worker = None
        self._probe = None

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_ai_tab(), 'AI · DeepSeek')
        self.tabs.addTab(self._build_ui_tab(), '界面与投屏')

        btns = QDialogButtonBox()
        self.btn_test = btns.addButton('测试连接', QDialogButtonBox.ActionRole)
        self.btn_save = btns.addButton('保存', QDialogButtonBox.AcceptRole)
        btns.addButton('取消', QDialogButtonBox.RejectRole)
        btns.rejected.connect(self.reject)
        self.btn_test.clicked.connect(self.on_test)
        self.btn_save.clicked.connect(self.on_save)
        self.btn_save.setDefault(True)

        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(btns)

    def done(self, result):
        if any(worker and worker.isRunning() for worker in (self._models_worker, self._probe)):
            QTimer.singleShot(150, lambda: self.done(result))
            return
        super().done(result)

    # ---- AI 页 ---------------------------------------------------------
    def _build_ai_tab(self):
        ai = dict(self.cfg.get('ai') or {})
        env_name = ai.get('api_key_env') or 'DEEPSEEK_API_KEY'
        page = QWidget()
        form = QFormLayout(page)
        self.ed_key = QLineEdit(ai.get('api_key') or '')
        self.ed_key.setEchoMode(QLineEdit.Password)
        self.ed_key.setPlaceholderText('留空则读取环境变量 %s' % env_name)
        key_row = QHBoxLayout()
        key_row.addWidget(self.ed_key, 1)
        show_key = QPushButton('显示')
        show_key.setCheckable(True)
        show_key.setFixedWidth(60)
        show_key.toggled.connect(lambda visible: self.ed_key.setEchoMode(
            QLineEdit.Normal if visible else QLineEdit.Password))
        key_row.addWidget(show_key)
        form.addRow('API Key', key_row)

        lbl_base = QLabel(OFFICIAL_BASE + '（官方，不可改）')
        lbl_base.setObjectName('hint')
        form.addRow('服务地址', lbl_base)

        self.cb_model = QComboBox()
        self.cb_model.setEditable(True)
        if ai.get('model'):
            self.cb_model.addItem(ai['model'])
        self.cb_model.setCurrentText(ai.get('model') or '')
        self.cb_model.lineEdit().setPlaceholderText('点右侧「自动识别」拉取')
        row_model = QHBoxLayout()
        row_model.addWidget(self.cb_model, 1)
        self.btn_models = QPushButton('自动识别')
        self.btn_models.setFixedWidth(84)
        self.btn_models.clicked.connect(self.on_detect_models)
        row_model.addWidget(self.btn_models)
        form.addRow('模型', row_model)

        self.sp_temp = QDoubleSpinBox()
        self.sp_temp.setRange(0.0, 1.5)
        self.sp_temp.setSingleStep(0.1)
        self.sp_temp.setValue(float(ai.get('temperature') or 0.0))
        form.addRow('temperature', self.sp_temp)

        self.sp_conf = QDoubleSpinBox()
        self.sp_conf.setRange(0.0, 1.0)
        self.sp_conf.setSingleStep(0.05)
        self.sp_conf.setValue(float(ai.get('min_confidence') or 0.3))
        self.sp_conf.setToolTip('AI 答案置信度低于此值时作废，转人工暂停')
        form.addRow('最低置信度', self.sp_conf)

        self.chk_search = QCheckBox('题库未命中时先检索条款片段再问 AI')
        self.chk_search.setChecked(bool(ai.get('use_search', True)))
        form.addRow('检索增强', self.chk_search)

        self.lbl_probe = QLabel('—')
        self.lbl_probe.setObjectName('hint')
        self.lbl_probe.setWordWrap(True)
        form.addRow(self.lbl_probe)
        return page

    # ---- 界面 / 投屏页 --------------------------------------------------
    def _build_ui_tab(self):
        ui = dict(self.cfg.get('ui') or {})
        vid = dict(self.cfg.get('video') or {})
        page = QWidget()
        form = QFormLayout(page)

        self.cb_theme = QComboBox()
        self.cb_theme.addItem('暗色（默认）', 'dark')
        self.cb_theme.addItem('浅色', 'light')
        cur_theme = ui.get('theme') or theme.current_name()
        self.cb_theme.setCurrentIndex(1 if cur_theme == 'light' else 0)
        self.cb_theme.setToolTip('切换后立即生效并记住；投屏叠加层跟着换色')
        form.addRow('主题', self.cb_theme)

        self.cb_layer = QComboBox()
        for label, key in LAYERS:
            self.cb_layer.addItem(label, key)
        cur_layer = vid.get('layer') or 'auto'
        idx = next((i for i, (_l, k) in enumerate(LAYERS) if k == cur_layer), 0)
        self.cb_layer.setCurrentIndex(idx)
        form.addRow('投屏层', self.cb_layer)

        self.sp_fps = QSpinBox()
        self.sp_fps.setRange(5, 60)
        self.sp_fps.setSuffix(' fps')
        self.sp_fps.setValue(int(vid.get('max_fps') or 30))
        self.sp_fps.setToolTip('解码后主动丢帧的上限；越高越吃 CPU')
        form.addRow('最大帧率', self.sp_fps)

        self.chk_reverse = QCheckBox('启动后默认解锁反控（点画面即点手机）')
        self.chk_reverse.setChecked(bool(vid.get('reverse_control') == 'on'
                                         or ui.get('reverse_default')))
        self.chk_reverse.setToolTip('答题运行时建议关闭，避免误触把选项点掉')
        form.addRow('反控', self.chk_reverse)

        self.chk_overlay = QCheckBox('显示选项叠加框')
        self.chk_overlay.setChecked(bool(ui.get('overlay', True)))
        form.addRow('叠加层', self.chk_overlay)

        tip = QLabel('投屏层改动会立刻重启链路；选「自动」时按 scrcpy → screenrecord → '
                     'screencap 顺序降级。')
        tip.setObjectName('hint')
        tip.setWordWrap(True)
        form.addRow(tip)
        return page

    # ---- 组合配置 ------------------------------------------------------
    def _key(self):
        config = dict(self.cfg.get('ai') or {})
        config['api_key'] = self.ed_key.text().strip()
        return ai_key(config)

    def _ai_cfg(self):
        ai = dict(self.cfg.get('ai') or {})
        ai.update({
            'api_key': self.ed_key.text().strip(),
            'base_url': OFFICIAL_BASE,
            'allowed_hosts': [OFFICIAL_HOST],
            'model': self.cb_model.currentText().strip(),
            'temperature': float(self.sp_temp.value()),
            'min_confidence': float(self.sp_conf.value()),
            'use_search': bool(self.chk_search.isChecked()),
        })
        return ai

    def _set_status(self, text, state='dim'):
        self.lbl_probe.setText(text)
        theme.set_state(self.lbl_probe, state)

    # ---- 自动识别模型 --------------------------------------------------
    def on_detect_models(self):
        ai = self._ai_cfg()
        if not ai['api_key']:
            ai['api_key'] = self._key()
        if not ai['api_key']:
            self._set_status('先填 API Key 再识别模型', 'err')
            return
        self._set_status('拉取模型列表…')
        self.btn_models.setEnabled(False)
        self.btn_test.setEnabled(False)
        self._models_worker = ModelsWorker(ai, self)
        self._models_worker.done.connect(self._on_models)
        self._models_worker.start()

    def _on_models(self, ids, err):
        self.btn_models.setEnabled(True)
        self.btn_test.setEnabled(True)
        if err:
            self._set_status('识别失败：%s' % err, 'err')
            return
        if not ids:
            self._set_status('接口没返回模型列表', 'warn')
            return
        cur = self.cb_model.currentText().strip()
        self.cb_model.clear()
        self.cb_model.addItems(ids)
        if cur and cur in ids:
            self.cb_model.setCurrentText(cur)
        else:
            pick = next((i for i in ids if 'flash' in i.lower()), ids[0])
            self.cb_model.setCurrentText(pick)
        self._set_status('识别到 %d 个模型，已选 %s'
                         % (len(ids), self.cb_model.currentText()), 'ok')

    # ---- 测试连接 ------------------------------------------------------
    def on_test(self):
        ai = self._ai_cfg()
        if not ai['api_key']:
            ai['api_key'] = self._key()
        if not ai['api_key']:
            self._set_status('没有可用的 Key', 'err')
            return
        if not ai['model']:
            self._set_status('先点「自动识别」选模型', 'warn')
            return
        self._set_status('测试中…')
        self.btn_test.setEnabled(False)
        self._probe = ProbeWorker(ai, self)
        self._probe.done.connect(self._on_probe)
        self._probe.start()

    def _on_probe(self, ok, detail):
        self.btn_test.setEnabled(True)
        if ok:
            self._set_status('连接正常（%s）' % detail, 'ok')
        else:
            self._set_status('失败：%s' % detail, 'err')

    # ---- 保存 ----------------------------------------------------------
    def on_save(self):
        ai = self._ai_cfg()
        if not ai['model']:
            self._set_status('先点「自动识别」选一个模型', 'warn')
            self.tabs.setCurrentIndex(0)
            return
        data = dict(self.cfg)
        data['ai'] = ai
        ui = dict(data.get('ui') or {})
        ui['theme'] = self.cb_theme.currentData()
        ui['overlay'] = bool(self.chk_overlay.isChecked())
        ui['reverse_default'] = bool(self.chk_reverse.isChecked())
        data['ui'] = ui
        vid = dict(data.get('video') or {})
        vid['layer'] = self.cb_layer.currentData()
        vid['max_fps'] = int(self.sp_fps.value())
        vid['reverse_control'] = 'on' if self.chk_reverse.isChecked() else 'locked'
        data['video'] = vid
        try:
            write_config(self.cfg_path, data)
        except Exception as e:                     # noqa: BLE001
            QMessageBox.critical(self, '保存失败', str(e))
            return
        self.cfg.update(data)
        theme.save_name(data['ui']['theme'])
        self.saved.emit(data)
        self.accept()
