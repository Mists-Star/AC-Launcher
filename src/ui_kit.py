"""Shared UI kit for AC Launcher — consistent, token-driven building blocks.

Every helper reads from ``theme.COLORS`` so the light/dark themes and player
theme packs stay in sync automatically. Pages should prefer these over ad-hoc
inline stylesheets to keep the visual language uniform across the app.

Purely additive — safe to import anywhere; never mutates global state.
"""
import math

from PySide6.QtGui import (
    QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
)
from PySide6.QtCore import Qt, QSize, Signal, QPointF, QRectF
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QLabel, QPushButton, QSizePolicy,
    QButtonGroup, QComboBox, QSpinBox,
)

from .theme import COLORS, RoundedCard, R_CARD, F_SM, F_LG, with_alpha
# ``screen_dpr`` 从 icons 转出：所有「按物理像素渲染」的自绘图标共用同一处
# DPR 判定，避免各处各写一份（round-148）。
from .icons import icon, on_accent, pixmap as icon_pixmap, \
    pixmap_large as icon_pixmap_large, screen_dpr


# ── 全局滚轮防误触（round-86）───────────────────────────────────────────
# 滚动页面时鼠标悬停在 QComboBox 上会被滚轮误切选项。这里对
# QComboBox.wheelEvent 全局打补丁，一律忽略滚轮——覆盖所有页面/对话框里
# 的 20+ 个下拉框（main_window / pages_instances / music / onboarding / Java
# 管理等），一处生效。优点：
#   - 下拉弹层打开后滚轮事件走 popup 视图（QAbstractItemView），与 combo
#     本体无关，仍可照常滚动浏览，不受此补丁影响。
#   - ui_kit 被 8+ 模块 import，且所有 QComboBox 都在 UI 构建（运行期）才
#     实例化，补丁必在其前执行，不会出现漏网的下拉框。
def _ignore_wheel(self, event):
    event.ignore()


QComboBox.wheelEvent = _ignore_wheel
# round-183：QSpinBox 同理。设置页/实例编辑面板都放在滚动区里，滚轮本意是
# 滚页面，落在「内存」「Java 堆」这种数字框上却会直接把值改掉——不是误触
# 一下，是静默改配置。数字仍然可以用键盘输入、上下键或点击取得焦点后滚。
QSpinBox.wheelEvent = _ignore_wheel


def accent_text() -> str:
    """强调文字色：accent 偏亮时自动换成深色，保证在浅色背景（卡片/弹窗）
    上仍清晰可读；accent 本身够暗则原样返回主题色。

    round-87：主题色设为琥珀黄（#EAB308）后，主页卡片「导入」
    徽章等 accent 文字在浅色主题下看不清。用它替代裸的
    ``color:{COLORS['accent']}``，兼顾强调色与可读性。
    """
    c = QColor(COLORS["accent"])
    lum = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255.0
    return "#1F2937" if lum > 0.62 else COLORS["accent"]


