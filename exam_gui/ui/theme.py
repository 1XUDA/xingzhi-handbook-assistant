# -*- coding: utf-8 -*-
"""主题令牌 + QSS 生成。

为什么要单独一层：LiveView / QuestionPanel / ThinkView 里既有自绘（QPainter）
也有内联 HTML，硬编码色值在切浅色主题时会一半白一半黑。所有绘制点统一从
tokens() 取色，换主题只需换一份字典。

持久化走 QSettings（ui/theme），与分栏比例同一个存储，卸载 config.json 也不会丢。
"""
from PySide6.QtCore import QSettings

DARK = {
    'name': 'dark',
    'bg': '#0e1723',
    'panel': '#172536',
    'panel2': '#132031',
    'elevated': '#1a2b3e',
    'border': '#2b4054',
    'border2': '#3a5369',
    'text': '#e6e6e6',
    'text2': '#c9d1d9',
    'dim': '#8b949e',
    'faint': '#6b7280',
    'accent': '#3b82f6',
    'accent2': '#2563eb',
    'accent_text': '#8ab4f8',
    'ok': '#22c55e',
    'warn': '#f59e0b',
    'err': '#ef4444',
    'info': '#8ab4f8',
    'teal': '#22d3ee',
    'sel': '#2f4a7a',
    'canvas': '#111318',          # 投屏画布底色
}

LIGHT = {
    'name': 'light',
    'bg': '#eef3f7',
    'panel': '#ffffff',
    'panel2': '#ffffff',
    'elevated': '#ffffff',
    'border': '#dce1e8',
    'border2': '#c3c9d4',
    'text': '#1f2328',
    'text2': '#30363d',
    'dim': '#6b7280',
    'faint': '#8a919c',
    'accent': '#2563eb',
    'accent2': '#1d4ed8',
    'accent_text': '#1d4ed8',
    'ok': '#16a34a',
    'warn': '#d97706',
    'err': '#dc2626',
    'info': '#2563eb',
    'teal': '#0891b2',
    'sel': '#cfe0ff',
    'canvas': '#dfe3e9',
}

_THEMES = {'dark': DARK, 'light': LIGHT}
_name = 'dark'


def tokens(name=None):
    return _THEMES.get(name or _name, DARK)


def current_name():
    return _name


def set_name(name):
    global _name
    if name in _THEMES:
        _name = name
    return _name


def load_saved(default='dark'):
    """QSettings 里没有记录时用调用方给的默认值（config.json 里的 ui.theme）。"""
    try:
        val = QSettings().value('ui/theme', default)
    except Exception:                              # noqa: BLE001
        return set_name(default)
    return set_name(str(val) if val else default)


def save_name(name):
    set_name(name)
    try:
        QSettings().setValue('ui/theme', _name)
    except Exception:                              # noqa: BLE001
        pass
    return _name


def color(key, name=None):
    return tokens(name).get(key, '#ff00ff')


def stylesheet(name=None):
    t = tokens(name)
    return _QSS % t


