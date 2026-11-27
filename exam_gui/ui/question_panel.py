# -*- coding: utf-8 -*-
"""题目面板：决策色条 + 题干 + 选项行。

为什么用 QTextCursor 拼文档而不是 setHtml：
1. 题干要求 15px / 行距 1.5（A3），行距只能通过 QTextBlockFormat 的
   ProportionalHeight 设置，QTextDocument 的 CSS 子集不认 line-height；
2. 「已选选项左侧绿色竖条 + ✓」用块格式也做不出来，但可以在行首插一个
   ▌ 字符并把前景色设成绿色 —— 视觉上等同左边条，且不依赖表格布局。
两者都是自绘文档层面的能力，HTML 反而更受限。
"""
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import (QColor, QFont, QTextBlockFormat, QTextCharFormat,
                           QTextCursor, QTextDocument, QTextImageFormat)
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QTextBrowser, QVBoxLayout, QWidget)

from . import icons, theme

SRC_STYLE = {
    'bank': ('bank', '题库'),
    'da': ('bank', '题库'),
    'override': ('bank', 'override'),
    'ai': ('ai', 'AI'),
    'hold': ('hold', 'HOLD'),
}


def _px(fmt, size):
    """按像素设字号：QTextCharFormat 没有 setFontPixelSize（PySide6 未导出），
    走 QFont.setPixelSize 再塞回去，行为等价于 CSS 的 px 单位。"""
    f = QFont(fmt.font())
    f.setPixelSize(int(size))
    fmt.setFont(f)


class QuestionPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # --- 空状态/引导条（B7）---
        self.hint = QFrame()
        self.hint.setObjectName('hintBar')
        hl = QHBoxLayout(self.hint)
        hl.setContentsMargins(10, 7, 8, 7)
        hl.setSpacing(8)
        self.hint_icon = QLabel()
        self.hint_icon.setFixedSize(16, 16)
        self.hint_text = QLabel()
        self.hint_text.setObjectName('hintText')
        self.hint_text.setWordWrap(True)
        self.hint_btn = QPushButton()
        self.hint_btn.setObjectName('chip')
        self.hint_btn.hide()
        hl.addWidget(self.hint_icon, 0, Qt.AlignTop)
        hl.addWidget(self.hint_text, 1)
        hl.addWidget(self.hint_btn, 0, Qt.AlignTop)
        self.hint.hide()
        lay.addWidget(self.hint)

        # --- 决策色条（A3）---
        self.bar = QFrame()
        self.bar.setFixedHeight(32)
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(10, 0, 10, 0)
        self.bar_label = QLabel('—')
        self.bar_label.setStyleSheet('font-weight:600;')
        bl.addWidget(self.bar_label)
        bl.addStretch(1)
        self.bar_src = QLabel('')
        bl.addWidget(self.bar_src)
        self.bar.hide()
        lay.addWidget(self.bar)

        self.view = QTextBrowser()
        self.view.setObjectName('flat')
        self.view.setReadOnly(True)
        self.view.setOpenExternalLinks(False)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        lay.addWidget(self.view, 1)

        self._payload = None
        self._letters = ''
        self._source = ''
        self._conf = None
        self._action_cb = None
        self.hint_btn.clicked.connect(self._on_action)
        self.show_placeholder()

    # ---- 空状态 --------------------------------------------------------
    def show_placeholder(self):
        t = theme.tokens()
        self._payload = None
        self.view.setHtml(
            '<div style="color:%s;font-size:13px;line-height:180%%">'
            '还没有读到题目。<br><br>'
            '· 点顶部「读取当前题」或按 <b>Ctrl+R</b> 只读不点<br>'
            '· 点「开始」或按 <b>F5</b> 进入自动答题<br>'
            '· 手机上要先停在考试页，程序不会自己跳题'
            '</div>' % t['dim'])

    # ---- 引导条 --------------------------------------------------------
    def set_hint(self, text=None, state='info', action_text='', action=None):
        if not text:
            self.hint.hide()
            self._action_cb = None
            return
        t = theme.tokens()
        color = {'info': t['accent'], 'warn': t['warn'], 'err': t['err'],
                 'ok': t['ok']}.get(state, t['accent'])
        icon_name = {'warn': 'alert', 'err': 'alert', 'ok': 'check'}.get(state, 'info')
        self.hint_icon.setPixmap(icons.pixmap(icon_name, 16, color))
        self.hint_text.setText(text)
        if action_text:
            self.hint_btn.setText(action_text)
            self.hint_btn.show()
            self._action_cb = action
        else:
            self.hint_btn.hide()
            self._action_cb = None
        theme.set_state(self.hint, state)
        self.hint.show()

    def _on_action(self):
        if callable(self._action_cb):
            self._action_cb()

    # ---- 题目 ----------------------------------------------------------
    def set_question(self, d, letters='', source='', confidence=None):
        self._payload = dict(d or {})
        self._letters = (letters or '').upper()
        self._source = source or ''
        self._conf = confidence
        self._render()

    def set_decision(self, letters, source, confidence=None):
        self._letters = (letters or '').upper()
        self._source = source or ''
        self._conf = confidence
        self._render_bar()
        if self._payload is not None:
            self._render()

    def refresh_theme(self):
        if self._payload is None:
            self.show_placeholder()
        else:
            self._render()
        self._render_bar()

    # ---- 内部渲染 ------------------------------------------------------
    def _render_bar(self):
        if not self._payload or not self._letters:
            self.bar.hide()
            return
        t = theme.tokens()
        group, label = SRC_STYLE.get(self._source, ('bank', self._source or '题库'))
        accent = {'bank': t['ok'], 'ai': t['info'], 'hold': t['warn']}[group]
        bg = {'bank': 'rgba(34,197,94,0.12)', 'ai': 'rgba(59,130,246,0.14)',
              'hold': 'rgba(245,158,11,0.14)'}[group]
        self.bar.setStyleSheet(
            'QFrame { background:%s; border-left:3px solid %s; border-radius:5px; }' % (bg, accent))
        conf = '—' if self._conf in (None, '') else '%.2f' % float(self._conf)
        self.bar_label.setStyleSheet('color:%s;font-weight:600;font-size:12px;' % accent)
        self.bar_label.setText('答案 %s · %s · 置信度 %s' % (self._letters, label, conf))
        self.bar_src.setStyleSheet('color:%s;font-size:11px;' % t['dim'])
        self.bar_src.setText('来源 %s' % (self._source or label))
        self.bar.show()

    def _render(self):
        d = self._payload or {}
        t = theme.tokens()
        stem_px = 15
        doc = self.view.document()
        doc.clear()
        # 勾选图标注册成文档资源；doc.clear() 会连资源一起清掉，所以每次重画都加一次
        doc.addResource(QTextDocument.ImageResource, QUrl('exam://tick'),
                        icons.pixmap('check', 13, t['ok']))
        cur = QTextCursor(doc)

        # 头部：题号 + 题型
        head = QTextBlockFormat()
        head.setTopMargin(0)
        head.setBottomMargin(6)
        cur.setBlockFormat(head)
        f = QTextCharFormat()
        f.setForeground(QColor(t['accent_text']))
        _px(f, 11)
        f.setFontWeight(QFont.DemiBold)
        cur.insertText('第 %s/%s 题    %s'
                       % (d.get('num') or '—', d.get('total') or '—', d.get('type') or ''), f)

        # 题干：15px + 行距 150%
        body = QTextBlockFormat()
        body.setLineHeight(150.0, QTextBlockFormat.ProportionalHeight.value)
        body.setTopMargin(4)
        body.setBottomMargin(12)
        cur.insertBlock(body)
        stem_fmt = QTextCharFormat()
        stem_fmt.setForeground(QColor(t['text']))
        _px(stem_fmt, stem_px)
        cur.insertText(d.get('stem') or '（题干为空）', stem_fmt)

        opts = d.get('options') or []
        bounds = d.get('bounds') or []
        letters = [b.get('letter') for b in bounds] or [chr(65 + i) for i in range(len(opts))]
        chosen = set(self._letters)
        for i, text in enumerate(opts):
            letter = letters[i] if i < len(letters) else chr(65 + i)
            picked = letter in chosen
            blk = QTextBlockFormat()
            blk.setLineHeight(150.0, QTextBlockFormat.ProportionalHeight.value)
            blk.setTopMargin(2)
            blk.setBottomMargin(2)
            if picked:
                blk.setLeftMargin(4)
            cur.insertBlock(blk)
            if picked:
                bar_fmt = QTextCharFormat()
                bar_fmt.setForeground(QColor(t['ok']))
                _px(bar_fmt, stem_px)
                cur.insertText('\u258c ', bar_fmt)
            letter_fmt = QTextCharFormat()
            letter_fmt.setForeground(QColor(t['ok'] if picked else t['accent_text']))
            _px(letter_fmt, 13)
            letter_fmt.setFontWeight(QFont.Bold)
            cur.insertText('%s ' % letter, letter_fmt)
            text_fmt = QTextCharFormat()
            text_fmt.setForeground(QColor(t['text'] if not picked else t['ok']))
            _px(text_fmt, 13)
            cur.insertText(text or '', text_fmt)
            if picked:
                # 勾选标记用画出来的图标，不用 ✓ 字符：雅黑缺 U+2713 的字形，
                # 在部分机器上会渲染成豆腐块（实测离屏环境就是这样）
                tick = QTextImageFormat()
                tick.setName('exam://tick')
                tick.setWidth(13)
                tick.setHeight(13)
                cur.insertText('  ')
                cur.insertImage(tick)

        cur.movePosition(QTextCursor.Start)
        self.view.setTextCursor(cur)
        self.view.verticalScrollBar().setValue(0)
        self._render_bar()

    def current_payload(self):
        return self._payload