def state_pix(mode: str, color: str, size: int = 16,
              dpr: float | None = None) -> QPixmap:
    """自绘状态图标（round-89 消灭文本 emoji/符号）。

    Windows 下 ⚠✔▶★ 这些字符会被 Segoe UI Emoji 渲染成彩色 emoji，
    风格突兀；统一改为 QPainter 程序绘制、颜色跟随传入主题色。
    mode: pending=空心圆  dot=实心圆  running=实心三角(播放)
          chev=细线三角箭头  done=对勾  star=五角星  warn=警示三角。

    round-148：画布按**物理**像素（size × dpr）建，画笔整体 scale(dpr)，
    坐标与线宽仍用逻辑单位；返回前打上 devicePixelRatio 标记，
    QLabel / QIcon 都会按标记 1:1 显示，不再被二次放大。
    """
    dpr = screen_dpr() if dpr is None else max(1.0, float(dpr or 1.0))
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(dpr, dpr)
    c = QColor(color)
    s = float(size)

    if mode == "pending":
        p.setPen(QPen(c, max(1.4, s * 0.10), Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(s * 0.08, s * 0.08, s * 0.84, s * 0.84))
    elif mode == "dot":
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawEllipse(QRectF(s * 0.2, s * 0.2, s * 0.6, s * 0.6))
    elif mode == "running":
        tri = QPainterPath()
        tri.moveTo(s * 0.3, s * 0.16)
        tri.lineTo(s * 0.85, s * 0.5)
        tri.lineTo(s * 0.3, s * 0.84)
        tri.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawPath(tri)
    elif mode == "chev":
        tri = QPainterPath()
        tri.moveTo(s * 0.3, s * 0.12)
        tri.lineTo(s * 0.7, s * 0.5)
        tri.lineTo(s * 0.3, s * 0.88)
        p.setPen(QPen(c, max(1.6, s * 0.12), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(tri)
    elif mode == "done":
        tick = QPainterPath()
        tick.moveTo(s * 0.18, s * 0.52)
        tick.lineTo(s * 0.43, s * 0.76)
        tick.lineTo(s * 0.84, s * 0.26)
        p.setPen(QPen(c, max(1.8, s * 0.13), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(tick)
    elif mode == "star":
        pts = []
        cx, cy, rr, ir = s * 0.5, s * 0.52, s * 0.46, s * 0.19
        for i in range(10):
            a = math.radians(-90 + i * 36)
            rad = rr if i % 2 == 0 else ir
            pts.append(QPointF(cx + rad * math.cos(a), cy + rad * math.sin(a)))
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawPolygon(QPolygonF(pts))
    elif mode == "warn":
        tri = QPainterPath()
        tri.moveTo(s * 0.5, s * 0.06)
        tri.lineTo(s * 0.95, s * 0.9)
        tri.lineTo(s * 0.05, s * 0.9)
        tri.closeSubpath()
        p.setPen(QPen(QColor(c).darker(115), max(1.2, s * 0.08)))
        p.setBrush(c)
        p.drawPath(tri)
        p.setPen(QPen(QColor("#FFFFFF"), max(1.4, s * 0.10),
                      Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawLine(QPointF(s * 0.5, s * 0.36), QPointF(s * 0.5, s * 0.62))
        p.drawLine(QPointF(s * 0.5, s * 0.74), QPointF(s * 0.5, s * 0.78))
    elif mode == "menu":
        # round-107 汉堡菜单（三横线）：侧栏收起/展开切换用，替代不可靠的
        # emoji/符号文本。线宽随尺寸缩放，两端圆头。
        p.setPen(QPen(c, max(1.6, s * 0.11), Qt.SolidLine, Qt.RoundCap))
        for y in (0.28, 0.5, 0.72):
            p.drawLine(QPointF(s * 0.18, s * y), QPointF(s * 0.82, s * y))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


# ── badge / pill ───────────────────────────────────────────────────────────
def badge(text: str, color: str, font_size: int = 11) -> QLabel:
    """Small rounded pill. ``color`` drives the text and a translucent bg.

    round-100：alpha 必须在前（#AARRGGBB）——旧 `{color}1F` 是 #RRGGBBAA，
    Qt 会解析成完全无关的颜色。
    """
    lb = QLabel(text)
    lb.setStyleSheet(
        f"color: {color}; background: {with_alpha(color, 0x1F)}; border-radius: 9px; "
        f"padding: 2px 10px; font-size: {font_size}px; font-weight: 600;"
    )
    return lb


def format_count(value) -> str:
    """下载量人读格式：1234567 → 123.5万。无数据用破折号，不编造数字。"""
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        return "—"
    if n <= 0:
        return "—"
    if n >= 100000000:
        return "%.1f亿" % (n / 100000000)
    if n >= 10000:
        return "%.1f万" % (n / 10000)
    return str(n)


def tag(text: str, bg: str, fg: str = None, font_size: int = 11,
        radius: int = 10, pad: str = "4px 12px") -> QLabel:
    """Generic solid-ish tag (e.g. the green "✓ 当前" mark)."""
    fg = fg or COLORS["text_main"]
    lb = QLabel(text)
    lb.setStyleSheet(
        f"color: {fg}; background: {bg}; font-weight: 600; "
        f"border-radius: {radius}px; padding: {pad}; font-size: {font_size}px;"
    )
    return lb


# ── icon tile ─────────────────────────────────────────────────────────────
def tile(icon_key: str, size: int = 44, icon_size: int = 24,
         bg: str = None) -> QLabel:
    """Rounded square icon tile used on cards (instance/mod/version icons)."""
    box = QLabel()
    box.setFixedSize(size, size)
    box.setAlignment(Qt.AlignCenter)
    box.setProperty("cls", "tile")
    box.setPixmap(icon_pixmap(icon_key, icon_size))
    if bg:
        box.setStyleSheet(f"background: {bg}; border-radius: 10px;")
    return box


# ── buttons ─────────────────────────────────────────────────────────────────
def make_button(text: str, kind: str = None, icon_key: str = None,
                on_click=None, min_h: int = 34, min_w: int = 0,
                checkable: bool = False, tooltip: str = "") -> QPushButton:
    """Factory for a styled button. ``kind`` ∈ {None,'accent','danger',
    'secondary','seg'} maps to the QSS ``cls`` classes in theme.py."""
    b = QPushButton(text)
    if kind:
        b.setProperty("cls", kind)
    if icon_key:
        # ☠ 实心强调色按钮上的图标必须换成 text_on_accent：默认 tint 是主题
        # 文字色（近黑），铺在紫底上几乎看不见 —— 截图放大 4 倍才看清那团
        # 暗影是个下载箭头（round-183 实测）。浅色 accent 下 text_on_accent
        # 是深色，所以这里不能写死白色。
        b.setIcon(on_accent(icon_key) if kind in ("accent", "play", "danger")
                 else icon(icon_key))
        b.setIconSize(QSize(16, 16))
    if checkable:
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
    if tooltip:
        b.setToolTip(tooltip)
    if min_h:
        b.setMinimumHeight(min_h)
    if min_w:
        b.setMinimumWidth(min_w)
    if on_click:
        b.clicked.connect(on_click)
    return b


# ── section header (card-internal title row) ───────────────────────────────
def section_header(title: str, subtitle: str = "", action=None,
                   icon_key: str = None, spacing: int = 10) -> QWidget:
    """A header row for inside a card: [icon] Title  subtitle … action.

    ``action`` may be a QWidget (added as-is) or a (label, callback) tuple
    (turned into a secondary button).
    """
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(spacing)
    if icon_key:
        ic = QLabel()
        ic.setPixmap(icon_pixmap(icon_key, 18))
        ic.setStyleSheet(f"color: {COLORS['text_sub']};")
        h.addWidget(ic)
    t = QLabel(title)
    t.setStyleSheet(
        f"font-size: {F_LG}px; font-weight: 700; color: {COLORS['text_main']};")
    h.addWidget(t)
    if subtitle:
        s = QLabel(subtitle)
        s.setStyleSheet(f"font-size: {F_SM}px; color: {COLORS['text_sub']};")
        h.addWidget(s)
    h.addStretch(1)
    if action is not None:
        if isinstance(action, QWidget):
            h.addWidget(action)
        elif isinstance(action, tuple):
            lbl, cb = action
            h.addWidget(make_button(lbl, kind="secondary", on_click=cb,
                                    min_h=32))
    return w


# ── page header (top of a content page) ─────────────────────────────────────
def page_header(title: str, desc: str = "", action=None,
                icon_key: str = None) -> QWidget:
    """Big page title with optional description and right-aligned action.

    ``action`` may be a QWidget, a (label, callback) tuple, or a list mixing
    both (added right-aligned in order). The description label is exposed as
    ``w.desc_lbl`` so callers can refresh it at runtime.
    """
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(12)
    if icon_key:
        ic = QLabel()
        ic.setPixmap(icon_pixmap(icon_key, 26))
        ic.setStyleSheet(f"color: {COLORS['accent']};")
        h.addWidget(ic)
    col = QVBoxLayout()
    col.setSpacing(2)
    t = QLabel(title)
    t.setStyleSheet(
        f"font-size: 22px; font-weight: 800; color: {COLORS['text_main']};")
    col.addWidget(t)
    if desc:
        d = QLabel(desc)
        d.setStyleSheet(f"font-size: {F_SM}px; color: {COLORS['text_sub']};")
        d.setWordWrap(True)
        col.addWidget(d)
        w.desc_lbl = d
    h.addLayout(col, stretch=1)
    if action is not None:
        if isinstance(action, QWidget):
            h.addWidget(action, alignment=Qt.AlignVCenter)
        elif isinstance(action, tuple):
            lbl, cb = action
            h.addWidget(make_button(lbl, kind="accent", on_click=cb, min_h=36),
                        alignment=Qt.AlignVCenter)
        else:  # list of widgets/actions
            al = QHBoxLayout()
            al.setSpacing(8)
            for a in action:
                if isinstance(a, QWidget):
                    al.addWidget(a)
                elif isinstance(a, tuple):
                    lbl, cb = a
                    al.addWidget(make_button(lbl, kind="accent", on_click=cb,
                                             min_h=36))
            h.addLayout(al)
    w.title_lbl = t
    if not hasattr(w, "desc_lbl"):
        w.desc_lbl = None
    return w


# ── empty state ──────────────────────────────────────────────────────────────
def empty_state(icon_key: str, title: str, hint: str = "",
                actions: list = None, icon_size: int = 56) -> QWidget:
    """Compact centered empty state with optional action buttons."""
    w = QWidget()
    w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
    v = QVBoxLayout(w)
    v.setAlignment(Qt.AlignCenter)
    v.setSpacing(12)
    ic = QLabel()
    # ☠ 大尺寸字形必须收细描边：24px 设计的图标放大到 56px 时描边同比涨到
    # 4.7px、间隙只有 4 个单位 → 四宫格一类字形粘连成块，看着像「被遮挡」。
    ic.setPixmap(icon_pixmap_large(icon_key, icon_size))
    ic.setStyleSheet(f"color: {COLORS['text_sub']}; opacity: 0.7;")
    v.addWidget(ic, alignment=Qt.AlignCenter)
    tt = QLabel(title)
    tt.setStyleSheet(
        f"font-size: {F_LG}px; font-weight: 700; color: {COLORS['text_main']};")
    tt.setAlignment(Qt.AlignCenter)
    v.addWidget(tt, alignment=Qt.AlignCenter)
    if hint:
        hh = QLabel(hint)
        hh.setStyleSheet(f"font-size: {F_SM}px; color: {COLORS['text_sub']};")
        hh.setWordWrap(True)
        # round-267：只设 maximumWidth 时 QLabel 会缩到「一行最短」，中文提示被
        # 挤成 200px 宽的三四行窄柱。给一个下限，让它按「两行内的自然宽度」折行。
        hh.setMinimumWidth(340)
        hh.setMaximumWidth(460)
        hh.setAlignment(Qt.AlignCenter)
        v.addWidget(hh, alignment=Qt.AlignCenter)
    if actions:
        row = QHBoxLayout()
        row.setSpacing(10)
        row.setAlignment(Qt.AlignCenter)
        for a in actions:
            row.addWidget(a)
        v.addLayout(row)
    return w


# ── card convenience ─────────────────────────────────────────────────────────
def card(radius: int = R_CARD, fill=None, border=None, parent=None,
         min_h: int = 0, max_h: int = 0) -> RoundedCard:
    c = RoundedCard(radius=radius, parent=parent)
    if fill:
        c.set_fill(fill)
    if border:
        c.set_border(border, 1)
    if min_h:
        c.setMinimumHeight(min_h)
    if max_h:
        c.setMaximumHeight(max_h)
    return c


# ── ellipsis label (long text must never widen the layout) ─────────────────
class ElidedLabel(QLabel):
    """单行省略标签：按**当前可用宽度**省略，绝不用文本宽度去顶布局。

    round-218（实机）：资源中心搜到的 mod 名很长时，右侧内容被挤到
    窗口外面，底部还冒出横向滑块。根因是 `QLabel` 的 `sizeHint/minimumSizeHint`
    等于整段文本的宽度——一个 120 字的标题会把卡片所在的 QScrollArea 内容
    最小宽度撑到几千像素，两栏 splitter 只能把它推出可视区。

    这里做三件事：
      1. 水平 size policy 设为 ``Ignored``：布局不把 sizeHint 当约束；
      2. ``minimumSizeHint`` 只保留高度，宽度下限 0；
      3. 文本按控件实际宽度 ``elidedText``，resize 时重算（保留全文到 tooltip）。

    用法与 QLabel 一致；`full_text()` 取回未省略的原文。
    """

    def __init__(self, text: str = "", parent=None, mode=Qt.ElideRight):
        super().__init__(parent)
        self._full = text or ""
        self._mode = mode
        pol = self.sizePolicy()
        pol.setHorizontalPolicy(QSizePolicy.Ignored)
        pol.setVerticalPolicy(QSizePolicy.Preferred)
        self.setSizePolicy(pol)
        super().setText(self._full)

    # ---- text ----
    def setText(self, text: str):  # noqa: N802 - Qt 命名
        self._full = text or ""
        self._apply_elide()

    def full_text(self) -> str:
        return self._full

    def _apply_elide(self) -> None:
        w = self.width()
        if w <= 0 or not self._full:
            # 还没布局（宽 0）：先给原文，首帧布局完成后再收窄
            super().setText(self._full)
            return
        super().setText(self.fontMetrics().elidedText(self._full, self._mode, w))

    # ---- size / paint ----
    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt 命名
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event):  # noqa: N802 - Qt 命名
        super().resizeEvent(event)
        self._apply_elide()

    def changeEvent(self, event):  # noqa: N802 - Qt 命名
        # 字体/样式变化后字宽也变 → 重新省略
        super().changeEvent(event)
        self._apply_elide()


# ── pill filter group (Versions / Store category tabs) ──────────────────────
class ChipGroup(QWidget):
    """Mutually-exclusive pill filter row — the reusable replacement for the
    clipboard'd chip loops in Versions & Store.

    Active state is 100 % QSS-driven: buttons carry the ``chip`` cls whose
    ``:checked`` pseudo-state paints the accent pill (see theme.py), so the
    caller never hand-paints styles. Just add it to a layout.
    """

    #: emitted with the newly-active ``key`` on a *user* click.
    changed = Signal(str)

    def __init__(self, options, on_change=None, spacing: int = 6,
                 min_h: int = 32, parent=None):
        """``options``: iterable of ``(key, label)`` pairs."""
        super().__init__(parent)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.buttons: dict = {}            # key → QPushButton (for extra meta)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(spacing)
        for key, label in options:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setMinimumHeight(min_h)
            b.setProperty("cls", "chip")
            b.clicked.connect(lambda _c=False, k=key: self._emit(k))
            self._group.addButton(b)
            self.buttons[key] = b
            lay.addWidget(b)
        if on_change:
            self.changed.connect(on_change)

    def _emit(self, key):
        self.changed.emit(key)

    def current(self) -> str:
        """The active key (``""`` if none)."""
        for key, b in self.buttons.items():
            if b.isChecked():
                return key
        return ""

    def set(self, key: str):
        """Programmatically select a key (no ``changed`` emission)."""
        b = self.buttons.get(key)
        if b is not None:
            b.setChecked(True)

    def set_text(self, key: str, text: str):
        """Update a button's label (for retranslate)."""
        b = self.buttons.get(key)
        if b is not None:
            b.setText(text)


def group_label(text: str) -> QLabel:
    """分组标题（QSS 类 ``cls="group"``）的统一工厂。

    round-112 修一个全局布局坑：QSS 的 ``padding`` **不计入 QLabel 的
    sizeHint**（Qt 的 sizeHint 只按当前 font 度量），布局便只分配字高，
    渲染时溢出的部分被紧随其后的控件盖住 —— 成就页「分组标题被卡片压住
    一半」即此根因；全部 10 处调用点同病，只是多数背景同色看不出来。

    因此：
    * 垂直/水平间距改用 :meth:`setContentsMargins`（会进 sizeHint）；
    * 字号/字重在代码里显式设置（QSS 的 ``font-size`` 同样不进 sizeHint）；
    * QSS 规则只保留颜色。
    """
    from . import theme as _theme
    lb = QLabel(text)
    lb.setProperty("cls", "group")
    f = lb.font()
    f.setPixelSize(_theme.F_LG)
    f.setBold(True)
    lb.setFont(f)
    lb.setContentsMargins(2, 4, 2, 4)
    return lb