_QSS = """
QWidget { background:%(bg)s; color:%(text)s;
          font-family:"Microsoft YaHei","Segoe UI"; font-size:12px; }
QMainWindow { background:%(bg)s; }
QDialog { background:%(bg)s; }
QMessageBox { background:%(panel)s; }
QFrame#statusPanel { background:%(panel)s; border-bottom:1px solid %(border)s; }
QFrame#card { background:%(panel)s; border:1px solid %(border)s; border-radius:8px; }
QFrame#hintBar { background:%(panel)s; border:1px solid %(border)s; border-left:3px solid %(accent)s;
                 border-radius:6px; }
QFrame#hintBar[state="warn"] { border-left-color:%(warn)s; }
QFrame#hintBar[state="err"] { border-left-color:%(err)s; }
QFrame#hintBar[state="ok"] { border-left-color:%(ok)s; }

QPushButton { background:%(elevated)s; border:1px solid %(border2)s; border-radius:6px;
              padding:5px 12px; color:%(text)s; min-height:18px; }
QPushButton:hover { background:%(border)s; border-color:%(accent)s; }
QPushButton:pressed { background:%(border)s; }
QPushButton:disabled { color:%(faint)s; background:%(panel)s; border-color:%(border)s; }
QPushButton#primary { background:%(accent2)s; border-color:%(accent)s; color:#ffffff; font-weight:600; }
QPushButton#primary:hover { background:%(accent)s; }
QPushButton#primary:disabled { background:%(border)s; border-color:%(border)s; color:%(faint)s; }
QPushButton#ghost { background:transparent; border-color:transparent; padding:4px 8px; }
QPushButton#ghost:hover { background:%(elevated)s; border-color:%(border2)s; }
QPushButton#chip { background:%(panel2)s; border:1px solid %(border2)s; border-radius:10px;
                   padding:2px 8px; font-size:11px; }
QToolButton { background:transparent; border:1px solid transparent; border-radius:6px; padding:4px 6px; }
QToolButton:hover { background:%(elevated)s; border-color:%(border2)s; }
QToolButton::menu-indicator { image:none; width:0; }

QLabel { color:%(text2)s; background:transparent; }

QWidget#workspaceCard { background:%(panel)s; border:1px solid %(border)s; border-radius:10px; }
QWidget#statusPanel { background:%(panel2)s; border:1px solid %(border)s; border-radius:8px; }
QLabel#workspaceTitle { color:%(text)s; font-size:26px; font-weight:700; }
QLabel#hintText { color:%(text2)s; font-size:12px; }
QLabel#workspaceState { color:%(text2)s; padding:4px 8px; }
QLabel#sectionTitle { color:%(text)s; font-size:16px; font-weight:600; padding:1px 0; }
QProgressBar { border:none; border-radius:2px; background:%(border)s; }
QProgressBar::chunk { border-radius:2px; background:%(accent)s; }
QLabel#hint { color:%(dim)s; font-size:11px; }
QLabel#caption { color:%(dim)s; font-size:11px; }
QLabel#mono { color:%(dim)s; font-family:Consolas,"Cascadia Mono",monospace; font-size:11px; }
QLabel[state="ok"] { color:%(ok)s; }
QLabel[state="warn"] { color:%(warn)s; }
QLabel[state="err"] { color:%(err)s; }
QLabel[state="info"] { color:%(info)s; }
QLabel[state="dim"] { color:%(dim)s; }

QTextBrowser, QPlainTextEdit, QTextEdit {
    background:%(panel2)s; border:1px solid %(border)s; border-radius:8px; padding:6px;
    selection-background-color:%(sel)s; selection-color:%(text)s;
}
QTextBrowser#flat, QPlainTextEdit#flat { border:none; background:transparent; padding:2px; }

QSplitter::handle { background:transparent; }
QSplitter::handle:horizontal { width:3px; }
QSplitter::handle:vertical { height:3px; }
QSplitter::handle:hover { background:%(accent)s; }

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background:%(panel2)s; border:1px solid %(border2)s; border-radius:6px;
    padding:4px 8px; color:%(text)s; min-height:18px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color:%(accent)s; }
QComboBox::drop-down { border:none; width:18px; }
QComboBox QAbstractItemView { background:%(panel)s; border:1px solid %(border2)s;
                              selection-background-color:%(sel)s; color:%(text)s; }

QCheckBox { color:%(text2)s; spacing:8px; background:transparent; }
QCheckBox::indicator { width:15px; height:15px; border-radius:4px;
                       border:1px solid %(border2)s; background:%(panel2)s; }
QCheckBox::indicator:checked { background:%(accent2)s; border-color:%(accent)s; }

QScrollBar:vertical { background:transparent; width:10px; margin:0; }
QScrollBar::handle:vertical { background:%(border2)s; border-radius:5px; min-height:24px; }
QScrollBar::handle:vertical:hover { background:%(dim)s; }
QScrollBar::add-line, QScrollBar::sub-line { height:0; width:0; }
QScrollBar:horizontal { background:transparent; height:10px; }
QScrollBar::handle:horizontal { background:%(border2)s; border-radius:5px; min-width:24px; }

QTabWidget::pane { border:1px solid %(border)s; border-radius:8px; background:%(panel2)s; top:-1px; }
QTabBar::tab { background:transparent; color:%(dim)s; padding:5px 14px; border-bottom:2px solid transparent; }
QTabBar::tab:selected { color:%(accent_text)s; border-bottom-color:%(accent)s; }
QTabBar::tab:hover { color:%(text)s; }

QHeaderView::section { background:%(panel)s; color:%(dim)s; border:none;
                       border-bottom:1px solid %(border)s; padding:4px 6px; }
QTableWidget, QTableView { background:%(panel2)s; border:1px solid %(border)s;
                           gridline-color:%(border)s; selection-background-color:%(sel)s;
                           selection-color:%(text)s; }
QTableWidget::item { padding:2px 4px; }

QMenu { background:%(panel)s; border:1px solid %(border2)s; padding:4px; }
QMenu::item { padding:5px 22px 5px 10px; border-radius:4px; }
QMenu::item:selected { background:%(sel)s; }
QMenu::separator { height:1px; background:%(border)s; margin:4px 6px; }

QToolTip { background:%(elevated)s; color:%(text)s; border:1px solid %(border2)s; padding:4px 6px; }

QProgressBar { background:%(panel2)s; border:1px solid %(border)s; border-radius:4px;
               text-align:center; color:%(dim)s; height:6px; }
QProgressBar::chunk { background:%(accent)s; border-radius:3px; }

QScrollArea { border:none; background:transparent; }
QScrollArea > QWidget > QWidget { background:transparent; }
"""


def set_state(widget, state):
    """给 QLabel/自定义控件打状态属性，QSS 用 [state="ok"] 选色。

    Qt 的属性选择器不监听 setProperty 之后的变化，必须手动 unpolish/polish，
    否则颜色只会停留在第一次设置的值。
    """
    if widget is None:
        return
    widget.setProperty('state', state)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def apply(app, name=None):
    """切换主题：QSS 是全局的，重设一次即可，不需要重建控件。"""
    set_name(name or _name)
    app.setStyleSheet(stylesheet())
    return tokens()
