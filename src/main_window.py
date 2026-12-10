"""
MainWindow: left nav + top bar + content stack + status bar.

Phase 3 scope:
  - Home page: launches the current instance with a real, progress-reporting
    install + launch pipeline (minecraft-launcher-lib under the hood).
  - Instances / Mods / Store / Versions: fully populated pages.
  - Account: real Microsoft device-code login (or offline) via LoginDialog.
"""
import os

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QListWidget, QListWidgetItem, QStackedWidget,
    QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QProgressBar, QMenu, QComboBox, QScrollArea, QSizePolicy,
    QLineEdit, QStyledItemDelegate, QStyleOptionViewItem, QStyle, QListView,
    QApplication, QAbstractButton,
)
from PySide6.QtCore import (Qt, QSize, QPoint, QPointF, QTimer, QEvent, QObject,
                            QRectF, QByteArray, Signal)
from PySide6.QtGui import (QFont, QIcon, QPainter, QPainterPath, QColor, QPixmap,
                           QCursor, QRadialGradient)
from PySide6.QtSvg import QSvgRenderer

from .theme import (COLORS, RoundedCard, set_theme_mode, get_theme_mode,
                    on_theme_change, F_MD, F_SM, with_alpha, MOTION_QUICK_MS,
                    MOTION_SETTLE_MS)
from .effects import (
    LightTrailCard, set_effects_enabled, set_reduce_motion, set_window_opacity,
    fade_page_transition, motion_ms,
)
from .icons import icon, on_accent, screen_dpr
from .feedback import apply_feedback_to_button, FeedbackConfig, sync_feedback_colors_from_theme
from .i18n import t
from src.instances import manager, Instance
from src.pages_instances import InstancesPage, ModsPage
from src.pages_browse import VersionsPage, StorePage
from .frameless import FramelessHelper
from .worker import ProgressWorker
from .launch import launch_instance
from .core.saves import quick_play_args
from .settings_dialog import load_config, save_config, SettingsPage
from .accounts import manager as accounts_manager, type_label, launch_identity
from .paths import get_data_dir, get_resource_path
from .skins import manager as skin_manager
from .skin_render import render_head, render_skin_frames, skin_model
from .brand import APP_DISPLAY, APP_VERSION
from . import brand_custom
from . import instance_art
from . import features
from . import slim
from . import ui_kit
from .win_rounded import enable_win11_round_corners


def _boot_trace(msg: str) -> None:
    """round-83 启动定位打点（定位后移除）。写入启动器根目录 _startup.log。"""
    try:
        _log_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "_startup.log"
        )
        with open(_log_path, "a", encoding="utf-8") as _f:
            _f.write("M " + msg + "\n")
    except Exception:
        pass

# Nav keys are stable; labels are resolved lazily so a language switch really
# re-translates the sidebar (t() is evaluated at call time, not import time).
NAV_KEYS = [
    ("nav.home", "home"),
    ("nav.instances", "instances"),
    ("nav.mods", "mods"),
    ("nav.store", "store"),
    ("nav.versions", "versions"),
    ("lobby.nav_lobby", "lobby"),
    ("nav.account", "account"),
    ("nav.settings", "settings"),
]


NAV_ITEMS = NAV_KEYS  # index-compatible alias: NAV_ITEMS[i][1] is still the key

# AC 布局左侧导航分组（对标主流的功能分化）。
# 每项：(分组标题键 or None=不分组的独立主项, [(label键, key), ...])
# round-236：恢复「模组」与「版本库」到侧栏「游戏」分组，聚合同类功能。
NAV_GROUPS = [
    (None, [("nav.home", "home")]),                                  # 启动（主项）
    ("nav.group.game", [
        ("nav.instances", "instances"),
        ("nav.mods", "mods"),
        ("nav.versions", "versions"),
    ]),
    ("nav.group.resource", [("nav.store", "store")]),
    ("nav.group.multiplayer", [("lobby.nav_lobby", "lobby")]),
    ("nav.group.tools", [("pcl2.nav_toolbox", "toolbox")]),
    ("nav.group.system", [("nav.account", "account"), ("nav.settings", "settings")]),
]

# 「参数没传」的哨兵。None 在换肤语境里是**有意义的实参**
# （pack=None 表示"卸掉主题包回到默认"），所以不能拿 None 当默认值。
_UNSET = object()

# Stack index of every page — single source of truth for BOTH nav layouts
# (AC left sidebar and the optional top-bar). Add a new page here and it
# becomes reachable from whichever nav includes its key.
# round-167：音乐/成就/控制台已移出核心栈，改为可删除功能扩展包，
# 动态页面从 FEATURE_BASE_INDEX 起编号（见 _register_feature_pack）。
STACK_INDEX = {
    "home": 0, "instances": 1, "mods": 2, "store": 3,
    "versions": 4, "lobby": 5, "settings": 6, "toolbox": 7,
}
FEATURE_BASE_INDEX = 8
# 设置页里的旧入口 key → 功能包 id（包被删除时点击回首页并提示）
FEATURE_ALIASES = {"music": "music", "achievements": "achievements",
                   "console": "console"}

# ── top-bar navigation model (optional layout, chosen in settings) ──
# 对齐真实顶栏（顶部导航）：
# 启动 / 下载 / 联机 / 设置 / 更多。
# 未实现的功能走 placeholder 页面（"敬请期待"），入口先占位。
PCL2_TOP = [
    ("pcl2.nav_launch", "launch"),     # BtnTitleSelect0 → 启动
    ("pcl2.nav_download", "download"), # BtnTitleSelect1 → 下载
    ("pcl2.nav_online", "online"),     # BtnTitleSelect2 → 联机
    ("nav.settings", "settings"),      # BtnTitleSelect3 → 设置
    ("pcl2.nav_more", "more"),         # BtnTitleSelect4 → 更多
]
# Context sidebar shown under each top pill (empty list = no sidebar for that tab).
PCL2_SIDEBAR = {
    # 启动页：主页 + 实例列表（主页左侧是实例/版本选择）
    "launch": [
        ("nav.home", "home"),
        ("nav.instances", "instances"),
    ],
    # 下载页：版本库 / 资源中心 / 模组（下载分类）
    "download": [
        ("nav.versions", "versions"),
        ("nav.store", "store"),
        ("nav.mods", "mods"),
    ],
    # 联机页：大厅（round-79b：从“敬请期待”升级为真实大厅页面）
    "online": [
        ("lobby.title", "lobby"),
    ],
    # 设置页
    "settings": [],
    # 更多页：工具 / 大厅 / 占位
    "more": [
        ("pcl2.nav_toolbox", "toolbox"),
        ("lobby.title", "lobby"),
    ],
}

# Fallback account used when the user hasn't logged in (offline single-player).
OFFLINE_ACCOUNT = {"username": "Player", "uuid": "", "token": ""}

# Minimum free space (MB) required on the game disk before launching.
# Covers world saves, logs, region files and mod caches. Deliberately a fixed
# constant: the old formula (RAM + 2 GB) had no causal relation to disk need.
MIN_FREE_DISK_MB = 3072


def _commit_headroom_mb() -> int | None:
    """可提交内存余量（MB）= CommitLimit - CommitTotal。

    判断「能不能给 JVM 分配 N MB 堆」的正确指标。JVM 堆是*虚拟预留 + 按需提交*，
    别的进程占着物理内存并不代表提交不了新内存；反过来，提交额度用尽时哪怕物理
    内存还空着，分配也会立刻失败。Windows 用 psapi.GetPerformanceInfo 读提交
    计数器（CommitLimit = 物理内存 + 页面文件），其他平台/失败返回 None（调用方
    跳过警告——宁可漏报不误报）。

    历史教训：曾用 GlobalMemoryStatusEx.ullAvailPhys（当前可用物理内存）去比
    -Xmx 堆上限，在 16GB 机器上被别的程序吃掉 13GB 时误报「内存不足」。

    注意结构体布局：x64 内核的计数器是 64 位（sizeof = 104），MSDN 上那份
    全 DWORD 的 56 字节布局只在 x86 成立——用错布局 GetPerformanceInfo 直接
    返回 FALSE。这里用 c_size_t（x64=8 / x86=4）自适应，指针宽度与内核一致。
    """
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class _PERFORMANCE_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("CommitTotal", ctypes.c_size_t),
                    ("CommitLimit", ctypes.c_size_t),
                    ("CommitPeak", ctypes.c_size_t),
                    ("PhysicalTotal", ctypes.c_size_t),
                    ("PhysicalAvailable", ctypes.c_size_t),
                    ("SystemCache", ctypes.c_size_t),
                    ("KernelTotal", ctypes.c_size_t),
                    ("KernelPaged", ctypes.c_size_t),
                    ("KernelNonpaged", ctypes.c_size_t),
                    ("PageSize", ctypes.c_size_t),
                    ("HandleCount", wintypes.DWORD),
                    ("ProcessCount", wintypes.DWORD),
                    ("ThreadCount", wintypes.DWORD),
                ]

            pi = _PERFORMANCE_INFORMATION()
            pi.cb = ctypes.sizeof(_PERFORMANCE_INFORMATION)
            ok = ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(pi), pi.cb)
            if ok and pi.PageSize:
                # CommitTotal / CommitLimit 单位是「页」，要乘 PageSize 才是字节
                headroom = (int(pi.CommitLimit) - int(pi.CommitTotal)) * int(pi.PageSize)
                return max(0, headroom // (1024 * 1024))
        return None
    except Exception:  # noqa: BLE001 - 取不到就跳过警告
        return None


class _InstanceCard(LightTrailCard):
    """A clickable instance tile for the home instance-grid (mainstream style
    style). Clicking the card body selects it as the current instance; the
    embedded play button launches it directly."""

    def __init__(self, inst, is_current, on_select, on_play, on_health=None, parent=None):
        # round-50 首页实例网格流光：低强度慢速，视觉整洁
        super().__init__(
            radius=14, parent=parent,
            border_color=COLORS["accent"] if is_current else COLORS["border"],
            border_width=2 if is_current else 1,
            strength=0.5, speed=0.7,
        )
        self._inst = inst
        self._is_current = bool(is_current)
        self._on_select_cb = on_select
        self._on_play_cb = on_play
        self._on_health_cb = on_health
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(144)
        # 允许高度随内容撑开（早年固定高度会裁掉底部播放钮/时间行）
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)

        vl = QVBoxLayout(self)
        vl.setContentsMargins(16, 14, 16, 14)
        vl.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(10)
        ic = QLabel()
        _pm = instance_art.icon_pixmap(getattr(inst, "icon_path", ""), 26,
                                       radius=7)
        ic.setPixmap(_pm if _pm is not None
                     else icon("instances").pixmap(22, 22))
        top.addWidget(ic)
        name = ui_kit.ElidedLabel(inst.name or "—")
        name.setProperty("cls", "big")
        name.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        top.addWidget(name, stretch=1)
        if getattr(inst, "favorite", False):
            star = QLabel("★")
            star.setStyleSheet("color:%s;font-size:13px;" % COLORS["accent"])
            star.setToolTip(t("inst.favorite"))
            self._star_lbl = star
            top.addWidget(star)
        src = getattr(inst, "launcher", "AC") or "AC"
        if src != "AC":
            from .instances import launcher_label
            # round-86 导入实例允许显示来源启动器名（如 PCL2 / HMCL）。
            # round-100：走中性 badge 类（旧 accent22 底 + text_main 字——
            # accent22 是错误 alpha（#RRGGBBAA），且强调色不铺底）。
            badge = QLabel(launcher_label(src, show_original=True))
            badge.setProperty("cls", "badge")
            top.addWidget(badge)
        if is_current:
            from .ui_kit import accent_text, state_pix
            _cur = QWidget()
            _cl = QHBoxLayout(_cur)
            _cl.setContentsMargins(0, 0, 0, 0)
            _cl.setSpacing(4)
            _ci = QLabel()
            _ci.setPixmap(state_pix("running", accent_text(), 11))
            _ci.setFixedSize(12, 12)
            _ct = QLabel(t("home.current"))
            _ct.setStyleSheet(f"color:{accent_text()}; font-size:10px; font-weight:600;")
            self._cur_icon = _ci
            self._cur_label = _ct
            _cl.addWidget(_ci)
            _cl.addWidget(_ct)
            top.addWidget(_cur)
        vl.addLayout(top)

        det = QLabel(
            f"{inst.game_version or '?'}  ·  {getattr(inst, 'loader', 'vanilla') or 'vanilla'}"
        )
        det.setProperty("cls", "sub")
        vl.addWidget(det)
        vl.addStretch(1)

        bot = QHBoxLayout()
        bot.setSpacing(8)
        last = getattr(inst, "last_played", None)
        last_txt = ""
        if last:
            try:
                import datetime as _dt
                last_txt = t("home.last_played",
                             time=_dt.datetime.fromtimestamp(last).strftime("%m-%d %H:%M"))
            except Exception:
                last_txt = ""
        last_lbl = QLabel(last_txt)
        last_lbl.setProperty("cls", "sub")
        bot.addWidget(last_lbl, stretch=1)

        # 实例体检按钮（🩺）——点击打开 HealthDialog
        health_btn = QPushButton()
        health_btn.setIcon(icon("repair"))
        health_btn.setIconSize(QSize(18, 18))
        health_btn.setFixedSize(36, 36)
        health_btn.setCursor(Qt.PointingHandCursor)
        health_btn.setToolTip(t("health.title"))
        health_btn.setProperty("cls", "surface")
        from .theme import COLORS as _C2
        health_btn.setStyleSheet(
            f"QPushButton {{ background: {_C2['bg_card']}; color: {_C2['text_main']}; "
            f"border: 1px solid {_C2['border']}; border-radius: 9px; padding: 0; }}"
            f"QPushButton:hover {{ background: {_C2['bg_hover']}; border-color: {_C2['accent']}; }}"
        )
        health_btn.clicked.connect(lambda *a: self._emit_health())
        self._health_btn = health_btn
        bot.addWidget(health_btn)

        play_btn = QPushButton()
        play_btn.setIcon(on_accent("play"))
        play_btn.setIconSize(QSize(20, 20))
        play_btn.setProperty("cls", "accent")
        play_btn.setCursor(Qt.PointingHandCursor)
        play_btn.setFixedSize(40, 40)
        play_btn.setToolTip(t("home.play"))
        # round-91 跟随自定义 accent：强调色底 + 自适应文字色。
        # round-146：去掉 2px accent_press 描边——浅色主题下它是近黑深紫，
        # 按钮四周一圈「黑边/紫边」（浅色主题下的圆角黑框）。与 QSS
        # QPushButton[cls="play"] 统一为无边框。
        from .theme import COLORS as _C
        play_btn.setStyleSheet(
            f"QPushButton {{ background: {_C['accent']}; color: {_C['text_on_accent']}; "
            f"border: none; border-radius: 10px; padding: 0; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {_C['accent_hover']}; }}"
        )
        play_btn.clicked.connect(lambda *a: self._emit_play())
        self._play_btn = play_btn
        bot.addWidget(play_btn)
        vl.addLayout(bot)

    def retheme(self):
        """round-260 批次2：换肤后刷新构造期写死的内联色。

        只改颜色 / 描边 / 同尺寸图标，不改变任何布局几何（round-218 的
        ElidedLabel 对同步构建期几何敏感，绝不能在这里重建控件）。
        """
        from .ui_kit import accent_text, state_pix
        self.set_border(COLORS["accent"] if self._is_current
                        else COLORS["border"], 2 if self._is_current else 1)
        star = getattr(self, "_star_lbl", None)
        if star is not None:
            star.setStyleSheet("color:%s;font-size:13px;" % COLORS["accent"])
        ci = getattr(self, "_cur_icon", None)
        if ci is not None:
            ci.setPixmap(state_pix("running", accent_text(), 11))
        ct = getattr(self, "_cur_label", None)
        if ct is not None:
            ct.setStyleSheet(
                f"color:{accent_text()}; font-size:10px; font-weight:600;")
        hb = getattr(self, "_health_btn", None)
        if hb is not None:
            hb.setStyleSheet(
                f"QPushButton {{ background: {COLORS['bg_card']}; "
                f"color: {COLORS['text_main']}; "
                f"border: 1px solid {COLORS['border']}; "
                f"border-radius: 9px; padding: 0; }}"
                f"QPushButton:hover {{ background: {COLORS['bg_hover']}; "
                f"border-color: {COLORS['accent']}; }}")
        pb = getattr(self, "_play_btn", None)
        if pb is not None:
            pb.setStyleSheet(
                f"QPushButton {{ background: {COLORS['accent']}; "
                f"color: {COLORS['text_on_accent']}; "
                f"border: none; border-radius: 10px; padding: 0; "
                f"font-weight: 600; }}"
                f"QPushButton:hover {{ background: {COLORS['accent_hover']}; }}")

    def _emit_play(self):
        self._on_play_cb(self._inst.id)

    def _emit_health(self):
        if hasattr(self, "_on_health_cb") and self._on_health_cb:
            self._on_health_cb(self._inst.id)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._on_select_cb(self._inst.id)
        super().mouseReleaseEvent(e)


class _AttentionRow(QFrame):
    """首页「需要留意 / 继续」一行（round-153）。

    整行可点，右侧按钮是同一动作的显式入口。样式走主题 QSS 的
    ``QFrame[cls="card"]``，随明暗主题切换，不写死颜色。
    """

    def __init__(self, item, on_action, parent=None):
        super().__init__(parent)
        self.setProperty("cls", "card")
        self._item = item
        self._on_action = on_action
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(46)

        h = QHBoxLayout(self)
        h.setContentsMargins(14, 9, 12, 9)
        h.setSpacing(10)

        self._dot = QLabel("●")
        self._retheme_dot()
        h.addWidget(self._dot, alignment=Qt.AlignVCenter)

        try:
            title = t(item.title_key, **(item.meta or {}))
        except Exception:  # noqa: BLE001 - 缺键不该让整行消失
            title = item.title_key
        text = f"{item.instance_name}  ·  {title}" if item.instance_name else title
        lbl = QLabel(text)
        lbl.setStyleSheet("font-size: 13px;")
        lbl.setWordWrap(True)
        h.addWidget(lbl, stretch=1)

        if item.more:
            more = QLabel(t("home.attn.more", n=item.more))
            more.setProperty("cls", "sub")
            more.setStyleSheet("font-size: 11px;")
            h.addWidget(more, alignment=Qt.AlignVCenter)

        btn = QPushButton(t(item.action_key))
        btn.setProperty("cls", "secondary")
        btn.setMinimumHeight(28)
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(lambda *_: self._on_action(self._item))
        h.addWidget(btn, alignment=Qt.AlignVCenter)

    def _retheme_dot(self) -> None:
        """严重度圆点的内联色随主题刷新（QSS 管不到它）。"""
        sev = getattr(self._item, "severity", "")
        if sev == "critical":
            color = COLORS.get("danger", "#EF4444")
        elif sev == "warning":
            color = "#F59E0B"
        else:
            color = COLORS.get("accent", "#7C3AED")
        try:
            self._dot.setStyleSheet(f"color: {color}; font-size: 11px;")
        except Exception:  # noqa: BLE001 - 控件已销毁
            pass

    def retheme(self) -> None:
        self._retheme_dot()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._on_action(self._item)
        super().mouseReleaseEvent(e)


class _CharStage(QWidget):
    """Borderless character showcase: soft accent spotlight behind the model
    and a radial ground shadow under the feet.  No card / plinth outline — the
    previous version painted a pale filled panel inside the character card,
    which read as a "card inside a card" (user feedback).  Clicking the model
    opens the skin library, like mainstream launchers treat the avatar as a
    live profile surface."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pm: QPixmap | None = None
        # round-125: pre-rendered turntable frames + idle spin (the card used
        # to show one frozen frame, which read as a statue next to PCL2/HMCL).
        self._frames: list[QPixmap] = []
        self._frame_idx = 0
        self._anim = QTimer(self)
        self._anim.setInterval(55)          # ≈18 fps for a 30-frame turn
        self._anim.timeout.connect(self._advance_frame)
        # round-130：支持拖动旋转（此前仅自动旋转）。
        self._drag_x: float | None = None
        self._drag_accum = 0.0
        self._drag_total = 0.0
        self.setFixedSize(216, 248)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setCursor(Qt.PointingHandCursor)

    def set_skin(self, pm: QPixmap | None) -> None:
        self._pm = pm if (pm is not None and not pm.isNull()) else None
        self._frames = []
        self._anim.stop()
        self.update()

    def set_frames(self, frames: list[QPixmap] | None) -> None:
        """Show a pre-rendered idle-spin turntable (falls back to none)."""
        self._frames = [f for f in (frames or []) if f is not None and not f.isNull()]
        self._frame_idx = 0
        if self._frames and self.isVisible():
            self._anim.start()
        else:
            self._anim.stop()
        self.update()

    def _advance_frame(self) -> None:
        if not self._frames:
            self._anim.stop()
            return
        self._frame_idx = (self._frame_idx + 1) % len(self._frames)
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        if self._frames:
            self._anim.start()

    def hideEvent(self, e):
        self._anim.stop()
        super().hideEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag_x = e.position().x()
            self._drag_accum = 0.0
            self._drag_total = 0.0
            if self._frames:
                self._anim.stop()      # 拖的时候由手指控制角度
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag_x is not None and self._frames:
            x = e.position().x()
            dx = x - self._drag_x
            self._drag_x = x
            self._drag_total += abs(dx)
            # 10px 走一帧（30 帧 ≈ 300px 转一圈），方向跟随拖动。
            self._drag_accum += dx
            steps = int(self._drag_accum / 10.0)
            if steps:
                self._drag_accum -= steps * 10.0
                self._frame_idx = (self._frame_idx + steps) % len(self._frames)
                self.update()
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._drag_x is not None:
            dragged = self._drag_total >= 4.0
            self._drag_x = None
            self.setCursor(Qt.PointingHandCursor)
            if self._frames and self.isVisible():
                self._anim.start()     # 松手后继续缓慢自转
            if not dragged:            # 没拖动才算点击（打开皮肤库）
                self.clicked.emit()
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()

        # Spotlight: soft accent halo centred on the body, fading to nothing.
        glow = QRadialGradient(w / 2.0, h * 0.42, w * 0.54)
        glow.setColorAt(0.0, QColor(with_alpha(COLORS["accent"], 40)))
        glow.setColorAt(0.55, QColor(with_alpha(COLORS["accent"], 13)))
        glow.setColorAt(1.0, QColor(with_alpha(COLORS["accent"], 0)))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(w / 2.0, h * 0.42), w * 0.54, h * 0.47)

        pm = (self._frames[self._frame_idx] if self._frames else self._pm)
        if pm is not None:
            dark = get_theme_mode() == "dark"
            # Ground shadow: radial gradient squashed into an ellipse so the
            # falloff is soft on every edge (a flat ellipse looked like a pill).
            p.save()
            # Centre the ellipse on the feet line (the model is drawn 10px
            # above the stage bottom) so the lower half reads as floor contact
            # instead of a smudge hidden behind the legs.
            p.translate(w / 2.0, h - 10.0)
            p.scale(1.0, 0.2)
            shadow = QRadialGradient(0, 0, 58)
            a = 110 if dark else 52
            shadow.setColorAt(0.0, QColor(0, 0, 0, a))
            shadow.setColorAt(0.6, QColor(0, 0, 0, int(a * 0.32)))
            shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setBrush(shadow)
            p.drawEllipse(QPointF(0, 0), 58, 58)
            p.restore()
            # Pixmaps carry devicePixelRatio, so use their *logical* size.
            lw = pm.width() / max(1e-3, pm.devicePixelRatio())
            lh = pm.height() / max(1e-3, pm.devicePixelRatio())
            p.drawPixmap(int((w - lw) / 2), int(h - lh - 10), pm)
        p.end()


class _Combo(QComboBox):
    """QComboBox with an explicit chevron.

    The global QSS styles ``QComboBox::drop-down`` (width 24, no image), which
    makes Qt skip the native arrow — every combo in the app looked like a plain
    text field.  Painting the chevron ourselves keeps it theme-aware without
    shipping per-theme arrow assets.
    """

    def paintEvent(self, e):
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pen = p.pen()
        pen.setColor(QColor(COLORS["text_sub"]))
        pen.setWidthF(1.6)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        cx = self.width() - 16
        cy = self.height() / 2.0
        p.drawLine(QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2))
        p.drawLine(QPointF(cx, cy + 2), QPointF(cx + 4, cy - 2))
        p.end()


class HomePage(QWidget):
    def __init__(self, on_play, get_current_instance, cfg,
                 on_open_settings=None, on_open_instances=None,
                 on_open_versions=None, on_open_mods=None,
                 on_open_server_favorites=None,
                 list_instances=None, set_current_instance=None,
                 on_scan_done=None, inst_mgr=None, parent=None):
        super().__init__(parent)
        self.on_play = on_play
        self.get_current_instance = get_current_instance
        self.list_instances = (list_instances or (lambda: []))
        self.set_current_instance = (set_current_instance or (lambda _id: None))
        self.cfg = cfg
        self.on_open_settings = on_open_settings
        self.on_open_instances = on_open_instances
        self.on_open_versions = on_open_versions
        self.on_open_mods = on_open_mods
        self.on_open_server_favorites = on_open_server_favorites
        self.on_scan_done = on_scan_done  # fired after the scan dialog closes
        self.inst_mgr = inst_mgr  # optional; used by the "refresh list" chip
        self._rebuilding = False  # guard against rapid-fire rebuild() calls
        self._scan_panel = None  # embedded ScanPanel, when active
        # The wallpaper backdrop lives on the main window (round-119) so it
        # spans every page and the title bar, not just the home page. HomePage
        # only keeps the label-contrast helper for text drawn on top of it.
        # 退出时若全景加载线程还在跑，销毁运行中的 QThread 会直接 abort——
        # 退出前等它结束。挂在 main.py 的 aboutToQuit 上（统一收口），这里
        # 只负责把首页这块壁纸接好。

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.content = QWidget()
        self.content.setAttribute(Qt.WA_TranslucentBackground, True)
        root.addWidget(self.content, stretch=1)
        # Defer wallpaper (esp. video) init OFF the constructor: a media-backend
        # hiccup during synchronous QMediaPlayer init must never stall
        # MainWindow construction or leave the splash screen hanging.
        QTimer.singleShot(0, lambda: self._apply_wallpaper(version_id=self._current_version_id()))
        self._build()
        _boot_trace("6.55 home._build done")
        # 延后到事件循环再扫盘刷新，避免阻塞 MainWindow 构造（启动提速）。
        QTimer.singleShot(0, self._refresh)
        self.apply_topmost(bool(self.cfg.get("topmost", False)))

    def apply_topmost(self, on: bool) -> None:
        """round-79b：窗口置顶开关。设置页即时生效；显示中改 flag 后需
        重新 show 一次 Qt 才应用新 hint（单 flag 变更不搬动窗口位置）。"""
        try:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(on))
            if self.isVisible():
                self.show()
        except Exception:  # noqa: BLE001 - 个别平台不支持时不打扰玩家
            pass

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # round-147：壁纸垫底自 round-144b 起挂在**主窗**上（要盖住标题栏、
        # 侧栏和状态栏），几何必须跟主窗走。此前这里用的是首页自己的
        # rect()（内容区大小，比窗口小一圈），于是切页/滚动条出现等任何
        # 触发首页重排的动作，都把壁纸裁成内容区大小 —— 表现为
        # 「点侧栏操作壁纸被拉伸缩小」正是这条路径。
        win = self.window()
        _bd = getattr(win, "backdrop", None)
        if _bd is not None:
            _bd.setGeometry(win.rect())
            _bd.lower()

    # ── (re)build the ac_default home layout ──
    @staticmethod
    def _clear_layout(layout):
        """Recursively tear down a layout and **synchronously** delete all child
        widgets / sub-layouts.

        Uses ``shiboken6.delete`` (C++-level immediate disposal) instead of
        ``deleteLater()`` so that a rapid second ``_build()`` call never sees
        orphan widgets from the previous pass still alive in the widget tree.
        ``shiboken6.delete`` is the PySide6 equivalent of PyQt's ``sip.delete``;
        falling back to ``deleteLater()`` if shiboken isn't available or the
        object is already gone.
        """
        if layout is None:
            return
        try:
            while layout.count():
                item = layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)       # detach immediately
                    try:
                        from shiboken6 import delete as _sh_delete
                        _sh_delete(w)      # synchronous C++ deletion
                    except Exception:
                        w.deleteLater()   # fallback async
                else:
                    HomePage._clear_layout(item.layout())
            # Detach from parent so a new layout can be installed.
            if layout.parentWidget() is not None:
                QWidget().setLayout(layout)
        except RuntimeError:
            # C++ object already deleted (libshiboken) — nothing to clear.
            pass

    def _build(self):
        # 彻底替换 content 容器（旧 widget 同步删除），避免快速 rebuild
        # 时旧控件异步删除导致屏幕上出现"双面板"残留。
        self._replace_content()
        # round-104：三套启动器模板（pcl_card / hmcl_list / modrinth_modern）
        # 已删除，首页固定使用 ac_default。
        # 整个首页包一层 QScrollArea：1100×720 窗口下垂直内容（统计条 + hero
        # + 实例网格 + 日志 + 快捷行）远超视口，不滚动就会被 Qt 硬压缩导致
        # 显示不全。滚动时背景壁纸保持固定（scroll 透明、backdrop 在底层）。
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # round-121: an inline stylesheet here ("background: transparent;
        # border: none;") cascades to EVERY descendant and wiped the styled
        # background/border of the instance combo and any input on the home
        # page (the selector made it look like bare text). The global QSS
        # already styles QScrollArea itself; only the viewport needs to be
        # see-through for the wallpaper.
        scroll.viewport().setAutoFillBackground(False)
        inner = QWidget()
        inner.setAttribute(Qt.WA_TranslucentBackground, True)
        scroll.setWidget(inner)
        outer = QVBoxLayout(self.content)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        lay = QVBoxLayout(inner)
        lay.setContentsMargins(48, 32, 48, 32)
        lay.setSpacing(16)
        _boot_trace("7.0 build start style=ac_default")
        self._build_ac_default(lay)
        _boot_trace("7.5 build done")
        lay.addStretch(1)
        # 控件是重建出来的，落到壁纸上的文字样式要再套一次。
        self._refresh_overlay_style()

    def _replace_content(self):
        """Swap ``self.content`` out for a fresh QWidget, deleting the old one
        synchronously. Single-widget tear-down is more bulletproof than walking
        an entire layout (which can leave transient orphans during very rapid
        rebuilds) — the old C++ object is destroyed immediately, so its visual
        frame cannot bleed into the next."""
        root = self.layout()
        if root is None:
            return
        idx = root.indexOf(self.content)
        if idx < 0:
            return
        # Detach first, then schedule deletion — using deleteLater (not shiboken
        # delete) avoids the C++ object surviving across the new insertWidget
        # call when the widget still has queued paint events, which previously
        # manifested as "double home/instances" cards.
        old = self.content
        root.removeWidget(old)
        old.hide()  # drop any pending paints before delete
        old.setParent(None)
        old.deleteLater()
        new_content = QWidget()
        new_content.setAttribute(Qt.WA_TranslucentBackground, True)
        root.insertWidget(idx, new_content, stretch=1)
        self.content = new_content

    def rebuild(self):
        """Tear down and rebuild (used on style / language change)."""
        if self._rebuilding:
            return
        self._rebuilding = True
        try:
            self._apply_wallpaper(version_id=self._current_version_id())
            self._build()
            self._refresh()
        finally:
            self._rebuilding = False

    def retranslate_ui(self):
        """Language switched — re-render all text from scratch."""
        self.rebuild()
        # home 已通过 rebuild 重建；其他页面是独立 stack widget，必须各自
        # reload 才能用新语言重画文字（否则切到 settings 后仍是英文标签）。
        if hasattr(self, "settings_page") and self.settings_page is not None:
            self.settings_page.reload()

    # ── shared widget factories ──
    def _title_block(self, lay):
        # 紧凑品牌行：标题 + 副语并排，减少首页纵向堆叠感（对齐简洁启动器）。
        row = QHBoxLayout()
        row.setSpacing(14)
        head = QLabel(t("home.title"))
        head.setProperty("cls", "title")
        row.addWidget(head)
        sub = QLabel(t("home.subtitle"))
        sub.setProperty("cls", "sub")
        sub.setStyleSheet("font-size: 12px;")
        row.addWidget(sub, alignment=Qt.AlignBottom)
        row.addStretch(1)
        lay.addLayout(row)
        # 品牌副语直接落在壁纸上（不在卡片里）——全景背景时需提亮，
        # 由 _refresh_overlay_style() 统一处理。
        self.brand_sub = sub

    def _on_inst_changed(self, index: int):
        if index < 0:
            return
        inst_id = self.inst_combo.currentData()
        if inst_id:
            self.set_current_instance(inst_id)
            self._refresh()
            # round-145 修「版本背景不会根据选择的版本切换」：此前只有
            # 实例页 current_changed（懒构建，未打开过就没有连接）会触发
            # 重绘，首页下拉切实例时背景纹丝不动。这里直接重 apply ——
            # panorama 同 key 早退，重复调用无副作用。
            self._apply_wallpaper(version_id=self._current_version_id())

    def _make_play_btn(self) -> QPushButton:
        """Hero / lobby 的"启动游戏"大按钮——必须一眼可见。

        紫色实色 + 白字 + 明显边框 + 投影，padding 充足，minHeight 60，
        文字 18px Bold。边框用深紫（不是白——round-32 颜色统一深色系）。
        """
        b = QPushButton(t("home.play"))
        # round-105 修「切换主题色后此按钮仍是旧色」：改用 QSS 类 play，
        # QSS 内用 $accent 变量，随 apply_qss 重新着色。原内联 setStyleSheet
        # 在构造时把当时的 accent 冻死，之后切 accent 不会更新（而侧边栏走
        # 全局 QSS 会更新），于是出现「侧边栏金黄、按钮还紫」的分裂。
        b.setProperty("cls", "play")
        b.setMinimumHeight(60)
        b.setMinimumWidth(160)
        b.setFont(QFont("Segoe UI", 18, QFont.Weight.Bold))
        b.setCursor(Qt.PointingHandCursor)
        b.setIcon(on_accent("play"))
        b.setIconSize(QSize(24, 24))
        b.clicked.connect(self._on_play)
        # round-236: 增强反馈感——按下缩放 + 焦点环
        apply_feedback_to_button(b, press_scale=True, focus_ring=True)
        return b

    # ── four style layouts ──
    def _build_ac_default(self, lay):
        _boot_trace("7.1 ac_default entry")
        self._title_block(lay)

        # round-107 极简首页：删除「统御统计条」（已接管/来源/待修复）——信息与
        # 实例页重复，且首页越堆越繁杂。

        # ── hero 单卡（round-121）：左「实例 + 启动」，右「角色立绘」──
        # 旧版把实例卡与角色卡拆成两张：角色卡里 96px 平面小人 + 36px 披风
        # 缩略图 + 一片空白台座，观感像占位图。主流
        # 启动器（PCL2 / HMCL / BakaXL）都把大尺寸角色放进启动面板本身，作为
        # 账号区的视觉锚点——合并为一张卡后不再有「卡中卡」和小空台，右侧
        # 200×240 三分之四视角角色直接站在柔光台上，披风穿在身上。
        # round-147：去掉 accent_border=3 的左侧紫色竖条 —— 浅色主题下按钮留黑边/紫边
        # 「图片中按钮留黑边/紫边等不好看，就是说这些按钮留边都不太好看」，
        # round-146 已删掉侧栏选中条的同类竖条，首页 hero 这条是遗漏。
        hero = RoundedCard(radius=18)
        hero.setMinimumHeight(400)
        # 空态门面：没有实例/账号时 hero 内容少，400px 只剩一团光晕+大片空白，
        # 观感像没做完。按有无实例自适应（空 300 / 有 400），_refresh 驱动。
        self.hero_card = hero
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(32, 24, 26, 22)
        hl.setSpacing(26)

        # 左：当前实例身份 + 启动（文字色走全局 token）
        left = QVBoxLayout()
        left.setSpacing(8)
        inst_eyebrow = QLabel(t("home.instance"))
        inst_eyebrow.setStyleSheet(
            f"color: {COLORS['accent']}; font-size: 11px; font-weight: 600;"
            " letter-spacing: 1px;")
        left.addWidget(inst_eyebrow)
        name_row = QHBoxLayout()
        name_row.setSpacing(10)
        name = QLabel("—")
        name.setFont(QFont("Segoe UI", 26, QFont.Weight.Bold))
        name_row.addWidget(name)
        # 来源徽章（各主流启动器…）——控制中枢叙事：这个实例从哪个启动器接管
        self.src_badge = QLabel("")
        self.src_badge.setProperty("cls", "badge")
        self.src_badge.setVisible(False)
        name_row.addWidget(self.src_badge, alignment=Qt.AlignBottom)
        name_row.addStretch(1)
        left.addLayout(name_row)
        detail = QLabel("")
        detail.setProperty("cls", "sub")
        detail.setStyleSheet("font-size: 12px;")
        left.addWidget(detail)
        left.addSpacing(6)
        self.inst_combo = _Combo()
        self.inst_combo.setMinimumHeight(38)
        self.inst_combo.setMaximumWidth(420)
        self.inst_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        # 全局 instance-selector 类（与侧栏实例下拉同一视觉）
        self.inst_combo.setProperty("cls", "instance-selector")
        self.inst_combo.currentIndexChanged.connect(self._on_inst_changed)
        left.addWidget(self.inst_combo)
        left.addSpacing(12)
        # Empty-state next step: a disabled "Play" with nothing to play is a
        # dead end. Offer the actual first action instead.
        self.empty_cta = QPushButton(t("home.download_version"))
        self.empty_cta.setProperty("cls", "secondary")
        self.empty_cta.setMinimumHeight(38)
        self.empty_cta.setMinimumWidth(128)
        self.empty_cta.setCursor(Qt.PointingHandCursor)
        self.empty_cta.setVisible(False)
        self.empty_cta.clicked.connect(self._open_versions)
        apply_feedback_to_button(self.empty_cta, press_scale=True, focus_ring=True)
        left.addWidget(self.empty_cta, alignment=Qt.AlignLeft)
        left.addStretch(1)

        # 启动 / 结束：卡片左下角落位，形成「身份在上、行动在下」的锚点
        play_row = QHBoxLayout()
        play_row.setSpacing(12)
        play = self._make_play_btn()
        play.setMinimumHeight(56)
        play.setMinimumWidth(200)
        play.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        play.setFont(QFont("Segoe UI", 17, QFont.Weight.Bold))
        self.play_btn = play
        play_row.addWidget(play)
        kill = QPushButton(t("home.kill_game"))
        kill.setMinimumHeight(40)
        kill.setCursor(Qt.PointingHandCursor)
        kill.setVisible(False)
        kill.setProperty("cls", "danger")
        kill.clicked.connect(self._on_kill_game)
        self.kill_btn = kill
        apply_feedback_to_button(kill, press_scale=True, focus_ring=True)
        play_row.addWidget(kill, alignment=Qt.AlignVCenter)
        play_row.addStretch(1)
        left.addStretch(1)
        left.addLayout(play_row)
        hl.addLayout(left, stretch=1)

        # 右：角色展示——账号信息在立绘上方，更换入口在脚下，均右对齐
        right = QVBoxLayout()
        right.setSpacing(0)
        char_eyebrow = QLabel(t("home.char_section"))
        char_eyebrow.setStyleSheet(
            f"color: {COLORS['accent']}; font-size: 11px; font-weight: 600;"
            " letter-spacing: 1px;")
        right.addWidget(char_eyebrow, alignment=Qt.AlignRight)
        char_name_row = QHBoxLayout()
        char_name_row.setSpacing(8)
        char_name_row.addStretch(1)
        self.char_name_lbl = QLabel(t("home.char_guest"))
        self.char_name_lbl.setFont(QFont("Segoe UI", 19, QFont.Weight.Bold))
        char_name_row.addWidget(self.char_name_lbl)
        self.char_model_lbl = QLabel("")
        self.char_model_lbl.setProperty("cls", "badge")
        self.char_model_lbl.setVisible(False)
        char_name_row.addWidget(self.char_model_lbl, alignment=Qt.AlignBottom)
        right.addLayout(char_name_row)
        self.char_meta_lbl = QLabel("")
        self.char_meta_lbl.setProperty("cls", "sub")
        self.char_meta_lbl.setStyleSheet("font-size: 11px;")
        right.addWidget(self.char_meta_lbl, alignment=Qt.AlignRight)
        # round-251：截图实看「登录后即可同步…」小字与皮肤模型头顶相接，
        # 视觉上像压在头上。原来是 6px，加大到 24px 留出呼吸空间。
        right.addSpacing(24)
        self.char_stage = _CharStage()
        # A rebuilt home page owns a brand-new stage. Drop the cached render
        # stamp so the next _refresh_character() fills the new stage instead of
        # skipping it (round-126: "紫色柔光" = skip → empty frames).
        self._char_key = None
        self.char_stage.clicked.connect(self._on_char_btn)
        right.addWidget(self.char_stage, alignment=Qt.AlignHCenter)
        right.addSpacing(10)
        self.char_btn = QPushButton(t("home.char_login"))
        self.char_btn.setProperty("cls", "secondary")
        self.char_btn.setMinimumHeight(34)
        self.char_btn.setMinimumWidth(150)
        self.char_btn.setFont(QFont("Segoe UI", 12))
        self.char_btn.setCursor(Qt.PointingHandCursor)
        self.char_btn.setIcon(icon("skin"))
        self.char_btn.setIconSize(QSize(16, 16))
        self.char_btn.clicked.connect(self._on_char_btn)
        apply_feedback_to_button(self.char_btn, press_scale=True, focus_ring=True)
        right.addWidget(self.char_btn, alignment=Qt.AlignRight)
        hl.addLayout(right)

        self.inst_lbl = name
        self.detail_lbl = detail
        _boot_trace("7.3 hero done")
        lay.addWidget(hero)
        lay.addSpacing(14)

        # ── round-153 首页两问：继续哪个 + 哪些挡住你（一行一条）──
        # 无内容时整块隐藏，不占高度；有内容才把 hero 下方的留白用起来。
        self.attention_wrap = QWidget()
        self.attention_lay = QVBoxLayout(self.attention_wrap)
        self.attention_lay.setContentsMargins(0, 0, 0, 0)
        self.attention_lay.setSpacing(6)
        self.attention_wrap.setVisible(False)
        lay.addWidget(self.attention_wrap)
        lay.addSpacing(6)

        # ── 一行修复 / 异常提示（原「修复日志卡 + 快捷操作行」压缩为单行）──
        # round-107：首页只保留「当前实例 + 开始游戏 + 一行提示」。实例网格与
        # 快捷操作行与其他页重复，删掉。
        hint_row = QHBoxLayout()
        hint_row.setSpacing(10)
        self.log_stream = QLabel(t("home.repair_log_empty"))
        self.log_stream.setProperty("cls", "sub")
        self.log_stream.setWordWrap(True)
        self.log_stream.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hint_row.addWidget(self.log_stream, stretch=1)
        # P0 #3: 崩溃分析常驻入口
        self.crash_analysis_btn = QPushButton(t("home.crash_analysis"))
        self.crash_analysis_btn.setProperty("cls", "surface")
        self.crash_analysis_btn.setCursor(Qt.PointingHandCursor)
        self.crash_analysis_btn.setMinimumHeight(28)
        self.crash_analysis_btn.clicked.connect(self._open_crash_analyzer)
        hint_row.addWidget(self.crash_analysis_btn)
        self.log_clear_btn = QPushButton(t("home.repair_log_clear"))
        self.log_clear_btn.setProperty("cls", "sub")
        self.log_clear_btn.setCursor(Qt.PointingHandCursor)
        self.log_clear_btn.setStyleSheet("font-size: 11px; border: none; background: transparent;")
        self.log_clear_btn.clicked.connect(self._clear_repair_log)
        hint_row.addWidget(self.log_clear_btn, alignment=Qt.AlignTop)
        lay.addLayout(hint_row)
        lay.addStretch(1)
        _boot_trace("7.45 home minimal done")

    # ── home character card ──
    _DEFAULT_SKIN = os.path.join(
        "assets", "mc_textures", "entity", "player", "wide", "steve.png")

    def _on_char_btn(self):
        """Home character card → skin/cape library (or login when guest)."""
        win = self.window()
        if win is None or win is self:
            return
        if getattr(win, "current_account", None):
            win._open_skin_library()
        else:
            win._open_account()

    def _refresh_character(self):
        """Repaint the home character showcase.

        The account, its skin and its cape can change without a home rebuild
        (login, account switch, closing the skin dialog), so this is re-run
        from ``_refresh`` and from the main window's account hooks.
        """
        if not self._alive(getattr(self, "char_stage", None)):
            return
        win = self.window()
        acc = getattr(win, "current_account", None) if win is not self else None

        entry = skin_manager().active_of(acc["id"]) if acc else None
        skin_path = skin_manager().active_path(acc["id"]) if acc else None
        # The skin variant (classic vs slim) is per-entry metadata; never
        # guess it from the PNG when the library already knows the answer.
        model = (entry or {}).get("model")
        if not (skin_path and os.path.isfile(skin_path)):
            skin_path = get_resource_path(self._DEFAULT_SKIN)
            model = "classic"
        cape = skin_manager().active_cape_of(acc["id"]) if acc else None
        cape_path = skin_manager().active_cape_path(acc["id"]) if acc else None
        if not (cape_path and os.path.isfile(cape_path)):
            cape_path = None

        if skin_path and os.path.isfile(skin_path):
            # round-125：按设备像素比渲染（本机 dpr=1.25，旧的 200×240 pixmap
            # 被 Qt 放大 1.25 倍，是「低清」的另一半原因）；同时预渲染一圈
            # 转台帧做待机旋转。按文件身份缓存，普通刷新不会重算 30 帧。
            dpr = float(self.char_stage.devicePixelRatioF() or 1.0)
            pw = max(120, int(round(200 * dpr)))
            ph = max(150, int(round(240 * dpr)))
            model_used = skin_model(skin_path, model)
            try:
                stamp = (skin_path, os.path.getmtime(skin_path),
                         os.path.getmtime(cape_path) if cape_path else 0.0,
                         model_used, pw, ph)
            except OSError:
                # An unreadable mtime must not disable the whole render pass;
                # a stable "unknown" stamp still lets us draw the skin once.
                stamp = (skin_path, -1, -1, model_used, pw, ph)
            # Re-render when the skin/cape/size changed, and also whenever the
            # current stage has no frames. The stage is recreated by every home
            # rebuild (language/theme/settings) while ``_char_key`` lives on the
            # page, so key-only caching used to leave the new stage empty →
            # the card showed just the purple spotlight (round-126 bug).
            if stamp != getattr(self, "_char_key", None) or not self.char_stage._frames:
                try:
                    frames = render_skin_frames(skin_path, pw, ph, cape_path,
                                                model=model, count=30)
                    frames = [f for f in frames
                              if f is not None and not f.isNull()]
                    if frames:
                        for f in frames:
                            f.setDevicePixelRatio(dpr)
                        self.char_stage.set_frames(frames)
                        self._char_key = stamp
                    else:
                        self._char_key = None
                except Exception:
                    # Never let a render hiccup blank the whole showcase: fall
                    # back to a single still frame, and retry next refresh.
                    self._char_key = None
                    try:
                        from .skin_render import render_skin_3d
                        pm = render_skin_3d(skin_path, pw, ph, cape_path,
                                            model=model, supersample=2)
                        pm.setDevicePixelRatio(dpr)
                        self.char_stage.set_frames([pm])
                    except Exception:
                        self.char_stage.set_frames([])
            self.char_model_lbl.setText(
                t("home.char_model_slim" if model_used == "slim"
                  else "home.char_model_classic"))
            self.char_model_lbl.setVisible(bool(acc))
        else:
            self.char_stage.set_skin(None)
            self._char_key = None
            self.char_model_lbl.setVisible(False)

        if acc:
            self.char_name_lbl.setText(acc.get("name", ""))
            self.char_meta_lbl.setText(
                f"{type_label(acc.get('type', ''))}   ·   "
                + (t("home.char_cape_on", name=cape["name"]) if cape
                   else t("home.char_cape_none"))
            )
            self.char_btn.setText(t("home.char_manage"))
        else:
            self.char_name_lbl.setText(t("home.char_guest"))
            self.char_meta_lbl.setText(t("home.char_guest_hint"))
            self.char_btn.setText(t("home.char_login"))
        self.char_stage.setToolTip(self.char_btn.text())

    # ── navigation callbacks ──
    def _open_settings(self):
        if self.on_open_settings:
            self.on_open_settings()

    def _open_instances(self):
        if self.on_open_instances:
            self.on_open_instances()

    def _open_versions(self):
        if self.on_open_versions:
            self.on_open_versions()

    def _refresh_instances(self):
        """Re-read the instance list from disk and repaint the home page.

        round-107 极简首页后，快捷操作行已删除；本方法保留供刷新入口与
        其他页面回调复用。
        """
        if self.inst_mgr is None:
            return
        try:
            self.inst_mgr.refresh()
        except Exception:
            pass  # never let a bad instances.json break the home view
        self._refresh()

    @staticmethod
    def _alive(w) -> bool:
        """True only if *w* is a still-live C++ widget.

        ``_clear_layout()`` synchronously deletes widgets of the previous
        template, but the Python attributes (``self.inst_lbl`` etc.) keep
        pointing at the dead C++ objects. ``hasattr`` cannot detect that —
        only ``shiboken6.isValid`` can — so every template-specific widget
        must pass through here before use.
        """
        if w is None:
            return False
        try:
            from shiboken6 import isValid
            return isValid(w)
        except Exception:  # noqa: BLE001 - never fail the refresh on a probe
            return True

    def _refresh(self) -> None:
        inst = self.get_current_instance()
        # round-190：收藏置顶（与实例列表同一套排序）
        from .instances import sorted_instances
        instances = sorted_instances(self.list_instances())

        # 角色卡：账号/皮肤/披风可能在首页未重建时变化（见 _refresh_character）。
        self._refresh_character()

        # ── 统御统计条（direction A）──
        self._refresh_stats(instances)
        # round-153：继续哪个 / 哪些挡住你（hero 下方一行一条）
        self._refresh_home_summary(instances, inst)
        # 实例卡片网格（无论是否有当前实例都刷新）
        self._refresh_inst_grid(instances, inst.id if inst else "")

        # inst_combo exists only in templates that build an instance
        # selector (ac_default). After a template switch its Python attr may
        # dangle onto a deleted C++ object — guard everything.
        if hasattr(self, "inst_combo") and self._alive(self.inst_combo):
            # Block signals while populating to avoid spurious _on_inst_changed
            self.inst_combo.blockSignals(True)
            self.inst_combo.clear()
            cur_id = inst.id if inst else ""
            for i in instances:
                self.inst_combo.addItem(i.name, i.id)
                if i.id == cur_id:
                    self.inst_combo.setCurrentIndex(self.inst_combo.count() - 1)
            # If no current instance matches, prepend a "select" placeholder
            if not inst and instances:
                self.inst_combo.insertItem(0, t("home.select_instance"), "")
                self.inst_combo.setCurrentIndex(0)
            elif not instances:
                self.inst_combo.addItem(t("home.no_instance"), "")
            self.inst_combo.blockSignals(False)
            # With zero instances the one-item combo is pure noise — hide it
            # and let the label + hint carry the empty state.
            self.inst_combo.setVisible(bool(instances))

        if hasattr(self, "empty_cta") and self._alive(self.empty_cta):
            self.empty_cta.setVisible(inst is None)
        # 空态 hero 收高：内容本来就少，压掉一截空白；有实例恢复完整高度。
        if hasattr(self, "hero_card") and self._alive(self.hero_card):
            self.hero_card.setMinimumHeight(300 if inst is None else 400)

        if inst is None:
            if hasattr(self, "inst_lbl") and self._alive(self.inst_lbl):
                self.inst_lbl.setText(t("home.no_inst_name"))
            if hasattr(self, "src_badge") and self._alive(self.src_badge):
                self.src_badge.setVisible(False)
            if hasattr(self, "detail_lbl") and self._alive(self.detail_lbl):
                self.detail_lbl.setText(t("home.no_instance"))
            if hasattr(self, "play_btn") and self._alive(self.play_btn):
                self.play_btn.setEnabled(False)
                # on_accent icons stay white; on the muted disabled background
                # that is invisible. Swap in a disabled-grey glyph.
                self.play_btn.setIcon(icon("play", COLORS["text_disabled"]))
            return

        if hasattr(self, "play_btn") and self._alive(self.play_btn):
            self.play_btn.setEnabled(True)
            self.play_btn.setIcon(on_accent("play"))
        if hasattr(self, "inst_lbl") and self._alive(self.inst_lbl):
            self.inst_lbl.setText(inst.name)
        # 来源徽章：实例从哪里接管。round-86 导入实例显示真实来源名
        # （如 PCL2 / HMCL），AC 自建实例隐藏。
        if hasattr(self, "src_badge") and self._alive(self.src_badge):
            from .instances import launcher_label
            src = getattr(inst, "launcher", "AC") or "AC"
            if src == "AC":
                self.src_badge.setVisible(False)
            else:
                self.src_badge.setText(launcher_label(src, show_original=True))
                self.src_badge.setVisible(True)
        if hasattr(self, "detail_lbl") and self._alive(self.detail_lbl):
            # round-116：版本号不再无条件出现在 detail 行。实例名通常已经
            # 就是版本号（AC 自建实例名 = 版本号），此时标题 + 下拉当前项
            # 已经各出现一次，detail 再写一遍会让同一屏出现三次同一个版本号，
            # 稀释 hero 的视觉重心。只有实例名里不含版本号时才补上，
            # 保证「版本信息至少可见一次」。
            ver = str(inst.game_version or "")
            iname = str(inst.name or "")
            parts = []
            if ver and ver not in iname:
                parts.append(f"{t('home.version')} {ver}")
            parts.append(f"{t('home.loader')} {inst.loader}")
            self.detail_lbl.setText("  ·  ".join(parts))

    # ── round-153 首页两问（继续 / 需要留意）──
    def _clear_attention_rows(self):
        lay = getattr(self, "attention_lay", None)
        if lay is None:
            return
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                try:
                    from shiboken6 import delete as _sh
                    _sh(w)
                except Exception:
                    w.deleteLater()

    def _refresh_home_summary(self, instances, inst):
        """聚合「继续哪个 + 哪些挡住你」，hero 下方一行一条。

        健康扫描只对当前实例 + 最近玩过的 2 个实例跑（带 TTL 缓存），其余
        实例只做廉价检查。round-234：缓存 miss 时 ``scan_health`` 实测可达
        163ms（读 mods / 版本 json / Java），旧实现放在主线程里同步跑，
        首页刷新与扫描都会顿一下。现在整段聚合移到 Worker，结果回来再渲染。
        """
        if not (hasattr(self, "attention_wrap") and self._alive(self.attention_wrap)):
            return
        self._clear_attention_rows()
        self.attention_wrap.setVisible(False)
        if not instances:
            return
        try:
            from .core import home_summary as hs
            from .settings_dialog import load_config
            settings = load_config()
            cur_id = getattr(inst, "id", "") if inst is not None else ""
            recent = sorted(
                instances,
                key=lambda i: getattr(i, "last_played", 0) or 0,
                reverse=True)[:2]
            health_ids = {getattr(i, "id", "") for i in recent}
            if cur_id:
                health_ids.add(cur_id)
            win = self.window()
            has_account = bool(getattr(win, "current_account", None))
        except Exception:  # noqa: BLE001 - 聚合失败只是不显示，不影响首页
            return

        from .worker import Worker

        # 连点 / 快速切实例会连发多次刷新；只让最后一代的结果上屏。
        self._attn_gen = getattr(self, "_attn_gen", 0) + 1
        gen = self._attn_gen

        def work():
            return hs.diagnose_instances(
                instances, settings, health_ids=health_ids,
                with_account=True, has_account=has_account)

        w = Worker(work)
        self._attn_worker = w          # 保活到 done/error 触发

        def done(summary):
            if gen != getattr(self, "_attn_gen", 0):
                return
            self._render_home_summary(summary, instances, cur_id)

        w.finished.connect(done)
        w.error.connect(lambda _e: None)   # 扫描失败只是不显示留意行
        w.start()

    def _render_home_summary(self, summary, instances, cur_id):
        """把后台聚合结果画到 hero 下方（只在主线程调用）。"""
        if not (hasattr(self, "attention_wrap") and self._alive(self.attention_wrap)):
            return
        from .core import home_summary as hs
        self._clear_attention_rows()
        rows = 0
        if summary.continue_with and summary.continue_with != cur_id:
            names = {getattr(i, "id", ""): getattr(i, "name", "") for i in instances}
            name = names.get(summary.continue_with, "")
            if name:
                continue_item = hs.AttentionItem(
                    instance_id=summary.continue_with, instance_name="",
                    severity="info", kind="continue",
                    title_key="home.attn.continue", meta={"name": name},
                    action="continue",
                    action_key="home.attn.action.continue")
                self.attention_lay.addWidget(
                    _AttentionRow(continue_item, self._on_attention_action))
                rows += 1
        for item in summary.needs_attention[:4]:
            self.attention_lay.addWidget(
                _AttentionRow(item, self._on_attention_action))
            rows += 1
        self.attention_wrap.setVisible(rows > 0)

    # ia[home]: 点「继续玩」 | 首页留意行 | 切到实例页并启动该实例
    # ia[home]: 点「登录」 | 首页留意行 | 打开账户页（登录 / 切换账户）
    # ia[home]: 点「更换 Java」 | 首页留意行 | 打开设置页并定位 Java 分区
    # ia[home]: 点「修复」 | 首页留意行 | 切到实例页并应用该修复
    def _on_attention_action(self, item):
        """首页一行 → 先切到实例页，再执行动作。"""
        action = getattr(item, "action", "")
        if action == "login":
            win = self.window()
            if win is not None and hasattr(win, "_open_account"):
                win._open_account()
            return
        iid = getattr(item, "instance_id", "")
        if iid:
            self.set_current_instance(iid)
        if action == "continue":
            self._open_instances()
            cur = self.get_current_instance()
            if cur is not None:
                self.on_play(cur)
            return
        if action == "java":
            self._open_settings()
            win = self.window()
            if win is not None and hasattr(win, "_select_settings_section"):
                win._select_settings_section("java")
            return
        self._open_instances()
        if action == "fix" and getattr(item, "fix", None):
            QTimer.singleShot(0, lambda it=item: self._apply_home_fix(it))

    def _apply_home_fix(self, item):
        inst = None
        if self.inst_mgr is not None:
            try:
                inst = self.inst_mgr.get(item.instance_id)
            except Exception:  # noqa: BLE001 - 实例读失败就退回当前实例
                inst = None
        if inst is None:
            inst = self.get_current_instance()
        if inst is None:
            return
        try:
            from .core import instance_health
            changed = instance_health.apply_fix(inst, item.fix)
            if changed and self.inst_mgr is not None:
                self.inst_mgr.save(inst)
            from .win_rounded import toast
            toast(self, t("health.dialog_title"),
                  t("health.fixed_toast", n=1) if changed else t("health.fix_none"))
        except Exception:  # noqa: BLE001 - 修复失败不阻断首页
            pass
        self._refresh()

    # ── 实例卡片网格 ──
    def _make_instance_card(self, inst, is_current):
        return _InstanceCard(
            inst, is_current,
            self._select_instance,
            self._play_instance,
            on_health=self._open_health_for_instance
        )

    def _open_health_for_instance(self, inst_id):
        """打开实例体检对话框。"""
        if self.inst_mgr is None:
            return
        try:
            inst = self.inst_mgr.get(inst_id)
        except Exception:
            return
        if inst is None:
            return
        self._open_instances()
        # 延迟打开体检，等实例页构建完成
        QTimer.singleShot(0, lambda i=inst: self._do_open_health(i))

    def _do_open_health(self, inst):
        """实际打开 HealthDialog（需在实例页 ready 后）。"""
        try:
            from .mod_check_dialog import open_health_dialog
            win = self.window()
            if win is not None and hasattr(win, "instances_page") and win.instances_page is not None:
                open_health_dialog(win, inst, win.instances_page.mgr)
        except Exception:
            pass

    def _refresh_inst_grid(self, instances, cur_id):
        if not (hasattr(self, "inst_grid_lay") and self._alive(self.inst_grid_lay)):
            return
        lay = self.inst_grid_lay
        # 清空旧卡片（同步删除，避免残留）
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                try:
                    from shiboken6 import delete as _sh
                    _sh(w)
                except Exception:
                    w.deleteLater()
        if not instances:
            # 单行空状态：图标 + 文字 + 两按钮 一排。
            # 注意：empty_w 嵌在 grid_card 的 QScrollArea 里，scroll viewport
            # 高度有限（card max 148 - header 40 ≈ 108），多行布局会裁掉底部
            # 按钮。单行布局整体高度 ~50px，舒适放进 viewport，且更贴近
            # 极简留白。
            if self._alive(getattr(self, "inst_grid_card", None)):
                self.inst_grid_card.setMaximumHeight(130)
                # round-97：空态时把之前提高的最小高度还原，避免 min>max 卡死。
                self.inst_grid_card.setMinimumHeight(96)
            empty_w = QWidget()
            empty_lay = QHBoxLayout(empty_w)
            empty_lay.setContentsMargins(4, 0, 4, 0)
            empty_lay.setSpacing(14)
            empty_lay.setAlignment(Qt.AlignVCenter)

            icon_lbl = QLabel()
            icon_lbl.setPixmap(icon("instances").pixmap(36, 36))
            icon_lbl.setAlignment(Qt.AlignCenter)
            empty_lay.addWidget(icon_lbl, alignment=Qt.AlignVCenter)

            txt = QLabel(t("home.no_instance_grid"))
            txt.setProperty("cls", "sub")
            txt.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            empty_lay.addWidget(txt, stretch=1)

            dl_btn = QPushButton(t("home.download_version"))
            dl_btn.setProperty("cls", "accent")
            dl_btn.setCursor(Qt.PointingHandCursor)
            dl_btn.setMinimumHeight(32)
            dl_btn.clicked.connect(self._open_versions)
            apply_feedback_to_button(dl_btn, press_scale=True, focus_ring=True)
            empty_lay.addWidget(dl_btn)

            # 导入按钮提升为同等醒目等级：accent + 图标 + 更宽，首屏即可见
            scan_btn = QPushButton(t("home.scan_import"))
            scan_btn.setProperty("cls", "accent")
            scan_btn.setCursor(Qt.PointingHandCursor)
            scan_btn.setMinimumHeight(32)
            scan_btn.setMinimumWidth(160)
            # 左侧加个下载/导入图标，视觉上区分两个 accent 按钮
            scan_btn.setIcon(icon("download"))
            scan_btn.setIconSize(QSize(18, 18))
            scan_btn.clicked.connect(self._open_scan)
            apply_feedback_to_button(scan_btn, press_scale=True, focus_ring=True)
            empty_lay.addWidget(scan_btn)

            lay.addWidget(empty_w, 0, 0)
            return
        # 有实例时恢复网格最大高度（round-46：320 → 520 防挤压）
        if self._alive(getattr(self, "inst_grid_card", None)):
            self.inst_grid_card.setMaximumHeight(520)
        # 响应式列数：按内容宽度估算，限制 1~4 列
        width = self.content.width() if self.content.width() > 0 else 900
        cols = max(1, min(4, width // 320))
        # round-97：首次导入后网格被压成小条（QScrollArea 不自动跟随内容最小高度，
        # 视口只剩 ~100px，卡片底部被裁 + 出现滚动条）。给网格卡一个能放下整行
        # 卡片的最小高度，让卡片完整可见（至多按 3 行计算，超出交给内部滚动）。
        rows = (len(instances) + cols - 1) // cols
        need = min(rows, 3) * 144 + (min(rows, 3) - 1) * 14 + 60
        if self._alive(getattr(self, "inst_grid_card", None)):
            self.inst_grid_card.setMinimumHeight(min(need, 520))
        for idx, i in enumerate(instances):
            r = idx // cols
            c = idx % cols
            card = self._make_instance_card(i, i.id == cur_id)
            lay.addWidget(card, r, c)
        for c in range(cols):
            lay.setColumnStretch(c, 1)

    def _select_instance(self, inst_id):
        if inst_id:
            self.set_current_instance(inst_id)
            self._refresh()

    def _play_instance(self, inst_id):
        if inst_id:
            self.set_current_instance(inst_id)
        inst = self.get_current_instance()
        if inst is not None:
            self.on_play(inst)

    # ia[home]: 点「启动」 | hero 主按钮 | 启动当前实例（缺 Java/账户时先拦截提示）
    def _on_play(self):
        inst = self.get_current_instance()
        if inst is None:
            return
        self.play_btn.setEnabled(False)
        self.on_play(inst)

    # ia[home]: 点「结束游戏」 | hero 主按钮（运行中） | 强杀游戏进程并恢复待机状态
    def _on_kill_game(self):
        """首页「结束游戏」按钮：强杀运行中的游戏进程（round-37 轴心3）。"""
        try:
            win = self.window()
            if win is not None and hasattr(win, "kill_game"):
                if not win.kill_game():
                    win.statusBar().showMessage(t("status.no_game_running"))
        except Exception:
            pass

    def _refresh_stats(self, instances):
        """round-107 极简首页：原「统御统计条」已删除，这里只刷新一行修复提示。"""
        self._refresh_repair_log()

    def _refresh_repair_log(self):
        """Fill the home one-line repair hint with the most recent entry."""
        if not (hasattr(self, "log_stream") and self._alive(self.log_stream)):
            return
        from .repair_log import list_recent
        entries = list_recent(1)
        if not entries:
            self.log_stream.setText(t("home.repair_log_empty"))
            return
        import datetime as _dt
        e = entries[0]
        ts = _dt.datetime.fromtimestamp(e.get("t", 0)).strftime("%H:%M")
        summary = e.get("summary", "")
        inst = e.get("instance", "")
        text = f"[{ts}] {summary}"
        if inst:
            text += f"  ·  {inst}"
        self.log_stream.setText(text)

    def _clear_repair_log(self):
        from .repair_log import clear
        clear()
        self._refresh_repair_log()

    def _open_crash_analyzer(self):
        """Open CrashAnalyzerDialog for the current instance (P0 #3)."""
        win = self.window()
        if win is None or win is self:
            return
        from .crash_dialog import CrashAnalyzerDialog
        from .instances import manager as inst_mgr
        inst = inst_mgr().current()
        CrashAnalyzerDialog(inst=inst, parent=win).exec()

    def _open_scan(self):
        """Embed the scanner directly into the home page (no modal dialog).

        The panel replaces the normal content area; closing it restores the
        home page and refreshes dependent lists.
        """
        if self._scan_panel is not None:
            return
        from .scan_dialog import ScanPanel

        self.content.setVisible(False)
        self._scan_panel = ScanPanel(self)
        self._scan_panel.done.connect(self._close_scan_panel)
        self.layout().addWidget(self._scan_panel, stretch=1)

    def _close_scan_panel(self):
        """Remove the embedded scanner and refresh the home page."""
        if self._scan_panel is None:
            return
        imported = self._scan_panel.imported_dirs
        panel = self._scan_panel
        self._scan_panel = None
        # round-261：和实例页/模态壳对齐，关面板前断扫描线程信号。
        try:
            panel.shutdown()
        except Exception:  # noqa: BLE001
            pass
        panel.setVisible(False)
        panel.setParent(None)
        panel.deleteLater()
        self.content.setVisible(True)

        # Achievements: taking over instances from other launchers.
        if imported:
            from .achievements import achievements as _ach
            non_ac = [
                i for i in self.list_instances()
                if getattr(i, "launcher", "AC") != "AC"
            ]
            if non_ac:
                _ach.unlock("first_instance")
                if len(non_ac) >= 3:
                    _ach.unlock("takeover_3")

        # Defer refresh so any pending focus-change / nav signals settle first.
        QTimer.singleShot(100, self.on_scan_done or self._refresh)

    def _backdrop_ref(self):
        """The window-level wallpaper widget (``None`` before it exists)."""
        win = self.window()
        return getattr(win, "backdrop", None) if win is not self else None

    def _current_version_id(self) -> str | None:
        """Version id of the currently selected instance (for version-theme bg)."""
        inst = self.get_current_instance()
        return getattr(inst, "version_id", None) if inst is not None else None

    def _panorama_source(self) -> tuple[str, str, str]:
        """Where the panorama of the current instance lives.

        Returns ``(mc_dir, game_dir, version)``.  The version is the folder
        name inside ``versions/`` -- for AC-created instances ``version_id`` is
        empty and ``game_version`` *is* that folder, so both are consulted.
        """
        inst = self.get_current_instance()
        if inst is None:
            return "", "", ""
        try:
            mc_dir = inst.mc_dir or ""
            game_dir = inst.game_dir or mc_dir
        except Exception:  # noqa: BLE001 - a broken instance must not kill the page
            return "", "", ""
        version = (getattr(inst, "version_id", "") or
                   getattr(inst, "game_version", "")) or ""
        return mc_dir, game_dir, version

    def _apply_wallpaper(self, cfg: dict | None = None, version_id: str | None = None):
        """Re-apply the window backdrop (kept as the settings dialog's entry point).

        The widget itself lives on the main window; this forwards the call and
        keeps HomePage's copy of ``cfg`` in sync.
        """
        if cfg is not None:
            self.cfg = cfg
        win = self.window()
        if win is not None and win is not self:
            try:
                win._apply_wallpaper(cfg, version_id)
            except Exception:  # noqa: BLE001 - a bad wallpaper must not kill the page
                pass
            self._refresh_overlay_style()

    def _refresh_overlay_style(self) -> None:
        """Keep the labels that sit *directly* on the wallpaper readable.

        The brand line and the repair-log line are drawn on the backdrop, not
        on a card.  With the real Minecraft panorama behind them the soft
        secondary grey loses contrast, so they fall back to the theme's
        strongest text colour while a media backdrop is on screen.
        """
        backdrop = self._backdrop_ref()
        media = bool(backdrop is not None and
                     (backdrop.panorama_active or backdrop.has_backdrop))
        try:
            from .theme import COLORS
            color = COLORS.get("text_main", "#1A1A2E")
        except Exception:  # noqa: BLE001
            color = "#1A1A2E"
        targets = (
            (getattr(self, "brand_sub", None), "font-size: 12px;"),
            (getattr(self, "log_stream", None), ""),
        )
        for lbl, base in targets:
            if lbl is None or not self._alive(lbl):
                continue
            if media:
                lbl.setStyleSheet(f"{base} color: {color};".strip())
            else:
                lbl.setStyleSheet(base)


class _TitleBarDragFilter(QObject):
    """Direct drag handling for the main window's custom title bar.

    ``FramelessHelper`` listens on the top-level window and only sees mouse
    events that propagate *up* from children. That propagation is unreliable
    in Qt6 — so the dialog ``TitleBar`` class handles the press itself. This
    filter does the same for the main-window bar: installed on the bar,
    press = native window move, double-click = maximize toggle. Edge zone
    (top 6 px) is left to FramelessHelper for resize.

    round-54 兜底：无边框 + WA_TranslucentBackground（Acrylic 透底）在
    Win11/Qt6 下 ``startSystemMove`` 经常失效（窗口纹丝不动）。这里改为
    「原生优先 + 手动移动兜底」：按下时优先请求系统移动；若失效，来自系统
    的 Move 事件仍会送到本 filter，此时按鼠标全局位移手动 ``move()``。
    系统移动一旦接手，应用收不到 Move 事件，二者天然互斥、永不打架。
    """

    def __init__(self, window: "MainWindow", bar: QWidget):
        super().__init__(bar)
        self._window = window
        self._bar = bar
        self._drag: tuple[QPoint, QPoint] | None = None  # (press_global, win_pos)
        bar.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if obj is not self._bar:
            return False
        etype = event.type()
        if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            if pos.y() < 6:            # resize zone — FramelessHelper's job
                self._drag = None
                return False
            if isinstance(self._bar.childAt(pos), QPushButton):
                self._drag = None
                return False           # buttons handle their own clicks
            cursor = QCursor.pos()
            self._drag = (cursor, self._window.pos())
            try:
                self._window.startSystemMove()
            except AttributeError:
                pass
            return True
        if etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.LeftButton:
            self._drag = None
            return False
        if etype == QEvent.Type.MouseMove and self._drag is not None:
            # 手动兜底：仅在系统移动未接管（仍能收到 Move）时生效
            if (event.buttons() & Qt.LeftButton) and not self._window.isMaximized():
                press_global, start_win = self._drag
                delta = event.globalPosition().toPoint() - press_global
                self._window.move(start_win + delta)
            return True
        if etype == QEvent.Type.MouseButtonDblClick and event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            if pos.y() >= 6 and not isinstance(self._bar.childAt(pos), QPushButton):
                self._window._toggle_max()
                return True
        return False


# ── window-control vector glyphs (replaces Unicode chars — □ ✕) ──
def _win_svg_pixmap(kind: str, color: str, size: int = 18) -> QPixmap:
    """Render a crisp vector glyph for a window-control button.

    The old Unicode chars (— □ ✕) rendered inconsistently across fonts/DPI
    and looked "off" next to native chrome (Edge/Chrome use vector lines).
    """
    paths = {
        # round-47 修复：min 横线在 viewBox 10×10 底部 "M2,7" → 居中 "M2,5"，
        # 让最小化/最大化/关闭三个图标的视觉重心在同一水平线上。
        "min": "M2,5 H8",
        "max": "M2.5,2.5 H7.5 V7.5 H2.5 Z",
        "restore": "M2,3.2 H6.2 V7.4 H2 Z M3.4,2 H7.6 V6.2 H3.4 Z",
        "close": "M2.6,2.6 L7.4,7.4 M7.4,2.6 L2.6,7.4",
    }
    d = paths.get(kind, paths["close"])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 10 10">'
        f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1" '
        f'stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    # round-148：按**物理**像素渲染并打上 DPR 标记。原先只画逻辑尺寸，
    # 125% 屏上会被设备变换放大 1.25 倍 → 字形发虚。
    dpr = screen_dpr()
    px = max(1, int(round(size * dpr)))
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r.render(p, QRectF(0, 0, px, px))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def _win_btn_colors() -> dict:
    """High-contrast colors for the window-control glyphs.

    Using fixed dark/light greys instead of ``text_main`` guarantees the
    buttons remain visible against both the light and dark title-bar
    backgrounds, regardless of the active theme pack.
    """
    if get_theme_mode() == "dark":
        return {
            "normal": "#D1D5DB",
            "hover": "#FFFFFF",
            "hover_bg": "#333333",
            "close_hover": "#FFFFFF",
            "close_bg": "#EF4444",
        }
    return {
        "normal": "#374151",
        "hover": "#111827",
        "hover_bg": "#E5E7EB",
        "close_hover": "#FFFFFF",
        "close_bg": "#EF4444",
    }


class _WinBtn(QPushButton):
    """Window-control button with a vector icon that recolors on hover.

    ``normal_color`` / ``hover_color`` let the close button flip to white on a
    red hover, matching Edge/Chrome. ``hover_bg`` is applied via stylesheet so
    the glyph stays readable over the hover surface.
    """

    def __init__(self, kind, normal_color, hover_color, hover_bg, slot, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._normal = normal_color
        self._hover = hover_color
        self._hover_bg = hover_bg
        self.setFixedSize(46, 40)
        self.setCursor(Qt.PointingHandCursor)
        self.setIcon(QIcon(_win_svg_pixmap(kind, normal_color, 18)))
        self.setIconSize(QSize(18, 18))
        self.clicked.connect(slot)
        self._update_style()

    def _update_style(self):
        # Base keeps the button transparent; hover adds a subtle surface.
        self.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; }}\n"
            f"QPushButton:hover {{ background: {self._hover_bg}; border-radius: 6px; }}"
        )

    def set_kind(self, kind):
        self._kind = kind
        self.setIcon(QIcon(_win_svg_pixmap(kind, self._normal, 18)))

    def enterEvent(self, event):
        self.setIcon(QIcon(_win_svg_pixmap(self._kind, self._hover, 18)))
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.setIcon(QIcon(_win_svg_pixmap(self._kind, self._normal, 18)))
        super().leaveEvent(event)


def _nav_item_icon(name: str, px: int) -> QIcon:
    """Sidebar glyph with a selected-state variant.

    ``QIcon`` keeps one pixmap per (mode, state); without a ``Selected`` entry
    Qt reuses the grey ``text_sub`` glyph on top of the accent-filled pill
    (~2:1 contrast).

    round-148：位图按**屏幕 DPR** 的物理像素渲染并打上 dpr 标记——侧栏
    delegate 取的是 ``pixmap(size, dpr)``，尺寸正好对上 → 不再二次重采样。
    """
    dpr = screen_dpr()
    ic = QIcon()
    for mode, src in ((QIcon.Normal, icon(name)),
                      (QIcon.Selected, on_accent(name))):
        pm = src.pixmap(QSize(px, px), dpr)
        if pm.isNull():
            continue
        ic.addPixmap(pm, mode, QIcon.Off)
    return ic


class _IconNavDelegate(QStyledItemDelegate):
    """Icon-only sidebar rows (collapsed rail).

    ``QStyledItemDelegate`` places the decoration at the *text* start offset by
    an icon→text gap, which leaves the glyph visibly left of the pill centre in
    a text-less row. Paint the row background through the style (so the QSS
    pill/hover still applies) with the decoration cleared, then draw the glyph
    ourselves dead-centre in the row rect.

    NOTE: ``QStyledItemDelegate.paint()`` re-applies ``initStyleOption`` to a
    copy of the option, which restores the model's icon — so the background is
    painted with ``QStyle.drawControl`` instead of calling super().paint().
    """

    ROW_H = 48
    SEP_H = 12  # round-265：折叠态分组之间的细分隔行高度

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        # round-265：分隔行只画一条居中细线，不画 item 背景/hover/选中态
        # （它 NoItemFlags，永远不会被选中）。保持与展开态一致的分组信号。
        if opt.text == "\u0000sep":
            r = opt.rect
            y = r.y() + r.height() / 2.0
            pen = painter.pen()
            pen.setColor(QColor(COLORS["border_light"]))
            pen.setWidth(1)
            painter.setPen(pen)
            painter.drawLine(QPointF(r.x() + 16, y),
                             QPointF(r.right() - 16, y))
            return
        # Resolve the glyph pixmap BEFORE touching ``opt.icon``: in PySide6 the
        # ``icon`` property getter shares the member's data pointer, so
        # ``opt.icon = QIcon()`` also nulls a previously captured reference
        # (the "background paints but no glyph" bug).
        size = opt.decorationSize if opt.decorationSize.isValid() else QSize(22, 22)
        mode = QIcon.Selected if (opt.state & QStyle.State_Selected) else QIcon.Normal
        dev = painter.device()
        dpr = dev.devicePixelRatioF() if dev is not None else 1.0
        pm = opt.icon.pixmap(size, dpr, mode)
        # Background only — strip icon/text on a *separate* copy so the source
        # option stays intact.
        bg = QStyleOptionViewItem(opt)
        bg.icon = QIcon()
        bg.text = ""
        style = (bg.widget.style() if bg.widget is not None
                 else QApplication.style())
        style.drawControl(QStyle.CE_ItemViewItem, bg, painter, bg.widget)
        if pm.isNull():
            return
        w = pm.width() / max(dpr, 0.1)
        h = pm.height() / max(dpr, 0.1)
        r = opt.rect
        painter.drawPixmap(QPointF(r.x() + (r.width() - w) / 2.0,
                                   r.y() + (r.height() - h) / 2.0), pm)

    def sizeHint(self, option, index):
        if index.data(Qt.DisplayRole) == "\u0000sep":
            return QSize(0, self.SEP_H)
        s = super().sizeHint(option, index)
        return QSize(s.width(), self.ROW_H)


class _UiSoundFilter(QObject):
    """应用级交互音效（round-217 接线）。

    设置页有 `sfx_click` / `sfx_hover` / `sfx_success` / `sfx_error` 四个文件键
    和一个总开关，但此前没有任何消费者：配了也不会响。这里在应用级事件过滤器
    里统一处理「按钮点击」「按钮悬停」两种最常用的触发；成功/失败音由
    ``fix_feedback.report`` 触发。

    默认 `sfx_enabled=False` 且文件为空 → 直接返回，零开销、零副作用。
    悬停做了 90ms 节流，扫过一排按钮不会变成机关枪。
    """

    _HOVER_MIN_S = 0.09

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self._last_hover = 0.0

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt 约定
        try:
            et = event.type()
            if et not in (QEvent.Type.MouseButtonRelease, QEvent.Type.Enter):
                return False
            if not isinstance(obj, QAbstractButton):
                return False
            cfg = getattr(self._window, "cfg", None) or {}
            if not cfg.get("sfx_enabled", False):
                return False
            from .core.sound import play_ui_sound
            if et == QEvent.Type.Enter:
                import time as _t
                now = _t.monotonic()
                if now - self._last_hover < self._HOVER_MIN_S:
                    return False
                self._last_hover = now
                play_ui_sound("hover", cfg)
            elif event.button() == Qt.LeftButton and obj.isEnabled():
                play_ui_sound("click", cfg)
        except Exception:  # noqa: BLE001 - 过滤器绝不能抛（会打断整个事件分发）
            return False
        return False


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        # round-144「仅留文字与背景」：主窗标记为「有壁纸垫底」—— theme 里
        # 的卡片默认填充据此把窗内卡片/容器变透明（对话框等独立顶层窗没有
        # 该属性，保持实色）。纯 Python 读取，无需 repolish。
        self.setProperty("wallpaper_backdrop", "1")
        # round-244：整窗接收整合包拖入（实例页自己也开了 acceptDrops；
        # 在别的页面拖进来时由本窗接管，自动跳到实例页再导入）。
        self.setAcceptDrops(True)
        # ── 临时启动定位打点（round-83 排查"构造卡死"，定位后移除）──
        self.setWindowTitle(APP_DISPLAY)
        _boot_trace("1 title")
        self.resize(1100, 720)
        self.setMinimumSize(900, 600)
        _boot_trace("2 icon ok")

        self.inst_mgr = manager()
        # §三十六 D#2：首页/商店会直接调 inst_mgr.set_current()，绕过实例页的
        # current_changed 信号。在 manager 层挂统一回调，任何调用路径切当前实例
        # 都刷新其它页面；实例页自己那条信号保留（它连的是同一处理函数）。
        self.inst_mgr.on_current_changed(self._on_current_changed)
        _boot_trace("3 inst_mgr ok")
        self.accounts_manager = accounts_manager()
        self.current_account = self.accounts_manager.current()
        _boot_trace("4 accounts ok")
        self._play_worker = None
        # round-107 T8：实例创建后即后台下载。每实例一个 worker，
        # 已被收起的下载对话框可经底部状态栏进度条召回。
        self._dl_workers: dict[str, object] = {}
        self._dl_dlgs: dict[str, object] = {}
        self._dl_pct: dict[str, int] = {}      # round-109：实例 → 最新下载百分比
        # round-168：取消后仍在收尾的下载 worker（线程退出前禁止同实例重新下载，
        # 防止两个 worker 同时写同一份游戏目录）。
        self._dl_stopping: dict[str, object] = {}
        # round-170：暂停中的下载（worker 已停、对话框保留，可继续/取消）。
        self._dl_paused: dict[str, bool] = {}
        # round-168：启动任务已取消、worker 尚在收尾（禁止重入启动）。
        self._play_stopping = False
        # round-154：实例 → TaskCenter 任务 id（统一任务记录 / 持久历史）
        self._dl_task_ids: dict[str, str] = {}
        # round-203：实例 → 全局下载闸门 key（同一实例安装只允许一个在跑）。
        self._dl_gate_keys: dict[str, str] = {}
        self._launch_task_id = ""
        # round-177：状态栏三路信号（status/speed/progress）只允许「当前活跃
        # worker」写入。此前下载/启动 worker 直连状态栏，取消或失败后仅从
        # self._dl_workers 里 pop 掉，信号连接从未断开；旧 worker 的速度轮询
        # 线程 / stall 定时器继续发信号，与新任务交替刷新 → 左下角数字闪烁。
        self._status_worker = None
        self._status_links: dict[object, tuple] = {}
        # round-151：任务发起时所在页面 → 点击状态栏召回时先切回该页。
        self._task_page_key = ""
        self._game_proc = None      # round-34：运行中游戏进程
        self._game_procs = {}       # round-92 多开：按实例 id 登记运行中游戏
        self._game_name = ""
        self._game_poll_timer = None
        # 2026-11-06：窗口是否因「启动后自动隐藏」而藏进托盘；游戏退出时恢复。
        self._auto_hidden_for_game = False
        self._active_toasts = []
        self.cfg = load_config()
        _boot_trace("5 cfg ok")
        # round-217：交互音效接线。设置页的 sfx_click / sfx_hover / sfx_success /
        # sfx_error 四个键以前只有 UI、无人消费（配了也不响）。这里装一个**应用级**
        # 事件过滤器统一触发；sfx_enabled 默认关、文件默认空 → 对默认玩家零影响。
        try:
            self._sfx_filter = _UiSoundFilter(self)
            _qapp = QApplication.instance()
            if _qapp is not None:
                _qapp.installEventFilter(self._sfx_filter)
        except Exception:  # noqa: BLE001 - 音效绝不影响启动
            self._sfx_filter = None
        # round-136：窗口/任务栏图标（用户自定义图优先，回落内置 logo）
        self._apply_window_icon()

        # Apply persisted theme before any UI is built. Default is now light.
        set_theme_mode(self.cfg.get("theme_mode", "light"))
        # round-49 修复「启动后 accent 始终是紫色」：此前只调用 set_theme_mode，
        # 自定义 accent_color 从未被应用。先设模式再设强调色（set_theme_mode
        # 现在会自动保留自定义 accent，顺序无碍）。
        from .theme import set_accent_color
        set_accent_color(self.cfg.get("accent_color", "#7C3AED"))
        # round-87 启动时套用玩家自定义全局字体（build_qss 前生效）
        from .theme import set_font_family
        set_font_family(self.cfg.get("font_family", ""))
        # round-49 液态流光 effect：按配置开启流光卡片 + 全局透明度。
        # round-167 低配模式：消费端取有效值（不改写玩家偏好）。
        set_effects_enabled(bool(slim.eff(self.cfg, "effect_light_trail")))
        # round-152 减少动效：必须在任何页面/卡片构建之前生效。
        set_reduce_motion(bool(slim.eff(self.cfg, "reduce_motion")))
        # round-248：feedback_* 四个开关此前只有设置页 UI、从没同步到运行时
        # → 玩家勾了「按下缩放」也没效果。在这里一次性接线。
        from .feedback import FeedbackConfig
        FeedbackConfig.apply_config(self.cfg)
        set_window_opacity(self, slim.eff(self.cfg, "window_opacity") or 1.0)
        # round-167 低配模式：图片内存缓存上限要在页面构建前生效
        try:
            from .async_image import set_mem_limit
            set_mem_limit(slim.IMAGE_MEM_LIMIT_SLIM if slim.is_slim(self.cfg)
                          else slim.IMAGE_MEM_LIMIT_NORMAL)
        except Exception:  # noqa: BLE001
            pass

        # round-51 透底效果：系统 Acrylic 在 FramelessHelper 设置完窗口标志后
        # 再应用（见 __init__ 末尾 _apply_transparent_window），此处仅占位。
        # 圆角由 enable_acrylic / enable_win11_round_corners 处理。

        # Round window corners on Win11 — call after the native window exists.
        # Safe no-op elsewhere (the function checks the platform itself).
        enable_win11_round_corners(self)

        # The app chime spins up QMediaPlayer, which costs a few hundred ms on
        # first use. Doing that here froze the splash animation, so it is
        # deferred until after the window is on screen.
        QTimer.singleShot(0, self._play_app_chime)
        self._register_shortcuts()  # round-42 全局快捷键（Ctrl+N/D、F5）

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── wallpaper backdrop (round-119, 改挂主窗 round-144b) ──────────
        # One layer behind the title bar, the nav rail and *every* page — a
        # wallpaper has to cover the whole launcher, not just the home page.
        # round-144b：改挂 MainWindow（而非 central）—— QStatusBar 在 central
        # 之外，挂在 central 下状态栏区永远露出 $win_bg 白条；挂主窗 + lower()
        # 后位于 central/statusbar 之下、窗体自身背景之上，整窗无白边。
        # It is transparent for mouse events and sits at the bottom of the
        # stacking order, so it can never cover buttons or text.
        from .wallpaper import WallpaperWidget
        self.backdrop = WallpaperWidget(self)
        self.backdrop.setGeometry(self.rect())
        self.backdrop.lower()
        # round-150：版本背景没有可用资源时回到默认白底；真实全景到达后再切回
        # 「壁纸垫底」的透明页面（否则卡片会一直透明压在白底上）。
        self.backdrop.panorama_unavailable.connect(self._on_wallpaper_unavailable)
        self.backdrop.panorama_ready.connect(self._on_panorama_shown)

        # ── full-width custom title bar (drag area + window controls) ──
        self.titlebar = self._build_titlebar()
        _boot_trace("6 titlebar ok")
        root.addWidget(self.titlebar)
        # Drag handled directly on the bar (FramelessHelper's top-level filter
        # cannot reliably see presses that start on a child widget).
        self._titlebar_drag = _TitleBarDragFilter(self, self.titlebar)
        _boot_trace("6.1 dragfilter ok")

        # ── body: nav + right content (both start below the title bar) ──
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # ---- right column: content stack (shared by both nav layouts) ----
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)

        self.stack = QStackedWidget()
        _boot_trace("6.5 stack ok")
        self.home = HomePage(
            on_play=self._handle_play,
            get_current_instance=self.current_instance,
            cfg=self.cfg,
            on_open_settings=self._open_settings,
            on_open_instances=lambda: self._show_page("instances"),
            on_open_versions=lambda: self._show_page("versions"),
            on_open_mods=lambda: self._show_page("mods"),
            on_open_server_favorites=self._open_server_favorites,
            list_instances=lambda: self.inst_mgr.list(),
            set_current_instance=lambda _id: self.inst_mgr.set_current(_id),
            on_scan_done=self._refresh_after_import,
            inst_mgr=self.inst_mgr,
        )
        self.stack.addWidget(self.home)  # 0 Home
        _boot_trace("6.6 home built")
        # The panorama arrives asynchronously; re-colour the labels that sit
        # directly on the artwork once it is on screen.
        self.backdrop.panorama_ready.connect(self.home._refresh_overlay_style)

        # ── 延迟加载：仅主页（index 0）立即构建；其余页面（1-9）用轻量占位
        # QWidget 占住 QStackedWidget 的索引，首次切换到该页时（_ensure_page）
        # 再真正构建并连接信号。这样启动期不再同步构造 7 个页面，显著提速。
        self._built = {0}
        self._placeholders = {}
        self._page_builders = {
            1: self._build_instances,
            2: self._build_mods,
            3: self._build_store,
            4: self._build_versions,
            5: self._build_lobby,
            6: self._build_settings,
            7: self._build_toolbox,
        }
        # round-167：功能扩展包（音乐/成就/控制台等）可被玩家整包删除。
        # 首次启动复制内置包；玩家删掉后不再自动装回
        # （见 features.ensure_builtins，可在模块页手动装回）。
        try:
            features.ensure_builtins()
        except Exception:  # noqa: BLE001 - 扩展系统坏了也不能挡启动
            pass
        self._feature_packs = []
        self._feature_index = {}
        self._feature_keys = {}
        self._feature_objects = {}
        try:
            self._feature_packs = features.scan_installed()
        except Exception:  # noqa: BLE001
            self._feature_packs = []
        for _fp in self._feature_packs:
            self._register_feature_pack(_fp)
        _stack_n = FEATURE_BASE_INDEX + len(self._feature_keys)
        for _idx in range(1, _stack_n):
            _ph = QWidget()
            self._placeholders[_idx] = _ph
            self.stack.addWidget(_ph)

        right.addWidget(self.stack, stretch=1)
        _boot_trace("6.8 stack added")

        # ── nav (layout-specific; both layouts share the stack above) ──
        self.nav_layout = self.cfg.get("nav_layout", "ac")
        _boot_trace("7 nav build")
        # 顶部导航是开发者模式实验功能
        if self.nav_layout == "pcl2" and not self.cfg.get("dev_mode", False):
            self.nav_layout = "ac"
        if self.nav_layout == "pcl2":
            self._build_pcl2_nav(root, body)
        else:
            self._build_ac_nav(body)
        # round-107：汉堡收起按钮只在 AC 左侧导航布局下出现。
        self.nav_toggle_btn.setVisible(self.nav_layout != "pcl2")
        _boot_trace("8 nav ok")

        body.addLayout(right, stretch=1)
        root.addLayout(body, stretch=1)

        # ── status bar with progress ──
        # round-107：底部状态栏作为「迷你动态显示」——启动/下载期间显示步骤与
        # 进度；点击进度条即可召回被收起的启动对话框（此前隐藏后无法拉回）。
        # round-110 A：左侧再加一个实时速度标签（1.2 MB/s · 已下载 34.5 MB）。
        self._speed_lbl = QLabel("")
        self._speed_lbl.setProperty("cls", "sub")
        self._speed_lbl.setVisible(False)
        self.statusBar().addPermanentWidget(self._speed_lbl)
        self._progress = QProgressBar()
        self._progress.setProperty("cls", "slim")
        self._progress.setFixedHeight(8)
        self._progress.setMaximumWidth(220)
        self._progress.setTextVisible(False)
        self._progress.setVisible(False)
        self._progress.setCursor(Qt.PointingHandCursor)
        self._progress.setToolTip(t("status.click_to_return"))
        self._progress.installEventFilter(self)
        self.statusBar().addPermanentWidget(self._progress)
        self.statusBar().showMessage(t("status.ready"))
        ver = QLabel(f"{APP_DISPLAY}  {APP_VERSION}")
        ver.setProperty("cls", "sub")
        self.statusBar().addPermanentWidget(ver)
        # 任务入口常驻状态栏：从任意页面一步到达资源中心的页内任务分区，
        # 不再为「看下载进度」新增一个模态对话框。
        self._tasks_btn = QPushButton(t("tasks.open"))
        self._tasks_btn.setProperty("cls", "secondary")
        self._tasks_btn.setCursor(Qt.PointingHandCursor)
        self._tasks_btn.setToolTip(t("tasks.title"))
        self._tasks_btn.clicked.connect(lambda *_: self.open_tasks())
        apply_feedback_to_button(self._tasks_btn, press_scale=True, focus_ring=True)
        self.statusBar().addPermanentWidget(self._tasks_btn)
        # round-151：整条状态栏都可点击召回（原来只有 8px 进度条本身能点，
        # 用户点左侧进度文案没有任何反应）。子控件逐个装过滤器，保证点文案/
        # 速度标签也能命中；没有进行中的任务时一律不响应。
        self.statusBar().installEventFilter(self)
        for _w in self.statusBar().findChildren(QWidget):
            _w.installEventFilter(self)

        # ── Frameless: no native window chrome ──
        self._frameless = FramelessHelper(self)
        self._frameless.set_titlebar(self.titlebar)

        # Restore geometry AFTER frameless flags are applied — otherwise
        # setWindowFlags() inside FramelessHelper resets the position.
        self._restore_geometry()

        # round-51 透底效果：系统级 Acrylic 真毛玻璃（透桌面模糊）+ 圆角镂空。
        # 必须在窗口标志最终确定后调用（winId/create 不会再用 setWindowFlags
        # 重建原生窗口，避免 DWM 属性丢失）。
        self._apply_transparent_window()
        _boot_trace("9 transparent ok")

        # ── Achievement toast (direction B 彩蛋) ──
        from .achievements import achievements as _ach
        _ach.toast.connect(self._show_achievement_toast)

        # ── round-65 版本页预热 ──
        # 版本清单磁盘缓存会放宽到 24h 语义（net_api.fetch_versions），这里再
        # 在后台预热一遍：用户首次切到版本页时命中内存缓存秒开，不再干等网络。
        self._preheat_versions()

        # ── round-83 系统托盘：关窗藏托盘常驻（游戏/下载不中断）──
        self._init_tray()
        # round-167 低配模式：窗口/页面就绪后统一应用一次（壁纸/效果/缓存）
        self._apply_slim_mode()
        _boot_trace("10 tray ok")

    def _preheat_versions(self) -> None:
        """启动后立即后台拉一遍版本清单（失败静默，进页面时页面自己再拉）。

        用 Worker（QThread）避免阻塞启动；结果写入 net_api 缓存，
        结果未就绪时版本页的 Worker 会正常再发一次请求兜底。
        """
        try:
            from .worker import Worker
            from .net_api import fetch_versions
            w = Worker(fetch_versions)
            w.finished.connect(lambda _r: None)   # 结果已写入 net_api 缓存
            w.error.connect(lambda _e: None)       # 预热失败静默：页面再拉
            self._preheat_worker = w               # 防 GC（退出时 drain_workers 兜底）
            w.start()
        except Exception:
            pass

    def apply_appearance_config(self, cfg: dict) -> None:
        """Adopt appearance values written after this window was constructed.

        The main window is built while the splash plays, i.e. *before* the
        onboarding wizard edits the config. Without re-reading and re-applying
        here, the first visible frame would ignore the appearance profile the
        player just picked (and the window's exit-time save would overwrite the
        wizard's values with its pre-wizard copy).
        """
        try:
            self.cfg.update(cfg or {})
        except Exception:  # noqa: BLE001 - a bad cfg dict must not break startup
            return
        try:
            from .theme import (apply_qss, set_accent_color,
                                set_app_background_translucent, set_font_family,
                                set_frosted)
            set_theme_mode(self.cfg.get("theme_mode", "light"))
            set_accent_color(self.cfg.get("accent_color", "#7C3AED"))
            set_font_family(self.cfg.get("font_family", ""))
            set_frosted(bool(slim.eff(self.cfg, "frosted_theme")))
            set_app_background_translucent(
                bool(slim.eff(self.cfg, "transparent_window")))
            set_effects_enabled(bool(slim.eff(self.cfg, "effect_light_trail")))
            # round-152 减少动效：设置 / 新手向导保存后即时生效
            set_reduce_motion(bool(slim.eff(self.cfg, "reduce_motion")))
            set_window_opacity(self, slim.eff(self.cfg, "window_opacity") or 1.0)
            apply_qss()
            # RoundedCard snapshots its fill colour at construction, so cards
            # built before the wizard ran keep the un-frosted palette until
            # they are rebuilt. Home is the first visible page — rebuild it now.
            try:
                home = getattr(self, "home", None)
                if home is not None and hasattr(home, "rebuild"):
                    home.rebuild()
            except Exception:  # noqa: BLE001 - rebuild must not block the rest
                pass
            self._apply_transparent_window()
        except Exception:  # noqa: BLE001 - appearance is never fatal
            pass

    def _apply_transparent_window(self) -> None:
        """透底效果：全局半透明无边框窗口 + 圆角镂空。

        开启时用系统 Acrylic（DWM 桌面模糊透出）+ WA_TranslucentBackground
        实现真半透明；应用层背景已由 theme 切半透明（main.py 里按配置设置），
        否则 Acrylic 会被实色背景盖住。关闭时回退圆角即可。
        """
        try:
            if slim.eff(self.cfg, "transparent_window"):
                from .win_acrylic import enable_acrylic
                self.setAttribute(Qt.WA_TranslucentBackground, True)
                enable_acrylic(self, dark=get_theme_mode() == "dark")
            else:
                from .win_acrylic import disable_acrylic
                disable_acrylic(self, dark=get_theme_mode() == "dark")
        except Exception:
            # 非 Windows 或 DWM 不可用 → 静默回退实色圆角窗口
            pass

    def _apply_slim_mode(self) -> None:
        """round-167 低配模式即时生效：压制效果 / 恢复玩家偏好。

        只改运行时表现，不写配置——关闭低配后立即回到玩家原本的壁纸/动效。
        """
        try:
            from .theme import (apply_qss, set_app_background_translucent,
                                set_frosted)
            from .effects import set_window_opacity
            set_frosted(bool(slim.eff(self.cfg, "frosted_theme")))
            set_app_background_translucent(
                bool(slim.eff(self.cfg, "transparent_window")))
            set_effects_enabled(bool(slim.eff(self.cfg, "effect_light_trail")))
            set_reduce_motion(bool(slim.eff(self.cfg, "reduce_motion")))
            set_window_opacity(self, slim.eff(self.cfg, "window_opacity") or 1.0)
            apply_qss()
        except Exception:  # noqa: BLE001 - 低配开关不能崩窗口
            pass
        self._apply_transparent_window()
        try:
            from .async_image import set_mem_limit
            set_mem_limit(slim.IMAGE_MEM_LIMIT_SLIM if slim.is_slim(self.cfg)
                          else slim.IMAGE_MEM_LIMIT_NORMAL)
        except Exception:  # noqa: BLE001
            pass
        try:
            from .core.sound import apply_bgm
            apply_bgm(slim.effective(self.cfg))
        except Exception:  # noqa: BLE001
            pass
        try:
            home = getattr(self, "home", None)
            if home is not None and hasattr(home, "_apply_wallpaper"):
                # 传原始 cfg：_apply_wallpaper 内部按有效值压制，
                # 不能把压制副本写回 self.cfg（否则偏好被永久覆盖）。
                home._apply_wallpaper(
                    self.cfg, version_id=self._current_version_id())
        except Exception:  # noqa: BLE001
            pass

    def _show_achievement_toast(self, aid: str):
        """round-46 升级：MC 风格成就解锁 toast——右下角滑入 + 金边 + 大图标 + 淡出。

        从右→左 250ms 滑入 → 持续 4s → 250ms 淡出 → 删除。
        自绘 QWidget 子类（金色边框 + 棕色背景 + 🏆大图标 + 标题 + 描述）。
        防 GC：_active_toasts 列表兜底。

        round-100：默认关（设置「成就解锁弹窗」开启才弹）——弹窗会打断操作，
        成就本身仍记录，可在左侧「成就」页查看。
        """
        if not slim.eff(self.cfg, "achievement_toasts"):
            return
        try:
            from .achievements import ACHIEVEMENTS
            from .i18n import t as _t
            title = _t(ACHIEVEMENTS[aid][0])
            desc = _t(ACHIEVEMENTS[aid][1])
        except Exception:
            return

        from PySide6.QtGui import QPainter, QLinearGradient, QFont
        from PySide6.QtCore import QPropertyAnimation, QEasingCurve

        W, H = 320, 110
        # 自绘 toast widget —— 比 RoundedCard 更可控（金边/渐变/不裁剪 icon）
        class _AchToast(QWidget):
            def paintEvent(self, e):
                p = QPainter(self)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                r = self.rect()
                # 棕色渐变背景（MC 风格：深棕 → 中棕）
                grad = QLinearGradient(0, 0, 0, r.height())
                grad.setColorAt(0.0, QColor(67, 51, 35))
                grad.setColorAt(1.0, QColor(45, 33, 21))
                p.setBrush(grad)
                p.setPen(QColor(255, 215, 0))  # 金色边框
                _pen = p.pen()
                _pen.setWidth(3)
                p.setPen(_pen)
                from PySide6.QtGui import QPainterPath
                path = QPainterPath()
                path.addRoundedRect(1.5, 1.5, r.width() - 3, r.height() - 3, 10, 10)
                p.drawPath(path)

        toast = _AchToast()
        toast.setFixedSize(W, H)
        toast.setWindowFlags(
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
        )
        toast.setAttribute(Qt.WA_TranslucentBackground, True)
        # 内容布局：左侧大图标 + 右侧标题/描述/已解锁
        outer = QHBoxLayout(toast)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(12)
        # 左侧 🏆 大图标（用 label + emoji，emoji 系统字体渲染）
        icon_lbl = QLabel("🏆")
        f = QFont("Segoe UI Emoji", 32)
        icon_lbl.setFont(f)
        icon_lbl.setAlignment(Qt.AlignCenter)
        icon_lbl.setFixedWidth(56)
        outer.addWidget(icon_lbl, alignment=Qt.AlignVCenter)
        # 右侧文字栈
        right = QVBoxLayout()
        right.setSpacing(2)
        # round-250：这里曾硬编码中文「已解锁！」，切英文后仍是中文；
        # 且 `"§l§6§o" if False else ...` 是死代码。走 i18n。
        unlocked_lbl = QLabel(t("ach.unlocked"))
        unlocked_lbl.setStyleSheet(
            "color: #FFD700; font-size: 11px; font-weight: 700; letter-spacing: 1px;"
        )
        right.addWidget(unlocked_lbl)
        title_lbl = QLabel(title)
        title_lbl.setStyleSheet(
            "color: #FFFFFF; font-size: 16px; font-weight: 700;"
        )
        title_lbl.setWordWrap(True)
        right.addWidget(title_lbl)
        desc_lbl = QLabel(desc)
        desc_lbl.setStyleSheet(
            "color: #D8C8A0; font-size: 11px;"
        )
        desc_lbl.setWordWrap(True)
        right.addWidget(desc_lbl)
        right.addStretch(1)
        outer.addLayout(right, stretch=1)

        # 起始位置：右外（屏幕外右侧 → 滑入到右下角）
        win_pos = self.mapToGlobal(self.rect().topRight())
        margin_right = 24
        margin_bottom = 48
        end_x = win_pos.x() - W - margin_right
        end_y = win_pos.y() + self.height() - H - margin_bottom
        start_x = win_pos.x() + 10
        toast.move(start_x, end_y)
        toast.show()
        toast.raise_()

        # 入场动画（280ms 从右滑入；round-152 减少动效时 duration=0 直接落位）
        anim_in = QPropertyAnimation(toast, b"pos")
        anim_in.setDuration(motion_ms(MOTION_SETTLE_MS))
        anim_in.setStartValue(toast.pos())
        anim_in.setEndValue(QPoint(end_x, end_y))
        anim_in.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _after_in():
            # 持续 4s 后淡出
            QTimer.singleShot(3800, _fade_out)

        def _fade_out():
            try:
                anim_out = QPropertyAnimation(toast, b"windowOpacity")
                anim_out.setDuration(300)
                anim_out.setStartValue(1.0)
                anim_out.setEndValue(0.0)
                anim_out.setEasingCurve(QEasingCurve.Type.InCubic)
                anim_out.finished.connect(_dismiss)
                anim_out.start()
                # 动画对象必须 hold 防 GC
                toast._anim_out = anim_out
            except Exception:
                _dismiss()

        def _dismiss():
            try:
                if toast in self._active_toasts:
                    self._active_toasts.remove(toast)
                toast.deleteLater()
            except Exception:
                pass

        anim_in.finished.connect(_after_in)
        anim_in.start()

        # 防 GC：闭包 + 列表双保险（之前 round-46 治 double-delete 的方案）
        try:
            self._active_toasts.append(toast)
        except AttributeError:
            self._active_toasts = [toast]
        toast._anim_in = anim_in  # 保活动画对象

    def show_toast(self, title: str, msg: str = "", duration: int = 3200):
        """通用轻提示浮窗（round-75 弹窗收敛）。

        右下角滑入 → 停留 duration → 淡出。中性主题色（accent 竖条 + 玻璃底 +
        随主题 text_main/text_sub），与成就 toast（MC 棕金风）并存互不干扰。
        供置顶层的非关键操作结果使用，替代模态 info：导入完成 / 备份完成 /
        更新完成等，避免"被弹窗打断"。
        """
        from PySide6.QtGui import QPainter, QColor
        from PySide6.QtCore import QPropertyAnimation, QEasingCurve, QPoint
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QWidget, QHBoxLayout, QVBoxLayout, QLabel

        W, H = 320, (76 if msg else 56)
        _c = COLORS

        class _Toast(QWidget):
            """自绘：玻璃底 + accent 左侧竖条 + 圆角描边（随主题，无硬编码色）。"""

            def paintEvent(self, e):
                p = QPainter(self)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                r = self.rect()
                from PySide6.QtGui import QPainterPath
                path = QPainterPath()
                path.addRoundedRect(1.5, 1.5, r.width() - 3, r.height() - 3, 12, 12)
                p.fillPath(path, QColor(_c.get("bg_panel", "#FFFFFF")))
                p.setPen(QColor(_c.get("border", "#E5E7EB")))
                _p = p.pen()
                _p.setWidth(1)
                p.setPen(_p)
                p.drawPath(path)
                # 左侧 accent 竖条
                p.setBrush(QColor(_c.get("accent", "#7C3AED")))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(4, 8, 4, r.height() - 16, 2, 2)

        toast = _Toast()
        toast.setFixedSize(W, H)
        toast.setWindowFlags(
            Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
        )
        toast.setAttribute(Qt.WA_TranslucentBackground, True)

        outer = QHBoxLayout(toast)
        outer.setContentsMargins(22, 12, 16, 12)
        outer.setSpacing(10)
        right = QVBoxLayout()
        right.setSpacing(2)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet(
            f"color: {_c.get('text_main', '#1A1A2E')};"
            f" font-size: {F_MD}px; font-weight: 700;"
        )
        t_lbl.setWordWrap(True)
        right.addWidget(t_lbl)
        if msg:
            m_lbl = QLabel(msg)
            m_lbl.setStyleSheet(
                f"color: {_c.get('text_sub', '#6B7280')};"
                f" font-size: {F_SM}px;"
            )
            m_lbl.setWordWrap(True)
            right.addWidget(m_lbl)
        right.addStretch(1)
        outer.addLayout(right, stretch=1)

        # 右下角，与成就 toast 同槽位（新提示覆盖旧的，成就已在动画中的不受影响）
        win_pos = self.mapToGlobal(self.rect().topRight())
        margin_right = 24
        margin_bottom = 48
        end_x = win_pos.x() - W - margin_right
        end_y = win_pos.y() + self.height() - H - margin_bottom
        start_x = win_pos.x() + 10
        toast.move(start_x, end_y)
        toast.show()
        toast.raise_()

        anim_in = QPropertyAnimation(toast, b"pos")
        anim_in.setDuration(motion_ms(MOTION_SETTLE_MS))
        anim_in.setStartValue(toast.pos())
        anim_in.setEndValue(QPoint(end_x, end_y))
        anim_in.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _after_in():
            QTimer.singleShot(max(800, duration), _fade_out)

        def _fade_out():
            try:
                anim_out = QPropertyAnimation(toast, b"windowOpacity")
                anim_out.setDuration(260)
                anim_out.setStartValue(1.0)
                anim_out.setEndValue(0.0)
                anim_out.setEasingCurve(QEasingCurve.Type.InCubic)
                anim_out.finished.connect(_dismiss)
                anim_out.start()
                toast._anim_out = anim_out
            except Exception:
                _dismiss()

        def _dismiss():
            try:
                if toast in self._active_toasts:
                    self._active_toasts.remove(toast)
                toast.deleteLater()
            except Exception:
                pass

        anim_in.finished.connect(_after_in)
        anim_in.start()
        try:
            self._active_toasts.append(toast)
        except AttributeError:
            self._active_toasts = [toast]
        toast._anim_in = anim_in

    def _play_app_chime(self):
        """Signature chime on app start (no-op if disabled / trigger != app)."""
        try:
            from .core.sound import play_launch_sound, start_bgm

            # round-167 低配模式：音效/背景音乐消费压制后的配置副本
            _eff = slim.effective(self.cfg)
            play_launch_sound("app", _eff)
            start_bgm(_eff)
        except Exception:  # noqa: BLE001 - audio must never block the app
            pass

    # ---- shared state ----
    def _register_shortcuts(self):
        """round-42 全局快捷键（对齐主流：Ctrl+N/D、F5）。"""
        try:
            from PySide6.QtGui import QShortcut, QKeySequence
            QShortcut(QKeySequence("Ctrl+N"), self,
                      activated=self._shortcut_new_instance)
            QShortcut(QKeySequence("Ctrl+D"), self,
                      activated=self._shortcut_duplicate)
            QShortcut(QKeySequence("F5"), self,
                      activated=self._shortcut_refresh)
        except Exception:
            pass

    def _shortcut_new_instance(self):
        try:
            self._switch_stack(STACK_INDEX["instances"])
            self.instances_page._new()
        except Exception:
            pass

    def _shortcut_duplicate(self):
        try:
            self._switch_stack(STACK_INDEX["instances"])
            inst = self.instances_page.selected_instance()
            if inst is not None:
                self.instances_page._duplicate(inst)
        except Exception:
            pass

    def _shortcut_refresh(self):
        try:
            self.instances_page.refresh()
        except Exception:
            pass
    def current_instance(self) -> Instance | None:
        return self.inst_mgr.current()

    def _current_version_id(self) -> str | None:
        inst = self.current_instance()
        return getattr(inst, "version_id", None) if inst is not None else None

    def _panorama_source(self) -> tuple[str, str, str]:
        """``(mc_dir, game_dir, version)`` of the current instance (round-119)."""
        inst = self.current_instance()
        if inst is None:
            return "", "", ""
        try:
            mc_dir = inst.mc_dir or ""
            game_dir = inst.game_dir or mc_dir
        except Exception:  # noqa: BLE001 - a broken instance must not kill the backdrop
            return "", "", ""
        version = (getattr(inst, "version_id", "") or
                   getattr(inst, "game_version", "")) or ""
        return mc_dir, game_dir, version

    def _apply_wallpaper(self, cfg: dict | None = None,
                         version_id: str | None = None) -> None:
        """Re-apply the full-window backdrop.

        Also toggles the translucent app surface: with a wallpaper behind the
        pages, ``bg_app_frost`` must let the artwork through while cards keep
        their solid surface (see ``theme.set_wallpaper_surface``).
        """
        if cfg is not None:
            self.cfg = cfg
        backdrop = getattr(self, "backdrop", None)
        if backdrop is None:
            return
        try:
            from . import theme as _theme
            from .theme import apply_qss, set_wallpaper_surface
            # round-167 低配模式：壁纸按有效值压制（关闭低配后自动恢复）
            _wcfg = slim.effective(self.cfg)
            mode = str(_wcfg.get("wallpaper_mode", "none") or "none")
            want_surface = mode != "none"
            # round-238 切版本卡顿优化：apply_qss() 会重生成整棵样式表，
            # 而切版本只换全景图、壁纸模式没变。set_wallpaper_surface 本身
            # 幂等（状态相同直接 return），这里同步判断——只有 surface 真的
            # 变化时才重刷 QSS，避免每次切版本都全窗重绘。
            # 注意：必须走模块属性读实时值，from-import 会拿到旧快照。
            surface_changed = bool(_theme._wallpaper_surface) != want_surface
            set_wallpaper_surface(want_surface)
            if surface_changed:
                apply_qss()
            backdrop.apply(_wcfg, version_id, *self._panorama_source())
            backdrop.setGeometry(self.rect())   # round-144b: 挂主窗，盖到状态栏
            backdrop.lower()
            home = getattr(self, "home", None)
            if home is not None:
                home._refresh_overlay_style()
        except Exception:  # noqa: BLE001 - a bad wallpaper must not kill the window
            pass

    def _set_wallpaper_surface(self, on: bool) -> None:
        """Switch the translucent page surface and repolish (round-150).

        round-243：``apply_qss()`` 会重生成整棵样式表（实测 ~6ms + 全窗重绘），
        而全景上屏/不可用这两条回调**每次切版本都会触发一次**。状态没变时
        跳过重刷——与 ``_apply_wallpaper`` 里的 round-238 优化同一口径。
        """
        try:
            from . import theme as _theme
            from .theme import apply_qss, set_wallpaper_surface
            changed = bool(_theme._wallpaper_surface) != bool(on)
            set_wallpaper_surface(on)
            if changed:
                apply_qss()
            home = getattr(self, "home", None)
            if home is not None:
                home._refresh_overlay_style()
        except Exception:  # noqa: BLE001 - styling must never break the window
            pass

    def _on_wallpaper_unavailable(self):
        """版本背景没有资源 → 隐藏壁纸层，页面回到默认白底（不显示紫底）。"""
        self._set_wallpaper_surface(False)

    def _on_panorama_shown(self):
        """真实版本全景已上屏 → 恢复「壁纸垫底」的透明页面。"""
        self._set_wallpaper_surface(True)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        backdrop = getattr(self, "backdrop", None)
        if backdrop is not None:
            # round-144b：跟主窗走（含状态栏高度），不再用 central.rect() ——
            # 首显时 central 布局可能未完成，几何过期会导致四边白条。
            backdrop.setGeometry(self.rect())
            backdrop.lower()

    def showEvent(self, e):
        # round-144b：首次 show（及托盘恢复）时窗口几何才最终确定，补一次
        # 同步，杜绝「首显壁纸没铺满、resize 一次后又正常」的过期几何。
        super().showEvent(e)
        backdrop = getattr(self, "backdrop", None)
        if backdrop is not None:
            backdrop.setGeometry(self.rect())
            backdrop.lower()
        # round-234：首次进入资源中心 / 设置 / 百宝箱要现场构建 80~130ms，
        # 点下去会顿一下。启动后空闲分批预热，点击时页面已经就绪。
        if not getattr(self, "_pages_warmed", False):
            self._pages_warmed = True
            from PySide6.QtCore import QTimer
            QTimer.singleShot(1500, self._warm_pages)

    def _warm_pages(self):
        """空闲时逐个构建高频页面；只建不切，不影响当前显示。"""
        from PySide6.QtCore import QTimer
        # 资源中心构建期会起网络 / worker，退出时销毁顺序不稳（实测 segfault），
        # 不参与预热；它单独保留懒构建。
        keys = ("settings", "toolbox", "instances")
        idxs = [STACK_INDEX[k] for k in keys if k in STACK_INDEX]

        def step(i=0):
            if i >= len(idxs):
                return
            try:
                self._ensure_page(idxs[i])
            except Exception:  # noqa: BLE001 - 预热失败不影响页面正常懒构建
                pass
            QTimer.singleShot(250, lambda: step(i + 1))

        step()

    def _on_current_changed(self, _id: str):
        # §三十六 D#2：manager 回调 + 实例页信号都会走到这里，同一实例重复
        # 触发时跳过（两次壁纸重套会闪）。构造早期 home 尚未建立也要跳过。
        if _id == getattr(self, "_last_current_notified", None):
            return
        self._last_current_notified = _id
        if not hasattr(self, "home"):
            return
        if getattr(self, "mods_page", None) is not None:
            self.mods_page.refresh()
        self.home._refresh()
        self.home._apply_wallpaper(version_id=self._current_version_id())

    def _refresh_after_import(self):
        """Refresh every page that shows the instance list after the scan /
        import dialog closes, so newly imported instances appear immediately
        instead of waiting for the next page switch."""
        try:
            self.home._refresh()
        except Exception:  # noqa: BLE001
            pass
        for name in ("instances_page", "mods_page"):
            page = getattr(self, name, None)
            if page is None:
                continue
            try:
                page.refresh()
            except Exception:  # noqa: BLE001
                pass

    def _on_instance_section(self, section: str, inst_id: str):
        """Jump to the section page and pre-target the instance."""
        # 预设实例：让 Mods 页等带实例选择器的页面直接切到该实例
        if hasattr(self, "mods_page"):
            insts = self.inst_mgr.list()
            for i in insts:
                if i.id == inst_id:
                    self.inst_mgr.set_current(inst_id)
                    break
        idx = STACK_INDEX.get("mods", 2)
        if idx is not None and 0 <= idx < self.stack.count():
            self._switch_stack(idx)
        if hasattr(self, "mods_page"):
            self.mods_page.refresh()

    def _on_instance_created(self, inst_id: str):
        from .achievements import achievements as _ach
        _ach.unlock("first_instance")
        if len(self.inst_mgr.list()) >= 5:
            _ach.unlock("five_instances")
        # round-107 T8：先落「下载中」徽标，再切到实例页（首次渲染即带状态），
        # 最后才真正发起后台下载。
        try:
            self.instances_page.set_instance_task(inst_id, "downloading", 0)
        except Exception:  # noqa: BLE001 - 页面未就绪不影响创建
            pass
        if self.nav_layout == "pcl2":
            self._pcl2_goto("instances")
        else:
            self.nav.setCurrentRow(self._nav_row("instances"))
        self._start_instance_download(inst_id, allow_external=True)

    # ── round-107 T8 实例创建后即后台下载（对齐主流「选版本即下载」）────────
    def _dl_dialog_for(self, inst_id: str, inst):
        """round-170：取（或新建）实例的下载对话框，信号只在新建时连接一次。

        暂停 / 失败重试后对话框会保留，继续时复用同一个对象——重复连接会让
        一次点击触发多轮下载。
        """
        from .launch_dialog import LaunchProgressDialog
        dlg = self._dl_dlgs.get(inst_id)
        if dlg is not None:
            try:
                dlg.isVisible()  # 已销毁的 C++ 对象会抛 RuntimeError
            except RuntimeError:
                dlg = None
        if dlg is None:
            dlg = LaunchProgressDialog(inst, parent=self, mode="download")
            # round-168：面板底部「取消下载」→ 主窗口确认后中断任务。
            dlg.cancel_requested.connect(
                lambda iid=inst_id: self._cancel_download(iid))
            # round-170：暂停 / 继续 / 重试同样交给主窗口执行。
            dlg.pause_requested.connect(
                lambda iid=inst_id: self._pause_download(iid))
            dlg.resume_requested.connect(
                lambda iid=inst_id: self._resume_download(iid))
            dlg.retry_requested.connect(
                lambda iid=inst_id: self._retry_download(iid))
        self._dl_dlgs[inst_id] = dlg
        return dlg

    def _start_instance_download(self, inst_id: str,
                                 allow_external: bool = False,
                                 resume: bool = False) -> None:
        """后台下载/修复实例游戏文件；状态栏 + 可召回对话框显示进度。

        复用 ``install_instance``（幂等：只补缺失文件）。因此「启动时就绪即跳过」
        天然成立——文件齐备后启动走 ``launch.py`` 的 _skip 直通。

        导入实例绝不自动写入；round-165 起，向导里玩家显式选择了「已有游戏
        目录」的新实例（external）才允许下载到该目录（allow_external=True）。
        round-170：``resume=True`` 用于暂停后继续 / 失败后重试——复用对话框与
        任务记录，沿用 ``.part`` 断点续传。
        """
        inst = self.inst_mgr.get(inst_id)
        if inst is None:
            return
        if getattr(inst, "external", False) and not allow_external:
            return
        # round-245：补全前先自愈矛盾元数据。否则 game_version/loader 与
        # version_id 对不上时，补全按错的字段装（补全了也启动失败）。
        try:
            from .core.instance_meta import heal_version_id
            heal_version_id(inst, persist=self.inst_mgr.save)
        except Exception:  # noqa: BLE001 - 自愈失败不阻断下载
            pass
        prev = self._dl_workers.get(inst_id) or self._dl_stopping.get(inst_id)
        if prev is not None and prev.isRunning():
            # round-168：上一次下载正在取消收尾，等线程退出再允许重下（防双写）。
            if inst_id in self._dl_stopping:
                self.statusBar().showMessage(
                    t("launch.cancel_pending", name=inst.name), 5000)
            return
        # round-203：全局闸门 —— 同一实例的安装（启动前补全 / 手动补全 / 修复）
        # 同一时刻只允许一个。没有这道锁时，「点启动」与「点补全」会各开一个
        # install 写同一批 .part 文件：既重复占用带宽，又可能互相覆盖导致校验
        # 失败重下（表现为「总有好几个下载一起占」）。
        try:
            from .core.dl_gate import claim, inst_key
            _gate_key = inst_key(getattr(inst, "mc_dir", "") or "")
            if not claim(_gate_key):
                self.statusBar().showMessage(
                    t("status.download_busy", name=inst.name), 6000)
                return
            self._dl_gate_keys[inst_id] = _gate_key
        except Exception:  # noqa: BLE001 - 闸门异常不阻断下载
            pass
        from .core.install import install_instance

        if resume:
            self._dl_paused.pop(inst_id, None)
        # round-151：记录任务所属页面，供「点状态栏召回」时切回这里。
        self._task_page_key = "instances"
        # round-154：统一任务记录（完成后落 task_history.json）
        try:
            from .core.task_center import get_task_center
            _tc = get_task_center()
            _tid = self._dl_task_ids.get(inst_id, "")
            if resume and _tid:
                # 暂停的任务继续跑（同一任务 id，状态回到 running）。
                _tc.update(_tid, state="running", stage="")
            else:
                _task = _tc.start(
                    "download", inst.name or inst_id, target_page="instances",
                    retry_key=inst_id)
                self._dl_task_ids[inst_id] = _task.id
        except Exception:  # noqa: BLE001 - 任务记录失败不阻断下载
            pass
        settings = load_config()
        self._progress.setVisible(True)
        self._progress.setMaximum(0)  # 未定长起步
        self.statusBar().showMessage(t("status.downloading", name=inst.name))

        # round-170：继续 / 重试复用原对话框（保留步骤灯与来源链）。
        dlg = self._dl_dialog_for(inst_id, inst)
        dlg.show()
        try:
            dlg.raise_()
        except RuntimeError:  # C++ 对象已删除
            pass
        if resume:
            try:
                dlg.mark_resumed(t("launch.resuming"))
            except RuntimeError:
                pass

        w = ProgressWorker(
            install_instance, inst,
            java_auto=settings.get("java_auto", True),
            java_path=(getattr(inst, "java_path", "") or settings.get("java_path", "")),
            mirror=settings.get("download_mirror", "official"),
            proxy=settings.get("download_proxy", ""),
        )
        # round-177：状态栏三路信号改走带归属的槽（旧任务残留信号会被丢弃）。
        self._bind_status_worker(w)
        w.status.connect(dlg.set_status_text)
        w.status.connect(
            lambda s, iid=inst_id: self._on_download_status(iid, s))
        w.step.connect(dlg.set_step)
        w.speed.connect(dlg.set_speed)
        w.progress.connect(dlg.set_progress)
        w.progress.connect(
            lambda v, m, iid=inst_id: self._on_download_progress(iid, v, m))
        w.finished.connect(lambda _r, iid=inst_id: self._on_download_done(iid))
        w.error.connect(lambda err, iid=inst_id: self._on_download_error(iid, err))
        self._dl_workers[inst_id] = w
        w.start()

    def _on_download_status(self, inst_id: str, text: str) -> None:
        """round-154：把下载阶段写进任务记录（历史里能看到卡在哪一步）。"""
        # round-168：已取消的任务，残留信号一律丢弃（防止 UI 回滚成「下载中」）。
        if inst_id not in self._dl_workers:
            return
        try:
            from .core.task_center import get_task_center
            tid = self._dl_task_ids.get(inst_id, "")
            if tid:
                get_task_center().update(tid, stage=text)
        except Exception:  # noqa: BLE001
            pass
        # round-155：来源链逐源失败可见（任务记录 + 下载详情）。
        self._push_sources(self._dl_task_ids.get(inst_id, ""),
                           self._dl_workers.get(inst_id),
                           self._dl_dlgs.get(inst_id))

    def _push_sources(self, tid: str, worker, dialog) -> None:
        """把 worker 的来源链 trace 推到任务记录与详情对话框。"""
        trace = getattr(worker, "trace", None)
        if trace is None:
            return
        try:
            summary = trace.summary()
            detail = trace.describe()
        except Exception:  # noqa: BLE001 - 记录异常不影响下载
            return
        try:
            from .core.task_center import get_task_center
            if tid and summary:
                get_task_center().update(tid, sources=summary)
        except Exception:  # noqa: BLE001
            pass
        try:
            if dialog is not None:
                dialog.set_sources(
                    t("launch.sources_line", detail=detail) if detail else "")
        except Exception:  # noqa: BLE001
            pass

    def _on_download_progress(self, inst_id: str, value: int, maximum: int) -> None:
        # round-168：取消后不再刷新进度/徽标。
        if inst_id not in self._dl_workers:
            return
        pct = int(value * 100 / maximum) if maximum and maximum > 0 else 0
        self._dl_pct[inst_id] = pct
        try:
            from .core.task_center import get_task_center
            tid = self._dl_task_ids.get(inst_id, "")
            if tid:
                get_task_center().update(tid, completed=pct, total=100)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.instances_page.set_instance_task(inst_id, "downloading", pct)
        except Exception:  # noqa: BLE001
            pass

    def _on_download_done(self, inst_id: str) -> None:
        # round-168：已被取消（worker 已从表里移除）→ 不再记完成。
        if inst_id not in self._dl_workers:
            return
        # round-155：结束前再推一次来源链（worker 即将从表里移除）。
        _done_w = self._dl_workers.get(inst_id)
        self._push_sources(self._dl_task_ids.get(inst_id, ""),
                           _done_w,
                           self._dl_dlgs.get(inst_id))
        self._dl_workers.pop(inst_id, None)
        self._dl_pct.pop(inst_id, None)
        self._dl_paused.pop(inst_id, None)
        # round-203：正常完成即释放实例安装闸门。
        self._release_dl_gate(inst_id)
        # round-177：终态断开状态栏信号，杜绝残留计数继续刷新。
        self._unbind_status_worker(_done_w)
        try:
            from .core.task_center import get_task_center
            tid = self._dl_task_ids.pop(inst_id, "")
            if tid:
                get_task_center().finish(tid, t("launch.download_ready"))
        except Exception:  # noqa: BLE001
            pass
        inst = self.inst_mgr.get(inst_id)
        name = getattr(inst, "name", "") or inst_id
        self._progress.setVisible(False)
        self._set_speed("")
        self.statusBar().showMessage(t("status.download_ready", name=name), 6000)
        try:
            self.instances_page.set_instance_task(inst_id, "ready")
        except Exception:  # noqa: BLE001
            pass
        # round-261：版本 json 刚落盘，首页「客户端缺失」必须立刻消失，
        # 不能等 90s TTL；_on_instance_updated 会失效缓存并重算摘要。
        self._on_instance_updated(inst_id)
        dlg = self._dl_dlgs.pop(inst_id, None)
        if dlg is not None:
            dlg.mark_done(t("launch.download_ready"))
            QTimer.singleShot(1200, dlg.close)

    def _on_download_error(self, inst_id: str, err: str) -> None:
        # round-168：已取消的任务不再弹错误/记失败（取消 ≠ 失败）。
        if inst_id not in self._dl_workers:
            return
        # round-155：失败时把逐源原因先写进任务记录（历史里可追）。
        self._push_sources(self._dl_task_ids.get(inst_id, ""),
                           self._dl_workers.get(inst_id),
                           self._dl_dlgs.get(inst_id))
        # round-170：失败线程可能还在收尾——登记「收尾中」，重试要等它退出，
        # 避免两个 worker 同时写同一份游戏目录。
        _w = self._dl_workers.get(inst_id)
        if _w is not None:
            try:
                if _w.isRunning():
                    self._dl_stopping[inst_id] = _w
                    QTimer.singleShot(
                        300, lambda iid=inst_id, ww=_w:
                        self._poll_dl_stopping(iid, ww))
            except RuntimeError:  # C++ 对象已删除
                pass
        self._dl_workers.pop(inst_id, None)
        self._dl_pct.pop(inst_id, None)
        self._dl_paused.pop(inst_id, None)
        # round-203：线程已不在收尾（没登记 stopping）→ 立刻放开闸门；
        # 还在收尾的由 _on_dl_stopping_done 释放。
        if inst_id not in self._dl_stopping:
            self._release_dl_gate(inst_id)
        self._unbind_status_worker(_w)  # round-177：失败也是终态
        try:
            from .core.task_center import get_task_center
            tid = self._dl_task_ids.pop(inst_id, "")
            if tid:
                get_task_center().fail(tid, err or "")
        except Exception:  # noqa: BLE001
            pass
        inst = self.inst_mgr.get(inst_id)
        name = getattr(inst, "name", "") or inst_id
        self._progress.setVisible(False)
        self._set_speed("")
        # round-170：失败不再自动关框——保留对话框并提供「重试下载」。
        # 失败不阻断：实例仍可创建，首次启动会重新触发下载/修复（install 幂等）。
        self.statusBar().showMessage(
            t("status.download_error", name=name, err=err), 9000)
        try:
            self.instances_page.set_instance_task(inst_id, "")
        except Exception:  # noqa: BLE001
            pass
        dlg = self._dl_dlgs.get(inst_id)
        if dlg is not None:
            try:
                dlg.mark_failed(err)
            except RuntimeError:  # 对话框已销毁
                self._dl_dlgs.pop(inst_id, None)

    def _pause_download(self, inst_id: str) -> bool:
        """round-170：暂停下载（协作式中断，已下载分片保留）。

        worker 停下前登记 ``_dl_stopping``；真正退出由 ``_poll_dl_stopping``
        确认。任务记录进入 paused（开路状态，可继续或取消）。
        """
        w = self._dl_workers.get(inst_id)
        if w is None:
            return False
        try:
            running = bool(w.isRunning())
        except RuntimeError:  # C++ 对象已删除
            running = False
        if not running:
            return False
        try:
            w.abort()
            w.requestInterruption()
        except Exception:  # noqa: BLE001
            pass
        self._dl_stopping[inst_id] = w
        self._dl_paused[inst_id] = True
        QTimer.singleShot(
            300, lambda iid=inst_id, ww=w: self._poll_dl_stopping(iid, ww))
        try:
            from .core.task_center import get_task_center
            tid = self._dl_task_ids.get(inst_id, "")
            if tid:
                get_task_center().update(
                    tid, state="paused", detail=t("launch.dl_paused"))
        except Exception:  # noqa: BLE001
            pass
        # round-177：这句旧注释是错的——被挡住的只有带 guard 的
        # _on_download_progress，直连状态栏的三路信号照样收。现在显式断开。
        self._dl_workers.pop(inst_id, None)
        self._unbind_status_worker(w)
        try:
            self._progress.setVisible(False)
            self._set_speed("")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.instances_page.set_instance_task(
                inst_id, "paused", self._dl_pct.get(inst_id, 0))
        except Exception:  # noqa: BLE001
            pass
        dlg = self._dl_dlgs.get(inst_id)
        if dlg is not None:
            try:
                dlg.mark_paused(t("launch.dl_paused"))
            except RuntimeError:  # 对话框已销毁
                self._dl_dlgs.pop(inst_id, None)
        inst = self.inst_mgr.get(inst_id)
        name = getattr(inst, "name", "") or inst_id
        self.statusBar().showMessage(
            t("status.download_paused", name=name), 6000)
        return True

    def _resume_download(self, inst_id: str) -> bool:
        """round-170：从暂停恢复下载（复用对话框与任务记录）。"""
        if not self._dl_paused.get(inst_id):
            return False
        prev = self._dl_stopping.get(inst_id)
        try:
            still = bool(prev is not None and prev.isRunning())
        except RuntimeError:  # C++ 对象已删除
            still = False
        if still:
            # 线程还没真正停下——按钮回到「已暂停」，提示稍候再点。
            dlg = self._dl_dlgs.get(inst_id)
            if dlg is not None:
                try:
                    dlg.mark_paused(t("launch.resume_wait"))
                except RuntimeError:
                    pass
            return False
        self._dl_stopping.pop(inst_id, None)
        self._dl_paused.pop(inst_id, None)
        dlg = self._dl_dlgs.get(inst_id)
        if dlg is not None:
            try:
                dlg.mark_resumed(t("launch.resuming"))
            except RuntimeError:  # 对话框已销毁
                self._dl_dlgs.pop(inst_id, None)
        self._start_instance_download(inst_id, allow_external=True, resume=True)
        return True

    def _retry_download(self, inst_id: str) -> bool:
        """round-170：下载失败后重试（已下载分片保留，对话框复用）。"""
        prev = self._dl_stopping.get(inst_id)
        try:
            still = bool(prev is not None and prev.isRunning())
        except RuntimeError:  # C++ 对象已删除
            still = False
        if still:
            dlg = self._dl_dlgs.get(inst_id)
            if dlg is not None:
                try:
                    dlg.mark_failed(t("launch.retry_wait"))
                except RuntimeError:
                    pass
            return False
        self._dl_stopping.pop(inst_id, None)
        self._dl_paused.pop(inst_id, None)
        self._start_instance_download(inst_id, allow_external=True, resume=True)
        return True

    def _cancel_download(self, inst_id: str, *, confirmed: bool = False,
                         silent: bool = False) -> bool:
        """round-168：中断一个后台下载任务（协作式取消，不破坏已下载文件）。

        未确认时先弹确认框（选取消 → 什么都不变）；确认后 abort +
        requestInterruption，worker 真正退出前该实例禁止重新下载。
        取消不记失败、不弹错误框——任务中心记「已取消」。
        round-170：暂停中的任务也走这里（worker 已停，直接清理并取消）。
        """
        w = self._dl_workers.get(inst_id)
        paused = bool(self._dl_paused.get(inst_id))
        if w is None and not paused:
            return False
        if w is not None:
            try:
                running = bool(w.isRunning())
            except RuntimeError:  # C++ 对象已删除
                running = False
            if not running:
                return False
        inst = self.inst_mgr.get(inst_id)
        name = getattr(inst, "name", "") or inst_id
        if not confirmed and not paused:
            try:
                from .win_rounded import ask
                _yes = t("launch.cancel_download")
                ans = ask(self, t("launch.cancel_download_title"),
                          t("launch.cancel_download_msg", name=name),
                          buttons=(t("common.cancel"), _yes))
            except Exception:  # noqa: BLE001 - 确认框不可用就不取消
                return False
            if ans != _yes:
                return False
        # 1) 协作式中断：在途下载抛错，线程不再写盘。
        if w is not None:
            try:
                w.abort()
                w.requestInterruption()
            except Exception:  # noqa: BLE001
                pass
            # 2) 登记「收尾中」：ProgressWorker 的 finished 被自定义信号遮蔽
            #    （取消时不会发出），所以用轮询 isRunning() 等线程真正停下。
            self._dl_stopping[inst_id] = w
            QTimer.singleShot(
                300, lambda iid=inst_id, ww=w: self._poll_dl_stopping(iid, ww))
        # 3) 任务记录：取消不是失败。
        try:
            from .core.task_center import get_task_center
            tid = self._dl_task_ids.pop(inst_id, "")
            if tid:
                get_task_center().cancel(tid, t("launch.dl_cancelled"))
        except Exception:  # noqa: BLE001
            pass
        self._dl_workers.pop(inst_id, None)
        self._dl_pct.pop(inst_id, None)
        self._dl_paused.pop(inst_id, None)
        # round-203：取消「暂停中的任务」时已没有 worker，闸门得当场放开；
        # 有 worker 的由 _on_dl_stopping_done 等线程退出后释放。
        if inst_id not in self._dl_stopping:
            self._release_dl_gate(inst_id)
        # 4) UI 复位。round-177：取消后必须先断开该 worker 的状态栏连接，
        #    否则它的速度轮询/stall 定时器会继续刷「9」把新任务数字盖掉。
        self._unbind_status_worker(w)
        try:
            self._progress.setVisible(False)
            self._set_speed("")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.instances_page.set_instance_task(inst_id, "")
        except Exception:  # noqa: BLE001
            pass
        if not silent:
            try:
                self.statusBar().showMessage(
                    t("status.download_cancelled", name=name), 6000)
            except Exception:  # noqa: BLE001
                pass
        dlg = self._dl_dlgs.pop(inst_id, None)
        if dlg is not None:
            try:
                dlg.mark_cancelled(t("launch.dl_cancelled"))
                QTimer.singleShot(1200, dlg.close)
            except Exception:  # noqa: BLE001
                pass
        return True

    def _poll_dl_stopping(self, inst_id: str, worker, tries: int = 0) -> None:
        """round-168：轮询取消收尾的 worker 是否已停止（最多约 18 秒）。"""
        try:
            running = bool(worker.isRunning())
        except RuntimeError:  # C++ 对象已删除
            running = False
        if not running or tries >= 60:
            self._on_dl_stopping_done(inst_id, worker)
            return
        QTimer.singleShot(
            300, lambda: self._poll_dl_stopping(inst_id, worker, tries + 1))

    def _on_dl_stopping_done(self, inst_id: str, worker) -> None:
        """round-168：取消收尾完成 → 允许同实例重新下载。"""
        if self._dl_stopping.get(inst_id) is worker:
            self._dl_stopping.pop(inst_id, None)
        # round-203：线程真正停下后才放开闸门 —— 在收尾期间放开会让「启动」
        # 立刻抢进来，与还没退出的旧线程一起写盘，等于没锁。
        self._release_dl_gate(inst_id)

    def _release_dl_gate(self, inst_id: str) -> None:
        """round-203：释放该实例的全局下载闸门（重复调用无害）。"""
        key = getattr(self, "_dl_gate_keys", {}).pop(inst_id, "")
        if not key:
            return
        try:
            from .core.dl_gate import release
            release(key)
        except Exception:  # noqa: BLE001 - 闸门释放失败不影响 UI
            pass

    # ── round-177：状态栏信号归属 ────────────────────────────────────────
    def _bind_status_worker(self, worker) -> None:
        """把状态栏 status/speed/progress 接到带「worker 归属」的槽上。

        此前两路 worker 直连 ``statusBar().showMessage`` / ``_set_speed`` /
        ``_set_progress``，取消或失败时只把 worker 从 ``_dl_workers`` 移除、
        从不 disconnect；而 ``ProgressWorker`` 的速度轮询线程与 stall 定时器
        仍会发信号，``_set_progress`` 甚至把进度条重新点亮。于是旧任务的
        残留计数与新任务的正确值交替刷新，就是左下角「正常 → 9 → 正常」。
        """
        if worker is None or worker in self._status_links:
            return
        f_status = lambda text, ww=worker: self._status_text(ww, text)
        f_speed = lambda text, ww=worker: self._status_speed(ww, text)
        f_progress = lambda v, m, ww=worker: self._status_progress(ww, v, m)
        worker.status.connect(f_status)
        worker.speed.connect(f_speed)
        worker.progress.connect(f_progress)
        self._status_links[worker] = (f_status, f_speed, f_progress)

    def _unbind_status_worker(self, worker) -> None:
        """任务终态：精确断开该 worker 的三路状态栏连接并清空显示。"""
        if worker is None:
            return
        links = self._status_links.pop(worker, None)
        if links:
            for sig, fn in zip((worker.status, worker.speed, worker.progress),
                               links):
                try:
                    sig.disconnect(fn)
                except (RuntimeError, TypeError):
                    pass
        # 只有确实没有其它在册任务时才收起进度条，避免误伤并发下载。
        if not self._status_links:
            try:
                self._progress.setVisible(False)
                self._set_speed("")
            except RuntimeError:  # C++ 对象已删除
                pass

    def _status_worker_alive(self, worker) -> bool:
        """worker 仍在登记表内才允许写状态栏；已取消/完成/暂停的一律丢弃。"""
        if worker is None:
            return False
        if worker is getattr(self, "_play_worker", None):
            return True
        return any(v is worker
                   for v in getattr(self, "_dl_workers", {}).values())

    def _status_text(self, worker, text: str) -> None:
        if self._status_worker_alive(worker):
            self.statusBar().showMessage(text)

    def _status_speed(self, worker, text: str) -> None:
        if self._status_worker_alive(worker):
            self._set_speed(text)

    def _status_progress(self, worker, value: int, maximum: int) -> None:
        if self._status_worker_alive(worker):
            self._set_progress(value, maximum)

    def _set_speed(self, text: str) -> None:
        """round-110 A：状态栏实时速度标签（空串则收起）。"""
        try:
            self._speed_lbl.setText(text or "")
            self._speed_lbl.setVisible(bool(text))
        except RuntimeError:  # C++ 对象已删除
            pass

    def _set_progress(self, value: int, maximum: int):
        if maximum and maximum > 0:
            self._progress.setMaximum(maximum)
            self._progress.setValue(value)
        else:
            self._progress.setMaximum(0)  # indeterminate
        self._progress.setVisible(True)

    def eventFilter(self, obj, event):
        """round-107 / round-151：点击底部状态栏（任意位置）→ 召回任务对话框。"""
        if event.type() == QEvent.Type.MouseButtonPress:
            # 任务按钮自己处理点击，别让状态栏召回逻辑把它当成「点状态栏」。
            if obj is getattr(self, "_tasks_btn", None):
                return False
            bar = self.statusBar()
            if obj is bar or (isinstance(obj, QWidget) and bar.isAncestorOf(obj)):
                self._reopen_launch_task()
                return False
        return super().eventFilter(obj, event)

    def open_tasks(self):
        """从任意页面进入下载任务分区（页内切换，不新增弹窗）。"""
        try:
            from_key = self._current_page_key() or ""
        except Exception:  # noqa: BLE001 - 取不到来源页就按资源中心内跳转处理
            from_key = ""
        self._show_page("store")
        page = getattr(self, "store_page", None)
        if page is not None:
            page.show_tasks(return_key=from_key)

    def _on_task_retry(self, inst_id: str):
        """任务分区里点「重试」：只重发能可靠定位的下载任务。"""
        if inst_id:
            self._start_instance_download(inst_id, allow_external=True)

    def _active_task_dialog(self):
        """返回 ``(对话框, 页面 key)``；没有进行中的任务时返回 ``(None, "")``。"""
        for iid, w in list(getattr(self, "_dl_workers", {}).items()):
            try:
                if not w.isRunning():
                    continue
            except RuntimeError:  # 已销毁的 QThread
                continue
            dlg = getattr(self, "_dl_dlgs", {}).get(iid)
            if dlg is not None:
                return dlg, "instances"
        # round-170：暂停中的下载 worker 已停，但对话框仍有效。
        for iid, dlg in list(getattr(self, "_dl_dlgs", {}).items()):
            if not self._dl_paused.get(iid):
                continue
            try:
                dlg.isVisible()
            except RuntimeError:  # 已销毁的对话框
                continue
            return dlg, "instances"
        pw = getattr(self, "_play_worker", None)
        dlg = getattr(self, "_launch_dlg", None)
        try:
            running = bool(pw is not None and pw.isRunning())
        except RuntimeError:
            running = False
        if running and dlg is not None:
            return dlg, (getattr(self, "_task_page_key", "") or "instances")
        return None, ""

    def _current_page_key(self) -> str:
        """当前栈页对应的导航 key（找不到映射时回退 ``instances``）。"""
        try:
            idx = self.stack.currentIndex()
        except Exception:  # noqa: BLE001
            return "instances"
        for key, i in STACK_INDEX.items():
            if i == idx:
                return key
        return "instances"

    def _goto_page_key(self, key: str) -> None:
        """切回任务发起时所在的页面（不改变实例选中状态）。"""
        if not key:
            return
        if self.nav_layout == "pcl2":
            self._pcl2_goto(key)
            return
        try:
            self.nav.setCurrentRow(self._nav_row(key))
        except Exception:  # noqa: BLE001 - 导航不可用时不阻断召回
            pass

    def _reopen_launch_task(self):
        """把后台仍在进行的启动/下载任务对话框重新拉到前台，并回到对应页面。

        round-151：无进行中的任务时**不响应**（不切页、不弹窗）；点击状态栏
        任意位置都算，不再要求精准点中 8px 进度条。
        """
        dlg, page_key = self._active_task_dialog()
        if dlg is None:
            return
        self._goto_page_key(page_key)
        try:
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
        except RuntimeError:  # 对话框已被销毁（C++ 对象已删除）
            if dlg is getattr(self, "_launch_dlg", None):
                self._launch_dlg = None

    # ---- top bar (full width, custom title bar) ----
    def _build_titlebar(self):
        bar = QWidget()
        bar.setFixedHeight(48)
        bar.setProperty("cls", "titlebar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 0, 8, 0)
        lay.setSpacing(10)

        logo = QLabel()
        logo.setPixmap(self._titlebar_logo_pixmap())
        logo.setFixedSize(32, 32)
        logo.setStyleSheet("padding-left: 2px;")
        lay.addWidget(logo)
        self._tb_logo = logo
        name = QLabel(brand_custom.custom_title_text(self.cfg))
        name.setProperty("cls", "big")
        name.setStyleSheet(f"color: {COLORS['accent']}; font-weight: 600; font-size: 15px;")
        lay.addWidget(name)
        self._tb_name = name
        # round-107 侧栏图标模式（像 Blockhelm）：汉堡按钮常驻标题栏，收起后
        # 左侧导航只剩图标、宽度收窄；仅 AC 左侧导航布局可见（顶栏布局不适用）。
        from .ui_kit import state_pix as _state_pix
        self.nav_toggle_btn = QPushButton()
        self.nav_toggle_btn.setIcon(QIcon(_state_pix("menu", COLORS["text_sub"], 16)))
        self.nav_toggle_btn.setIconSize(QSize(16, 16))
        self.nav_toggle_btn.setFixedSize(34, 34)
        self.nav_toggle_btn.setCursor(Qt.PointingHandCursor)
        self.nav_toggle_btn.setProperty("cls", "icon-btn")
        self.nav_toggle_btn.setToolTip(t("nav.collapse_sidebar"))
        self.nav_toggle_btn.clicked.connect(self._toggle_nav_collapsed)
        apply_feedback_to_button(self.nav_toggle_btn, press_scale=True, focus_ring=True)
        self.nav_toggle_btn.setVisible(False)  # 真实可见性在 nav 布局确定后设置
        lay.addWidget(self.nav_toggle_btn)
        lay.addStretch(1)

        # ── Account button (dropdown menu for switch / add / remove) ──
        self.account_btn = QPushButton(t("topbar.login"))
        self.account_btn.setMinimumHeight(34)
        self.account_btn.setIcon(icon("account"))
        self.account_btn.setIconSize(QSize(16, 16))
        apply_feedback_to_button(self.account_btn, press_scale=True, focus_ring=True)
        if self.current_account:
            self.account_btn.setText(self.current_account.get("name", t("topbar.login")))
        # Click behavior depends on login state (handled in _on_account_btn):
        #  - no account → open the login dialog directly (no menu)
        #  - has account → pop the dropdown (switch / skin / remove / add)
        self.account_menu = QMenu(self)
        self.account_menu.aboutToShow.connect(self._build_account_menu)
        self.account_btn.clicked.connect(self._on_account_btn_clicked)
        lay.addWidget(self.account_btn)

        # ── Theme toggle pill (light/dark quick switch, top-right) ──
        self.theme_btn = self._build_theme_toggle()
        lay.addWidget(self.theme_btn)

        # ── Diagnostics & repair ──
        self.diag_btn = QPushButton()
        self.diag_btn.setIcon(icon("repair"))
        self.diag_btn.setIconSize(QSize(18, 18))
        self.diag_btn.setFixedSize(38, 34)
        self.diag_btn.setToolTip(t("diag.title"))
        self.diag_btn.setCursor(Qt.PointingHandCursor)
        self.diag_btn.setProperty("cls", "icon-btn")
        self.diag_btn.clicked.connect(self._open_diagnostics)
        apply_feedback_to_button(self.diag_btn, press_scale=True, focus_ring=True)
        lay.addWidget(self.diag_btn)

        # ── Window controls (frameless) — vector glyphs, not Unicode ──
        wc = _win_btn_colors()
        self._win_btns: dict[str, _WinBtn] = {}
        for name, kind, slot in [
            ("min", "min", self.showMinimized),
            ("max", "max", self._toggle_max),
            ("close", "close", self.close),
        ]:
            if name == "close":
                btn = _WinBtn(
                    kind,
                    normal_color=wc["normal"],
                    hover_color=wc["close_hover"],
                    hover_bg=wc["close_bg"],
                    slot=slot,
                )
            else:
                btn = _WinBtn(
                    kind,
                    normal_color=wc["normal"],
                    hover_color=wc["hover"],
                    hover_bg=wc["hover_bg"],
                    slot=slot,
                )
            btn.setObjectName(f"win_{name}")
            lay.addWidget(btn)
            self._win_btns[name] = btn

        # Re-render icons when the user switches theme mode/pack at runtime.
        on_theme_change(self._refresh_win_icons)

        return bar

    # ---- round-136 品牌自定义（标题栏标志 / 左上角文本 / 窗口图标）----
    def _titlebar_logo_pixmap(self):
        """标题栏左上角标志：优先用户自定义图，回落内置 logo.svg。"""
        pm = brand_custom.load_pixmap(brand_custom.custom_logo_path(self.cfg), 30)
        if pm is not None and not pm.isNull():
            return pm
        return icon("logo").pixmap(30, 30)

    def _refresh_titlebar_brand(self):
        """设置保存后刷新标题栏标志与左上角文本（标题栏不随 retranslate 重建）。"""
        lb = getattr(self, "_tb_logo", None)
        if lb is not None:
            lb.setPixmap(self._titlebar_logo_pixmap())
        nm = getattr(self, "_tb_name", None)
        if nm is not None:
            nm.setText(brand_custom.custom_title_text(self.cfg))
            # round-259：accent 是构造期内联 QSS 快照，改强调色后标题栏文字
            # 一直停在旧色。这里同帧刷新，避免与全局 QSS 变色脱节。
            nm.setStyleSheet(
                f"color: {COLORS['accent']}; font-weight: 600; font-size: 15px;")

    def _apply_window_icon(self):
        """窗口/任务栏图标：优先用户自定义图，回落内置 logo。"""
        path = brand_custom.custom_logo_path(self.cfg)
        if path:
            ico = QIcon(path)
            for _sz in (16, 24, 32, 48, 64, 128, 256):
                ico.addPixmap(ico.pixmap(_sz, _sz))
            self.setWindowIcon(ico)
            return
        _icon_base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "icons")
        _icon_path = None
        for _ext in ("png", "ico"):
            _p = os.path.normpath(os.path.join(_icon_base, f"logo.{_ext}"))
            if os.path.isfile(_p):
                _icon_path = _p
                break
        if _icon_path:
            ico = QIcon(_icon_path)
            for _sz in (16, 24, 32, 48, 64, 128, 256):
                ico.addPixmap(ico.pixmap(_sz, _sz))
            self.setWindowIcon(ico)

    def _refresh_win_icons(self):
        """Re-render the window-control glyphs for the current theme colors."""
        wc = _win_btn_colors()
        btns = getattr(self, "_win_btns", None)
        if not btns:
            return
        for name, b in btns.items():
            b._normal = wc["normal"]
            b._hover = wc["close_hover"] if name == "close" else wc["hover"]
            b._hover_bg = wc["close_bg"] if name == "close" else wc["hover_bg"]
            b._update_style()
            b.setIcon(QIcon(_win_svg_pixmap(b._kind, b._normal, 18)))

    def _toggle_max(self):
        if self.isMaximized():
            self.showNormal()
            self._win_btns["max"].set_kind("max")
        else:
            self.showMaximized()
            self._win_btns["max"].set_kind("restore")

    # ── theme toggle pill ──────────────────────────────────────────────────
    def _build_theme_toggle(self) -> QPushButton:
        b = QPushButton()
        b.setProperty("cls", "theme-toggle")
        b.setCursor(Qt.PointingHandCursor)
        b.setMinimumWidth(86)
        b.setMinimumHeight(34)
        b.clicked.connect(self._toggle_theme)
        on_theme_change(self._refresh_theme_toggle)
        self._style_theme_toggle(b)
        # round-84 修复「主题切换按钮只有空框」：图标/文字只在 on_theme_change
        # 里设置，而启动时 set_theme_mode 早于标题栏构建 → 从不触发，按钮永远
        # 是空框。构建时立即渲染一次初始图标 + 文字。
        self._refresh_theme_toggle(b)
        apply_feedback_to_button(b, press_scale=True, focus_ring=True)
        return b

    def _style_theme_toggle(self, b: QPushButton) -> None:
        # round-74 主题一致性：色值不再按 dark 布尔写死，直接读 COLORS token，
        # 任何主题包（含"控制中枢"等自定义色）都自适应；字号走 F_MD 层级。
        c = COLORS
        bg = c.get("bg_btn", "#FFFFFF" if get_theme_mode() == "light" else "#33333A")
        brd = c.get("border", "#E5E7EB")
        fg = c.get("text_main", "#1A1A2E")
        hover = c.get("bg_hover", "#F0F1F3")
        b.setStyleSheet(
            f"QPushButton {{ background:{bg}; color:{fg}; border:1px solid {brd};"
            f" border-radius:17px; padding:3px 14px; font-size:{F_MD}px; font-weight:600; }}"
            f"QPushButton:hover {{ background:{hover}; }}"
        )

    def _refresh_theme_toggle(self, _btn=None) -> None:
        b = _btn or getattr(self, "theme_btn", None)
        if b is None:
            return
        dark = get_theme_mode() == "dark"
        b.setText(t("theme.toggle_dark") if dark else t("theme.toggle_light"))
        # round-84 修复「主题切换按钮只有空框」第二阶段：不再依赖 SVG 文件/
        # QRC 资源加载（偶发失败会留下空框），改由 QPainter 程序绘制月亮/太阳，
        # 颜色取自当前主题文本色，任何启动时机、任何主题包下都必然可见。
        b.setIcon(self._theme_icon(dark))
        b.setIconSize(QSize(16, 16))
        b.setToolTip(t("settings.theme.light") if dark else t("settings.theme.dark"))
        # round-259：_style_theme_toggle 是内联 QSS（优先级高于全局 QSS），
        # 旧实现只换 text/icon/tooltip，胶囊底色/文字色永远停在构造时的主题。
        self._style_theme_toggle(b)

    @staticmethod
    def _theme_icon(dark: bool) -> QIcon:
        """程序绘制月亮（深色）/ 太阳（浅色）图标，杜绝资源缺失导致的空框。"""
        from PySide6.QtGui import QPen
        from PySide6.QtCore import QPointF, QLineF
        import math

        col = QColor(COLORS.get("text_main", "#FFFFFF" if dark else "#1F2937"))
        pm = QPixmap(36, 36)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        cx = cy = 18.0
        if dark:
            # 月牙：大半圆减去偏移小圆，露出缺口
            big = QPainterPath()
            big.addEllipse(QRectF(cx - 11, cy - 11, 22, 22))
            hole = QPainterPath()
            hole.addEllipse(QRectF(cx - 5.5, cy - 4.5, 22, 22))
            p.fillPath(big.subtracted(hole), col)
        else:
            # 太阳：实心圆 + 八条放射短射线
            p.setPen(QPen(col, 2.4, Qt.SolidLine, Qt.RoundCap))
            p.setBrush(col)
            p.drawEllipse(QPointF(cx, cy), 5.6, 5.6)
            for i in range(8):
                a = i * 45 * math.pi / 180.0
                dx, dy = math.cos(a), math.sin(a)
                p.drawLine(QLineF(
                    QPointF(cx + dx * 9.5, cy + dy * 9.5),
                    QPointF(cx + dx * 13.5, cy + dy * 13.5)))
        p.end()
        return QIcon(pm)

    def _toggle_theme(self) -> None:
        from .theme import apply_qss
        mode = "dark" if get_theme_mode() == "light" else "light"
        set_theme_mode(mode)
        apply_qss()
        try:
            self.cfg["theme_mode"] = mode
            save_config(self.cfg)
        except Exception:  # noqa: BLE001 - persistence must never break switching
            pass

    # ── launcher window geometry persistence ──
    def _restore_geometry(self):
        """Re-apply the saved window size / position / maximized state."""
        if self.cfg.get("win_maximized"):
            self.showMaximized()
            return
        geo = self.cfg.get("win_geometry")
        if isinstance(geo, (list, tuple)) and len(geo) == 4:
            try:
                x, y, w, h = (int(v) for v in geo)
            except (TypeError, ValueError):
                return
            if w >= 900 and h >= 600:
                # round-226：上次在副屏（x>=1920）关闭、副屏拔线后照旧
                # setGeometry 会让整窗不可见，表现为「启动器没起来」。
                from PySide6.QtGui import QGuiApplication
                visible = False
                for scr in QGuiApplication.screens():
                    g = scr.availableGeometry()
                    if g.x() <= x < g.right() and g.y() <= y < g.bottom():
                        visible = True
                        break
                if visible:
                    self.setGeometry(x, y, w, h)
                else:
                    from .win_geometry import center_on_screen
                    center_on_screen(self)

    # ── round-83 系统托盘（关窗藏托盘常驻）──────────────────────
    def _init_tray(self) -> None:
        """构建系统托盘图标 + 右键菜单。系统不支持时静默跳过（self._tray 置 None）。"""
        self._tray = None
        self._tray_force_quit = False   # 托盘「退出」/自动关闭 → 真正退出而非隐藏
        self._tray_hide_msg = False     # 本次会话已提示过「已最小化到托盘」
        try:
            from PySide6.QtWidgets import QSystemTrayIcon, QMenu
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            tray = QSystemTrayIcon(icon("ac_launcher_icon"), self)
            menu = QMenu()
            act_show = menu.addAction(t("tray.show"))
            act_show.triggered.connect(self._tray_show)
            act_instances = menu.addAction(t("tray.instances"))
            act_instances.triggered.connect(
                lambda: self._tray_show(_page="instances"))
            act_kill = menu.addAction(t("tray.kill_game"))
            act_kill.triggered.connect(self.kill_game)
            menu.addSeparator()
            # round-168：显式强制退出——杀游戏 + 断任务 + 退出，不弹确认。
            act_force = menu.addAction(t("tray.force_quit"))
            act_force.triggered.connect(self._force_quit)
            act_quit = menu.addAction(t("tray.quit"))
            act_quit.triggered.connect(self._tray_quit)
            tray.setContextMenu(menu)
            tray.setToolTip(APP_DISPLAY)
            tray.activated.connect(self._on_tray_activated)
            tray.show()
            self._tray = tray
        except Exception:  # noqa: BLE001 - 托盘失败绝不能崩启动器
            self._tray = None

    def _on_tray_activated(self, reason) -> None:
        """单击托盘图标 → 恢复窗口（双击是 QSystemTrayIcon 平台默认行为，也兜底）。"""
        try:
            from PySide6.QtWidgets import QSystemTrayIcon
            if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                          QSystemTrayIcon.ActivationReason.DoubleClick):
                self._tray_show()
        except Exception:  # noqa: BLE001
            pass

    def _tray_show(self, _page: str = "") -> None:
        """从托盘恢复主窗口（必要时跳到指定页）。"""
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        if _page:
            self._show_page(_page)
        self.raise_()
        self.activateWindow()

    def _tray_quit(self) -> None:
        """托盘「退出启动器」：真正退出（不藏托盘）。

        round-168：有任务/游戏在跑时先确认，避免误点中断下载或让人误以为
        游戏也会被关掉。
        """
        if self._has_active_tasks() or getattr(self, "_game_procs", None):
            if not self._confirm_quit_with_tasks():
                return
        self._tray_force_quit = True
        self.close()

    def _force_quit(self) -> None:
        """round-168：托盘「强制退出（结束游戏）」——无确认，杀游戏 + 断任务。"""
        self._tray_force_quit = True
        try:
            self.kill_game()
        except Exception:  # noqa: BLE001 - 强退绝不能被清理失败挡住
            pass
        try:
            self._abort_all_tasks()
        except Exception:  # noqa: BLE001
            pass
        self.close()

    def _has_active_tasks(self) -> bool:
        """round-168：是否还有下载/启动 worker 在跑（含取消收尾）。

        round-226：运行中的游戏也算「有事在跑」。UI 的
        ``tray.quit_game_note`` 明确承诺「退出启动器后游戏仍会继续」，
        所以这里只负责让退出前弹出那句提示，不杀进程。
        """
        if getattr(self, "_game_procs", None):
            return True
        seen = set()
        for w in list(getattr(self, "_dl_workers", {}).values()) + \
                list(getattr(self, "_dl_stopping", {}).values()):
            if id(w) in seen:
                continue
            seen.add(id(w))
            try:
                if w.isRunning():
                    return True
            except RuntimeError:  # C++ 对象已删除
                continue
        pw = getattr(self, "_play_worker", None)
        try:
            return bool(pw is not None and pw.isRunning())
        except RuntimeError:
            return False

    def _abort_all_tasks(self) -> None:
        """round-168：退出前主动取消全部任务，缩短 drain_workers 的等待。"""
        for iid in list(getattr(self, "_dl_workers", {}).keys()):
            try:
                self._cancel_download(iid, confirmed=True, silent=True)
            except Exception:  # noqa: BLE001
                pass
        pw = getattr(self, "_play_worker", None)
        try:
            if pw is not None and pw.isRunning():
                self._cancel_launch(getattr(self, "_last_inst", None),
                                    confirmed=True, silent=True)
        except Exception:  # noqa: BLE001
            pass

    def _confirm_quit_with_tasks(self) -> bool:
        """round-168：带着任务退出前的确认；确认框不可用时允许退出。"""
        try:
            from .win_rounded import ask
            msg = t("tray.quit_confirm_msg")
            if getattr(self, "_game_procs", None):
                msg = msg + "\n" + t("tray.quit_game_note")
            _yes = t("tray.quit_and_abort")
            ans = ask(self, t("tray.quit_confirm_title"), msg,
                      buttons=(t("common.cancel"), _yes))
            return ans == _yes
        except Exception:  # noqa: BLE001 - 宁可退出也不把窗口卡住
            return True

    def _tray_notify_hide(self) -> None:
        """首次藏入托盘时气泡提示一次（避免用户误以为程序退出）。"""
        if self._tray_hide_msg or self._tray is None:
            return
        self._tray_hide_msg = True
        try:
            self._tray.showMessage(
                APP_DISPLAY, t("tray.hidden"),
                icon("ac_launcher_icon"), 3000)
        except Exception:  # noqa: BLE001
            pass

    def closeEvent(self, event):
        """Persist the launcher window geometry so the next launch restores it."""
        try:
            self.cfg["win_maximized"] = self.isMaximized()
            if not self.isMaximized():
                g = self.geometry()
                self.cfg["win_geometry"] = list(g.getRect())
            save_config(self.cfg)
        except Exception:  # noqa: BLE001 - geometry save must never block exit
            pass
        # round-83 托盘：普通关闭（非托盘退出/非自动释放）且设置开启且系统可用
        # → 拦截为隐藏到托盘，游戏进程/下载任务保持运行。
        if (not getattr(self, "_tray_force_quit", False)
                and self.cfg.get("tray_minimize", True)
                and getattr(self, "_tray", None) is not None
                and not getattr(self, "_tray_auto_quit", False)):
            event.ignore()
            self.hide()
            self._tray_notify_hide()
            return
        # round-168：真关闭时若还有下载/启动任务，先确认（托盘退出已确认过，
        # _tray_force_quit 会跳过这里）。选「取消」→ 窗口保持打开。
        if (not getattr(self, "_tray_force_quit", False)
                and not getattr(self, "_tray_auto_quit", False)
                and self._has_active_tasks()):
            if not self._confirm_quit_with_tasks():
                event.ignore()
                return
        # 退出前主动 abort，避免 aboutToQuit 的 drain_workers 等满 4 秒。
        try:
            self._abort_all_tasks()
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(event)
        # main.py 已把 quitOnLastWindowClosed 置 False（防首启 splash→教程
        # 空窗期误退出），因此主窗口的**实关闭**必须显式退出 app，否则窗口关了
        # 进程还挂着。托盘退出、启动后自动关闭、标题栏 × 都汇聚到这里。
        if event.isAccepted():
            from PySide6.QtWidgets import QApplication
            QApplication.quit()

    # ── AC layout: left vertical nav (the historical default) ──
    def _build_ac_nav(self, body: QHBoxLayout):
        nav = QListWidget()
        nav.setObjectName("ac-nav")
        # round-107 图标模式（像 Blockhelm）：收起后宽度收窄到 56（只留图标），
        # 展开 184。宽度用固定 min==max 控制，动画时同步改两者即可平滑过渡。
        self._nav_icons_only = bool(self.cfg.get("nav_collapsed", False))
        _w = 56 if self._nav_icons_only else 184
        nav.setMinimumWidth(_w)
        nav.setMaximumWidth(_w)
        nav.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # 图标模式的条目宽度跟视口一致（否则比视口宽 1px → 底部横向滚动条冒出来）
        nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        nav.setResizeMode(QListView.Adjust)
        nav.setIconSize(QSize(22, 22))
        nav.setSpacing(0)  # 不要额外间距，留给 QSS padding
        nav.setContentsMargins(6, 4, 6, 4)
        nav.setUniformItemSizes(True)  # 性能 + 固定行高
        nav.setProperty("compact", "true" if self._nav_icons_only else "false")
        nav.currentRowChanged.connect(self._on_nav)
        self.nav = nav
        self._populate_ac_nav()
        if self._nav_icons_only:
            try:
                self.nav_toggle_btn.setToolTip(t("nav.expand_sidebar"))
            except Exception:
                pass
        body.addWidget(nav)

    def _toggle_nav_collapsed(self):
        """round-107 侧栏收起/展开（图标模式）：重建导航 + 宽度动画，状态持久化。"""
        self._nav_icons_only = not getattr(self, "_nav_icons_only", False)
        target = 56 if self._nav_icons_only else 184
        self._populate_ac_nav()
        try:
            self.nav.setProperty("compact", "true" if self._nav_icons_only else "false")
            self.nav.style().unpolish(self.nav)
            self.nav.style().polish(self.nav)
        except Exception:
            pass
        from PySide6.QtCore import QVariantAnimation, QEasingCurve
        _dur = motion_ms(MOTION_QUICK_MS)   # round-152：减少动效时归零
        if _dur <= 0:
            # 减少动效：不做宽度过渡，直接落位。
            try:
                self.nav.setMinimumWidth(target)
                self.nav.setMaximumWidth(target)
            except Exception:  # noqa: BLE001
                pass
            self._nav_anim = None
        else:
            anim = QVariantAnimation(self)
            anim.setDuration(_dur)
            anim.setStartValue(self.nav.width())
            anim.setEndValue(target)
            anim.setEasingCurve(QEasingCurve.OutCubic)

            def _step(v):
                try:
                    self.nav.setMinimumWidth(int(v))
                    self.nav.setMaximumWidth(int(v))
                except Exception:  # noqa: BLE001
                    pass

            anim.valueChanged.connect(_step)
            anim.start()
            self._nav_anim = anim  # 防 GC
        try:
            self.cfg["nav_collapsed"] = self._nav_icons_only
            save_config(self.cfg)
        except Exception:
            pass
        try:
            self.nav_toggle_btn.setToolTip(
                t("nav.expand_sidebar") if self._nav_icons_only
                else t("nav.collapse_sidebar"))
        except Exception:
            pass

    def _populate_ac_nav(self):
        """(Re)build the grouped left sidebar.

        Group headers are non-selectable rows (NoItemFlags) with a small grey
        label, mirroring how mainstream launchers split the navigation into zones. The
        row → key mapping is rebuilt here because headers occupy rows.
        """
        nav = self.nav
        nav.blockSignals(True)
        nav.clear()
        self._nav_row_map: dict[int, str] = {}
        # round-107 图标模式：隐藏分组标题、条目只留居中图标，hover 出 tooltip。
        icons_only = getattr(self, "_nav_icons_only", False)
        # 只有图标时要自己居中画图标（默认委托会把图标推到文字起始处）
        nav.setItemDelegate(
            _IconNavDelegate(nav) if icons_only else QStyledItemDelegate(nav))
        for gi, (group_title, items) in enumerate(NAV_GROUPS):
            # round-265：折叠图标态没有文字分组标题——在每个带标题的分组前
            # 插一条极淡细线，保持与展开态一致的分组信号。首页主项（gi=0，
            # 无标题）不插，避免顶部孤线；_nav_row_map 只记真实项，分隔行不占 key。
            if icons_only and group_title is not None and gi > 0:
                sep = QListWidgetItem("\u0000sep")
                sep.setFlags(Qt.NoItemFlags)
                nav.addItem(sep)
            if group_title is not None and not icons_only:
                hdr = QListWidgetItem()
                hdr.setFlags(Qt.NoItemFlags)          # not clickable
                hdr.setSizeHint(QSize(0, 32))
                nav.addItem(hdr)
                hlabel = QLabel("   " + t(group_title))
                hlabel.setProperty("cls", "nav-group")
                nav.setItemWidget(hdr, hlabel)
            for label_key, key in items:
                label = t(label_key)
                it = QListWidgetItem(_nav_item_icon(key, 22),
                                     "" if icons_only else label)
                if icons_only:
                    it.setTextAlignment(Qt.AlignCenter)
                    it.setToolTip(label)
                    it.setSizeHint(QSize(0, _IconNavDelegate.ROW_H))
                nav.addItem(it)
                self._nav_row_map[nav.count() - 1] = key
        # round-167：已安装的功能扩展包单列「扩展」分组（删包后整组消失）
        _feat = self._feature_nav_items()
        if _feat:
            if not icons_only:
                hdr = QListWidgetItem()
                hdr.setFlags(Qt.NoItemFlags)
                hdr.setSizeHint(QSize(0, 32))
                nav.addItem(hdr)
                hlabel = QLabel("   " + t("nav.group.extensions"))
                hlabel.setProperty("cls", "nav-group")
                nav.setItemWidget(hdr, hlabel)
            for label, key, ico_name in _feat:
                it = QListWidgetItem(icon(ico_name), "" if icons_only else label)
                if icons_only:
                    it.setTextAlignment(Qt.AlignCenter)
                    it.setToolTip(label)
                    it.setSizeHint(QSize(0, _IconNavDelegate.ROW_H))
                nav.addItem(it)
                self._nav_row_map[nav.count() - 1] = key
        # select the home row (first entry, no header above it → row 0)
        nav.setCurrentRow(0)
        nav.blockSignals(False)

    def _nav_row(self, key: str) -> int:
        for r, k in self._nav_row_map.items():
            if k == key:
                return r
        return 0

    # ── top-nav layout: top horizontal pill bar + context-aware left sidebar ──
    def _build_pcl2_nav(self, root: QVBoxLayout, body: QHBoxLayout):
        # Top pill bar (启动 / 下载 / 设置 / 工具).
        top = QWidget()
        top.setFixedHeight(52)
        top.setProperty("cls", "pcl2-top")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(16, 8, 16, 8)
        tl.setSpacing(8)
        tl.addStretch(1)
        self._pcl2_top_btns: dict[str, QPushButton] = {}
        self._pcl2_top_labels: dict[str, str] = {}
        self._pcl2_last_sub: dict[str, str] = {}
        self._pcl2_active_top = "home"
        for label_key, key in PCL2_TOP:
            b = QPushButton(icon(key), t(label_key))
            b.setProperty("cls", "pcl2-pill")
            b.setCheckable(True)
            b.setMinimumHeight(36)
            b.setIconSize(QSize(18, 18))
            b.clicked.connect(lambda _c=False, k=key: self._pcl2_on_top(k))
            apply_feedback_to_button(b, press_scale=True, focus_ring=True)
            self._pcl2_top_btns[key] = b
            self._pcl2_top_labels[key] = label_key
            tl.addWidget(b)
        tl.addStretch(1)
        root.addWidget(top)

        # Context-aware left sidebar (hidden for tabs without sub-items).
        side = QListWidget()
        side.setMinimumWidth(160)
        side.setMaximumWidth(240)
        side.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.setIconSize(QSize(20, 20))
        side.currentRowChanged.connect(self._pcl2_on_side)
        self.pcl2_side = side
        body.addWidget(side)

        self._pcl2_select_top("launch")

    def _pcl2_subs(self, key: str) -> list:
        """顶栏某一页的子导航项；「更多」追加已安装的功能扩展包。"""
        subs = list(PCL2_SIDEBAR.get(key, []))
        if key == "more":
            for pack in getattr(self, "_feature_packs", []):
                subs.append((self._feature_label(pack), f"feature:{pack.id}"))
        return subs

    def _nav_icon_name(self, key: str) -> str:
        """feature:<id> → 扩展清单里的图标名；其余 key 原样返回。"""
        if key.startswith("feature:"):
            fid = key.split(":", 1)[1]
            for pack in getattr(self, "_feature_packs", []):
                if pack.id == fid:
                    return pack.icon
        return key

    def _pcl2_select_top(self, key: str):
        """Switch the active top pill and (re)build its context sidebar."""
        self._pcl2_active_top = key
        for k, b in self._pcl2_top_btns.items():
            b.setChecked(k == key)
        subs = self._pcl2_subs(key)
        self.pcl2_side.blockSignals(True)
        self.pcl2_side.clear()
        if not subs:
            self.pcl2_side.setVisible(False)
            # No sidebar → the top pill maps directly to a page.
            #  settings → the settings page; online → placeholder.
            if key == "settings":
                self._pcl2_apply_sub("settings")
            else:
                self._pcl2_apply_sub(key)  # online → "敬请期待" placeholder
        else:
            self.pcl2_side.setVisible(True)
            for label_key, sub in subs:
                # 功能扩展包的名字已由清单本地化，不再走 i18n key
                label = label_key if sub.startswith("feature:") else t(label_key)
                self.pcl2_side.addItem(
                    QListWidgetItem(icon(self._nav_icon_name(sub)), label))
            # Restore the last-used sub-page for this tab, else the first one.
            last = self._pcl2_last_sub.get(key)
            idx = 0
            if last:
                for i, (_, s) in enumerate(subs):
                    if s == last:
                        idx = i
                        break
            self.pcl2_side.setCurrentRow(idx)
            self._pcl2_apply_sub(subs[idx][1])
        self.pcl2_side.blockSignals(False)

    def _pcl2_on_top(self, key: str):
        self._pcl2_select_top(key)

    def _pcl2_on_side(self, row: int):
        if row < 0:
            return
        subs = self._pcl2_subs(self._pcl2_active_top)
        if 0 <= row < len(subs):
            key = subs[row][1]
            self._pcl2_last_sub[self._pcl2_active_top] = key
            self._pcl2_apply_sub(key)

    def _pcl2_apply_sub(self, key: str):
        """Show the stack page for a sidebar / top item (top-nav layout)."""
        if key.startswith("feature:"):
            idx = self._feature_index.get(key.split(":", 1)[1])
        else:
            idx = STACK_INDEX.get(key)
        if idx is None:
            # No real page yet → show the "敬请期待" placeholder so the entry
            # is reachable but clearly marked as coming soon (功能
            # 完全对标后面来，未实现的先预留入口)。
            self._show_pcl2_placeholder(key)
            return
        if key == "home":
            self.home._refresh()
        # Note: settings used to reload() here, but rebuilding the whole page on
        # every open caused a ~1 s freeze. It is now only rebuilt when the
        # language changes (retranslate_ui) so values stay editable.
        self._switch_stack(idx)

    def _show_pcl2_placeholder(self, key: str):
        """Render a '敬请期待' page inside the top-nav main area for features that
        don't exist yet (联机 / 更多 …). Keeps the top-pill reachable while the
        real page ships later."""
        if not hasattr(self, "_pcl2_placeholder_widget"):
            from PySide6.QtWidgets import QVBoxLayout, QLabel
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(48, 40, 48, 40)
            lay.setSpacing(12)
            self._pcl2_ph_title = QLabel("")
            self._pcl2_ph_title.setProperty("cls", "title")
            lay.addWidget(self._pcl2_ph_title)
            self._pcl2_ph_body = QLabel("")
            self._pcl2_ph_body.setProperty("cls", "sub")
            self._pcl2_ph_body.setWordWrap(True)
            lay.addWidget(self._pcl2_ph_body)
            lay.addStretch(1)
            self._pcl2_placeholder_widget = w
            self.stack.addWidget(w)  # appended at the end
        # Map top-pill keys to readable titles via i18n.
        # round-206：四个占位键中英补齐，body 不再误用 title 键；未映射的
        # key 走通用占位文案，绝不把内部 key 原样 setText（旧实现缺键时
        # t(default=key) 会把 launch / download 这种英文裸键显示给玩家）。
        title_key = {
            "online": "pcl2.ph_online_title",
            "more": "pcl2.ph_more_title",
            "launch": "pcl2.ph_launch_title",
            "download": "pcl2.ph_download_title",
        }.get(key, "pcl2.ph_default_title")
        body_key = {
            "online": "pcl2.ph_online_body",
            "more": "pcl2.ph_more_body",
            "launch": "pcl2.ph_launch_body",
            "download": "pcl2.ph_download_body",
        }.get(key, "pcl2.ph_default_body")
        self._pcl2_ph_title.setText(t(title_key))
        self._pcl2_ph_body.setText(t(body_key))
        self.stack.setCurrentWidget(self._pcl2_placeholder_widget)

    def _pcl2_goto(self, key: str):
        """Programmatically jump to any page key from the top-nav."""
        # home now lives under the "launch" top pill; settings is its own pill.
        if key == "home":
            self._pcl2_select_top("launch")
            for i, (_, s) in enumerate(self._pcl2_subs("launch")):
                if s == "home":
                    self.pcl2_side.blockSignals(True)
                    self.pcl2_side.setCurrentRow(i)
                    self.pcl2_side.blockSignals(False)
                    self._pcl2_apply_sub("home")
                    return
            self._pcl2_apply_sub("home")
            return
        if key == "settings":
            self._pcl2_select_top("settings")
            return
        for top in PCL2_SIDEBAR:
            subs = self._pcl2_subs(top)
            for _, s in subs:
                if s == key:
                    self._pcl2_select_top(top)
                    for i, (_, s2) in enumerate(subs):
                        if s2 == key:
                            self.pcl2_side.blockSignals(True)
                            self.pcl2_side.setCurrentRow(i)
                            self.pcl2_side.blockSignals(False)
                            self._pcl2_apply_sub(key)
                            return

    def _on_nav(self, row: int):
        # Guard: QListWidget emits currentRowChanged(-1) when cleared (e.g. during
        # retranslate_ui) — never index a stale map with -1.
        if row < 0 or not hasattr(self, "_nav_row_map") or row not in self._nav_row_map:
            return
        key = self._nav_row_map[row]
        # Remember the row the user was on BEFORE clicking — used to restore
        # the nav highlight after a dialog (account / lobby) closes, so it
        # feels like a pop-up rather than a navigation.
        _PAGE_KEYS = ("home", "instances", "mods", "store", "versions",
                      "settings", "toolbox")
        if key in _PAGE_KEYS or key.startswith("feature:"):
            self._last_page_row = row
        if key.startswith("feature:"):
            fid = key.split(":", 1)[1]
            idx = self._feature_index.get(fid)
            if idx is not None:
                self._switch_stack(idx)
            return
        idx = {
            "home": 0, "instances": 1, "mods": 2, "store": 3,
            "versions": 4, "lobby": 5, "settings": 6,
            # round-233：百宝箱漏在这份手写表里 → 点侧栏被当成 dialog-only
            # 项，高亮弹回上一页且什么也不打开（"点了没反应"）。
            "toolbox": 7,
        }.get(key)
        if idx is not None:
            if key == "home":
                self.home._refresh()
            # Settings no longer reload()s on every open — see _pcl2_apply_sub.
            self._switch_stack(idx)
            return
        # ── Dialog-only nav items (account / lobby): visually stay on the
        # previous page (no nav row jump to home), open the dialog, then
        # restore the content stack to whatever page the user came from. ──
        saved_idx = self.stack.currentIndex()
        prev_row = getattr(self, "_last_page_row", 0)
        # Block signals while we snap the nav back, otherwise the row
        # change would re-enter _on_nav and bounce the user around.
        self.nav.blockSignals(True)
        try:
            self.nav.setCurrentRow(prev_row)
        finally:
            self.nav.blockSignals(False)
        try:
            if key == "account":
                self._open_account()
            elif key == "lobby":
                self._open_lobby()
        except Exception:
            pass  # dialog failed — don't crash navigation

        def _restore_nav():
            if 0 <= saved_idx < self.stack.count():
                self._switch_stack(saved_idx)
            else:
                self._switch_stack(0)
                self.home._refresh()
        QTimer.singleShot(50, _restore_nav)

    # ── 延迟构建页面（首次切换时调用） ──
    def _ensure_page(self, idx: int):
        """首次切换到 idx 时构建真实页面并连接信号，替换占位 QWidget。

        占位占住 QStackedWidget 的索引，移除占位后 insertWidget(idx) 会把真实
        页面放回原索引，其余未构建占位相对顺序不变，索引始终稳定。
        """
        if idx in self._built:
            return
        builder = self._page_builders.get(idx)
        if builder is None:
            return
        page = builder()
        ph = self._placeholders.pop(idx, None)
        if ph is not None:
            self.stack.removeWidget(ph)
            ph.deleteLater()
        self.stack.insertWidget(idx, page)
        self._built.add(idx)

    def _build_instances(self):
        self.instances_page = InstancesPage()
        self.instances_page.current_changed.connect(self._on_current_changed)
        self.instances_page.section_requested.connect(self._on_instance_section)
        self.instances_page.scan_done.connect(self._refresh_after_import)
        self.instances_page.instance_created.connect(self._on_instance_created)
        # round-243：实例图标/收藏是「就地改」，不新建实例也不切当前实例，
        # 首页的实例卡需要跟着换图标 → 单独一条轻量刷新通道。
        self.instances_page.instance_updated.connect(self._on_instance_updated)
        return self.instances_page

    def _on_instance_updated(self, inst_id: str) -> None:
        """实例字段就地改动后同步首页（约 15ms，不做全量重建）。

        round-261：通道原先只覆盖图标/收藏，且没有失效首页 90s 体检缓存。
        编辑器改 Java/内存、装删模组、下载完成、体检修复都走这里，先按 id
        失效缓存再刷首页，避免首页显示修前状态。
        """
        try:
            from .core import home_summary
            home_summary.invalidate(inst_id)
        except Exception:  # noqa: BLE001 - 缓存模块不可用不该阻断刷新
            pass
        try:
            self.home._refresh()
        except Exception:  # noqa: BLE001 - 首页还没构建/已销毁都不该阻断实例页
            pass

    # ia[mods]: 切换当前实例 | 模组页实例选择 | 重新读取该实例 mods 目录并刷新列表 | `src/pages_instances.py`
    # ia[mods]: 点模组行启停按钮 | 模组页列表行 | 重命名 .disabled 后缀并即时刷新状态 | `src/mod_list.py`
    # ia[mods]: 批量勾选后删除/启用 | 模组页批量操作条 | 确认后批量落盘并给出结果反馈 | `src/pages_instances.py`
    def _build_mods(self):
        self.mods_page = ModsPage(
            list_instances=lambda: self.inst_mgr.list(),
            get_current_instance=self.current_instance,
        )
        self.mods_page.mods_changed.connect(self._on_instance_updated)
        return self.mods_page

    def _build_store(self):
        self.store_page = StorePage(
            list_instances=lambda: self.inst_mgr.list(),
            get_current_instance=self.current_instance,
        )
        # round-236：版本库现已回到侧栏「游戏」分组；资源中心页头按钮保留作为便捷入口。
        self.store_page.open_versions_requested.connect(
            lambda: self._show_page("versions"))
        self.store_page.task_retry_requested.connect(self._on_task_retry)
        self.store_page.task_navigate_requested.connect(self._show_page)
        return self.store_page

    # ia[versions]: 选择游戏版本 | 版本库页版本列表 | 展示该版本可用加载器与推荐构建 | `src/pages_browse.py`
    # ia[versions]: 点「安装此版本」 | 版本库页安装按钮 | 页内创建实例并跳到实例页 | `src/pages_browse.py`
    # ia[versions]: 点「资源中心」返回 | 版本库页页头 | 切回资源中心列表并保留搜索词 | `src/pages_browse.py`
    def _build_versions(self):
        self.versions_page = VersionsPage()
        self.versions_page.instance_created.connect(self._on_instance_created)
        return self.versions_page

    # ia[lobby]: 输入大厅编号并回车 | 联机大厅页编号输入框 | 加入指定大厅 | `src/lobby_dialog.py`
    # ia[lobby]: 点「创建大厅」 | 联机大厅页主按钮 | 打开联机配置并生成大厅 | `src/lobby_dialog.py`
    # ia[lobby]: 查看加入帮助 | 联机大厅页说明卡 | 展示编号获取与联机前置说明 | `src/lobby.py`
    def _build_lobby(self):
        self.lobby_widget = QWidget()
        ll = QVBoxLayout(self.lobby_widget)
        ll.setContentsMargins(40, 32, 40, 32)
        ll.addStretch(1)
        _card = RoundedCard(radius=16)
        _card.setMinimumWidth(460)
        _card.setMaximumWidth(560)
        _cl = QVBoxLayout(_card)
        _cl.setContentsMargins(36, 30, 36, 30)
        _cl.setSpacing(12)
        _tile = QLabel()
        _tile.setPixmap(icon("lobby").pixmap(40, 40))
        _cl.addWidget(_tile)
        self._lobby_title = QLabel(t("lobby.title"))
        self._lobby_title.setProperty("cls", "title")
        _cl.addWidget(self._lobby_title)
        self._lobby_join_help = QLabel(t("lobby.join_help_page"))
        self._lobby_join_help.setProperty("cls", "sub")
        self._lobby_join_help.setWordWrap(True)
        _cl.addWidget(self._lobby_join_help)
        # round-117：帮助文案承诺「在下方输入大厅编号」，所以编号输入框必须
        # 就在这一页上——原先只有按钮，编号输入藏在后面对话框里，文案是骗人的。
        code_row = QHBoxLayout()
        code_row.setSpacing(8)
        self._lobby_code_input = QLineEdit()
        self._lobby_code_input.setPlaceholderText(t("lobby.join_code_ph"))
        self._lobby_code_input.setMinimumHeight(40)
        self._lobby_code_input.returnPressed.connect(self._join_lobby_code)
        code_row.addWidget(self._lobby_code_input, stretch=1)
        self._lobby_join = QPushButton(icon("login"), t("lobby.join"))
        self._lobby_join.setMinimumHeight(40)
        self._lobby_join.setMinimumWidth(116)
        self._lobby_join.clicked.connect(self._join_lobby_code)
        apply_feedback_to_button(self._lobby_join, press_scale=True, focus_ring=True)
        code_row.addWidget(self._lobby_join)
        _cl.addLayout(code_row)
        btn_row = QHBoxLayout()
        self._lobby_create = QPushButton(on_accent("add"), t("lobby.create"))
        self._lobby_create.setProperty("cls", "accent")
        self._lobby_create.setMinimumHeight(40)
        self._lobby_create.clicked.connect(self._open_lobby)
        apply_feedback_to_button(self._lobby_create, press_scale=True, focus_ring=True)
        btn_row.addWidget(self._lobby_create)
        btn_row.addStretch(1)
        _cl.addLayout(btn_row)
        self._lobby_create_help = QLabel(t("lobby.create_help"))
        self._lobby_create_help.setProperty("cls", "sub")
        self._lobby_create_help.setWordWrap(True)
        _cl.addWidget(self._lobby_create_help)
        ll.addWidget(_card, 0, Qt.AlignmentFlag.AlignHCenter)  # 卡片 maxWidth 560，须水平居中（原先默认靠左，右侧留白 600px）
        ll.addStretch(1)
        return self.lobby_widget

    def _build_settings(self):
        self.settings_page = SettingsPage()
        self.settings_page._window = self  # live-refresh hook
        self.settings_page.saved.connect(self._on_settings_saved)
        # round-259：设置页底部「取消」语义 = 丢弃改动并离开。旧实现直接走
        # _show_page → _maybe_save_settings 又弹一次三选一，用户若点「保存」
        # 就成了「点了取消反而保存」。这里显式 discard 后标记跳过询问。
        def _settings_cancelled():
            sp = self.settings_page
            if sp.is_dirty():
                sp.discard_changes()
            self._skip_settings_prompt = True
            try:
                self._show_page("home")
            finally:
                self._skip_settings_prompt = False
        self.settings_page.close_requested.connect(_settings_cancelled)
        # round-107：设置页内入口按钮 → 跳转到已从侧栏移除的页（音乐/成就/控制台）。
        self.settings_page.open_page.connect(self._show_page)
        return self.settings_page

    # ia[toolbox]: 点工具箱快捷入口 | 工具箱页工具卡 | 页内打开对应工具或跳到目标页 | `src/main_window.py`
    # ia[toolbox]: 打开诊断工具 | 工具箱页工具卡 | 生成诊断报告并展示可修复项 | `src/diagnostics.py`
    # ia[toolbox]: 打开 Java 管理 | 工具箱页工具卡 | 跳到设置页并定位 Java 分区 | `src/settings_dialog.py`
    def _build_toolbox(self):
        """round-79b：工具箱从“敬请期待”占位升级为真实快捷工具。"""
        self.toolbox_widget = QWidget()
        _tb = QVBoxLayout(self.toolbox_widget)
        _tb.setContentsMargins(40, 32, 40, 32)
        _tb.addStretch(1)
        _card = RoundedCard(radius=16)
        _card.setMaximumWidth(520)
        _cl = QVBoxLayout(_card)
        _cl.setContentsMargins(40, 34, 40, 34)
        _cl.setSpacing(12)
        _tile = QLabel()
        _tile.setPixmap(icon("tools").pixmap(40, 40))
        _tile.setAlignment(Qt.AlignCenter)
        _cl.addWidget(_tile)
        _t = QLabel(t("pcl2.toolbox_title"))
        _t.setProperty("cls", "title")
        _t.setAlignment(Qt.AlignCenter)
        _cl.addWidget(_t)
        _s = QLabel(t("pcl2.toolbox_help"))
        _s.setProperty("cls", "sub")
        _s.setWordWrap(True)
        _s.setAlignment(Qt.AlignCenter)
        _cl.addWidget(_s)
        # round-235：三件套原来只认「当前实例」，没设当前实例就只会提示
        # 「未选择」，而百宝箱里根本没有选实例的地方。这里放一个下拉，
        # 没有当前实例时默认选第一个，点地图/投影/材料就用它。
        _inst_row = QHBoxLayout()
        _inst_row.setSpacing(12)
        _inst_lbl = QLabel(t("toolbox.instance"))
        _inst_lbl.setProperty("cls", "sub")
        _inst_row.addWidget(_inst_lbl)
        self._toolbox_inst_combo = QComboBox()
        self._toolbox_inst_combo.setMinimumWidth(240)
        self._toolbox_inst_combo.setMinimumHeight(36)
        _inst_row.addWidget(self._toolbox_inst_combo, 1)
        _cl.addLayout(_inst_row)
        self._refresh_toolbox_instances()
        for ikey, kind, name_key, desc_key in [
            # round-232：存档地图 / 投影 / 材料清单原本只在实例右键菜单里，
            # 藏得太深。三件套对当前实例生效，入口与说明放在一起自解释。
            ("map", "map", "map.menu", "tool.map_tile_desc"),
            ("layers", "preview", "preview.title", "tool.preview_tile_desc"),
            ("export", "materials", "tool.materials",
             "tool.materials_tile_desc"),
            ("folder", "inst", "pcl2.toolbox_open_inst",
             "pcl2.toolbox_open_inst_desc"),
            ("console", "logs", "pcl2.toolbox_open_data",
             "pcl2.toolbox_open_data_desc"),
            ("delete", "cache", "pcl2.toolbox_clear_cache",
             "pcl2.toolbox_clear_cache_desc"),
        ]:
            # round-146：每个工具配一行说明，让入口自解释（
            # 让入口自解释（按钮左、说明右，窄窗自动换行）。
            _row = QHBoxLayout()
            _row.setSpacing(12)
            _b = QPushButton(icon(ikey), t(name_key))
            _b.setMinimumHeight(42)
            _b.setMinimumWidth(230)
            _b.setCursor(Qt.CursorShape.PointingHandCursor)
            _b.clicked.connect(lambda _=False, k=kind: self._toolbox_action(k))
            apply_feedback_to_button(_b, press_scale=True, focus_ring=True)
            _row.addWidget(_b)
            _d = QLabel(t(desc_key))
            _d.setProperty("cls", "sub")
            _d.setWordWrap(True)
            _row.addWidget(_d, 1)
            _cl.addLayout(_row)
        # round-236：卡片设了 maximumWidth=520 却没水平居中，1200+ 宽窗口下
        # 孤零零贴左边、右侧一大片空。用 AlignHCenter 让它水平居中（上下已有
        # addStretch 负责垂直居中）。
        _tb.addWidget(_card, alignment=Qt.AlignHCenter)
        _tb.addStretch(1)
        return self.toolbox_widget

    def _refresh_toolbox_instances(self):
        """填充百宝箱实例下拉：优先当前实例，否则默认第一个。"""
        combo = getattr(self, "_toolbox_inst_combo", None)
        if combo is None:
            return
        try:
            insts = self.inst_mgr.list()
        except Exception:  # noqa: BLE001 - 实例读失败就留空并禁用
            insts = []
        cur_id = ""
        try:
            cur = self.current_instance()
            cur_id = getattr(cur, "id", "") if cur is not None else ""
        except Exception:  # noqa: BLE001
            pass
        combo.blockSignals(True)
        combo.clear()
        for i, item in enumerate(insts):
            combo.addItem(getattr(item, "name", "") or t("home.no_inst_name"),
                          getattr(item, "id", ""))
            if cur_id and getattr(item, "id", "") == cur_id:
                combo.setCurrentIndex(i)
        if not cur_id and insts:
            combo.setCurrentIndex(0)
        combo.setEnabled(bool(insts))
        combo.blockSignals(False)

    def _toolbox_action(self, kind: str):
        """round-79b：工具箱快捷动作（打开目录 / 清理缓存）。"""
        import os as _os
        import shutil
        from .paths import get_data_dir
        d = get_data_dir()
        inst = None
        try:
            # round-235：三件套与「打开游戏目录」都按百宝箱下拉选的实例走，
            # 不再只有一个隐式的「当前实例」。
            combo = getattr(self, "_toolbox_inst_combo", None)
            if (combo is not None and combo.isEnabled() and combo.count()
                    and kind in ("map", "preview", "materials", "inst")):
                iid = combo.currentData()
                inst = self.inst_mgr.get(iid) if iid else None
            if inst is None:
                fn = self.get_current_instance
                if callable(fn):
                    inst = fn()
        except Exception:  # noqa: BLE001 - 取不到当前实例就退回数据目录
            inst = None
        try:
            if kind == "inst":
                target = getattr(inst, "mc_dir", "") or d
                if target and _os.path.isdir(target):
                    _os.startfile(target)
            elif kind == "logs":
                _os.startfile(d)
            elif kind == "cache":
                cache = _os.path.join(d, "cache")
                if _os.path.isdir(cache):
                    shutil.rmtree(cache, ignore_errors=True)
                from PySide6.QtWidgets import QMessageBox
                QMessageBox.information(
                    self, t("pcl2.toolbox_clear_cache"), t("pcl2.toolbox_cleared"))
            elif kind in ("map", "preview", "materials"):
                # round-232b：复用实例页的实现，避免两套逻辑分叉。
                page = getattr(self, "instances_page", None)
                if page is None:
                    # current_instance() 走 inst_mgr，不依赖实例页；但实例页是
                    # 懒构建的。直接从百宝箱进来时它还没建，旧实现把这种
                    # 情况误判成「没有实例」，只弹 toast —— 看起来点了没反应。
                    page = self._build_instances()
                if inst is None:
                    from .win_rounded import toast
                    toast(self, t("pcl2.toolbox_title"), t("tool.need_instance"))
                    return
                action = {
                    "map": page._open_map,
                    "preview": page._open_preview,
                    "materials": page._export_materials,
                }[kind]
                action(inst)
        except OSError:
            pass

    # ── round-167 功能扩展包（可删除页面）───────────────────────────────
    @staticmethod
    def _feature_label(pack) -> str:
        try:
            from .i18n import get_language
            if get_language().startswith("en") and pack.name_en:
                return pack.name_en
        except Exception:  # noqa: BLE001
            pass
        return pack.name

    def _feature_ctx(self):
        return features.FeatureContext(self, self.cfg)

    def _build_feature_page(self, pack):
        """构建扩展页面。入口坏掉时退回一个可读的错误占位，不崩启动器。"""
        page = features.load_page(pack, self._feature_ctx())
        if isinstance(page, QWidget):
            self._feature_objects[pack.id] = page
            return page
        self._feature_objects.pop(pack.id, None)
        if page is None:
            detail = features.last_error() or "create_page(ctx) 未返回页面对象"
        else:
            detail = "create_page(ctx) 必须返回 QWidget"
        return self._feature_error_page(pack, detail)

    def _feature_error_page(self, pack, detail: str):
        err = QWidget()
        el = QVBoxLayout(err)
        el.setContentsMargins(40, 32, 40, 32)
        el.addStretch(1)
        title = QLabel(t("features.load_failed", default="扩展加载失败"))
        title.setProperty("cls", "title")
        title.setAlignment(Qt.AlignCenter)
        el.addWidget(title)
        line = QLabel(f"{pack.id}: {detail}")
        line.setProperty("cls", "sub")
        line.setWordWrap(True)
        line.setAlignment(Qt.AlignCenter)
        el.addWidget(line)
        el.addStretch(1)
        return err

    def _register_feature_pack(self, pack):
        """启动期为已安装扩展分配栈索引（只登记，不建 widget）。"""
        idx = FEATURE_BASE_INDEX + len(self._feature_keys)
        self._feature_index[pack.id] = idx
        self._feature_keys[idx] = f"feature:{pack.id}"
        self._page_builders[idx] = lambda p=pack: self._build_feature_page(p)

    def _feature_nav_items(self) -> list:
        return [(self._feature_label(p), f"feature:{p.id}", p.icon)
                for p in getattr(self, "_feature_packs", [])]

    def _resolve_page_key(self, key: str) -> str:
        """旧别名（music/achievements/console）→ feature: key；包缺失回首页。"""
        if key.startswith("feature:"):
            if key.split(":", 1)[1] in self._feature_index:
                return key
            self.show_toast(t("toast.feature_missing"))
            return "home"
        alias = FEATURE_ALIASES.get(key)
        if alias:
            if alias in self._feature_index:
                return f"feature:{alias}"
            self.show_toast(t("toast.feature_missing"))
            return "home"
        return key

    def _page_key_of_index(self, idx: int) -> str:
        if idx in getattr(self, "_feature_keys", {}):
            return self._feature_keys[idx]
        for k, v in STACK_INDEX.items():
            if v == idx:
                return k
        return ""

    def _reload_feature_packs(self):
        """设置页安装/删除扩展后调用：重建导航与栈槽。

        删包时保留原栈槽（本次会话不缩栈），避免已有索引漂移；下次启动
        重新扫描后自然恢复紧凑编号。
        """
        try:
            packs = features.scan_installed()
        except Exception:  # noqa: BLE001
            return
        live = {p.id for p in packs}
        cur_key = self._page_key_of_index(self.stack.currentIndex())
        removed_current = False
        for fid in list(self._feature_index.keys()):
            if fid in live:
                continue
            idx = self._feature_index.pop(fid, None)
            self._feature_keys.pop(idx, None)
            self._feature_objects.pop(fid, None)
            self._page_builders.pop(idx, None)
            self._built.discard(idx)
            if cur_key == f"feature:{fid}":
                removed_current = True
        self._feature_packs = packs
        for pack in packs:
            if pack.id in self._feature_index:
                continue
            idx = max(list(self._feature_keys.keys()) + [FEATURE_BASE_INDEX - 1]) + 1
            self._feature_index[pack.id] = idx
            self._feature_keys[idx] = f"feature:{pack.id}"
            self._page_builders[idx] = lambda p=pack: self._build_feature_page(p)
            while self.stack.count() <= idx:
                _slot = self.stack.count()
                _ph = QWidget()
                # 新槽位也要登记占位，_ensure_page 才能原地替换而不是叠出空页
                self._placeholders[_slot] = _ph
                self.stack.addWidget(_ph)
        if self.nav_layout == "pcl2":
            self._pcl2_select_top(self._pcl2_active_top)
            if removed_current:
                self._switch_stack(0)
        else:
            self._populate_ac_nav()
            if removed_current:
                self._switch_stack(0)
            else:
                self.nav.setCurrentRow(self._nav_row(cur_key) if cur_key else 0)

    def _switch_stack(self, idx: int):
        """Switch the content stack.

        Uses a one-shot fade-in (round-49 重启动画). The fade installs a fresh
        QGraphicsOpacityEffect and removes it on finish, so—unlike the old
        persistent-effect version that orphaned a ghost "double page" when a
        modal dialog interrupted it—no translucent residue can persist. If the
        effect or config is disabled it falls back to an instant switch.
        """
        if idx < 0:
            return
        # round-233：先构建目标页再做边界校验。懒构建页首次进入前可能
        # 还没插进栈，先校验会把合法索引误判成越界。
        self._ensure_page(idx)
        if not 0 <= idx < self.stack.count():
            return
        cur = self.stack.currentIndex()
        if idx == cur:
            return
        # Intercept leaving the settings page with unsaved edits: ask the user
        # whether to save / discard / cancel (cancel = stay on settings).
        sp = getattr(self, "settings_page", None)
        if sp is not None and cur == self.stack.indexOf(sp):
            if not self._maybe_save_settings():
                return
        # round-233：_ensure_page 已提前到边界检查之前（见上方）。
        # round-243：页面切换**淡入**改为核心行为。
        # 原实现挂在「可选模块 page_transition」上，而模块默认不装 → 绝大多数
        # 玩家从没见过这个动画（看着像"根本没加"）。现在只由两件事压制：
        # 低配模式、无障碍的「减少动效」。
        # round-257：backdrop 自 round-144b 起挂 MainWindow（铺满整窗），
        # 切页不再触发它的 hideEvent —— round-61 的「离开首页暂停壁纸」语义
        # 因此失效：在版本库/设置页时视频仍逐帧解码 + 全屏缩放，和主线程
        # 的列表重建抢事件循环。这里显式按页面恢复该语义。
        # 只在首页播放；游戏运行由 backdrop._game_paused 守卫，不会误恢复。
        try:
            backdrop = getattr(self, "backdrop", None)
            if backdrop is not None and hasattr(backdrop, "_set_playing"):
                on_home = self._page_key_of_index(idx) == "home"
                # round-259：把「是否首页」记进壁纸自身，供游戏退出/窗口恢复时
                # 判定。否则 set_game_running(False) 会无条件把非首页壁纸唤醒。
                backdrop._page_active = on_home
                backdrop._set_playing(on_home)
        except Exception:  # noqa: BLE001 - 播放状态最坏只是多放一帧
            pass

        if slim.is_slim(self.cfg) or self.cfg.get("reduce_motion"):
            self.stack.setCurrentIndex(idx)
        else:
            fade_page_transition(self.stack, idx)

    # ── 外观切换的过渡（round-243）──────────────────────────────────
    def retheme(self, mode: str | None = None, accent: str | None = None,
                pack=_UNSET) -> None:
        """换主题 / 强调色 / 主题包，并做一次交叉淡出过渡。

        为什么需要它：``apply_qss()`` 本身只有 1~2ms，但 ``setStyleSheet()``
        会让**整窗每个控件重新 polish + 重绘**——实测首次 60~70ms（143 个控件），
        肉眼看到的就是"点一下，界面先僵一下，然后突然换色"。

        所以这里分三步，把"耗时"和"可见变化"错开：
          ① 立刻抓一张当前画面盖住窗口（约 11ms）→ 用户先得到"点到了"的反馈，
             而且屏幕上还是那张旧画面，一个字都没跳；
          ② 把重活推到下一 tick——60~70ms 的 repolish 藏在遮罩**后面**，
             用户看不见（屏幕上还是旧画面，静止的）；
          ③ 遮罩 170ms 淡出 → 这时新主题已经在底下铺好了，看到的是渐变。

        实测（``_probe_retheme_veil.py``）：retheme() 返回 10~13ms、
        样式在下一 tick 落地、淡出期间帧间隔与空闲基线持平（14~16ms）。

        ``pack`` 可传主题包 id（字符串）、包 dict（导入后直接就地上屏）
        或 ``None``（卸包回到内置主题）。不传 = 不动主题包。
        """
        veil = None if (slim.is_slim(self.cfg)
                        or self.cfg.get("reduce_motion")) else self._veil_snapshot()

        def _apply() -> None:
            try:
                self._retheme_apply(mode=mode, accent=accent, pack=pack)
            finally:
                if veil is not None:
                    self._veil_fade_out(veil)

        if veil is None:
            # 低配 / 减少动效：没有遮罩可藏，当场做完（以前也是这样）
            _apply()
        else:
            QTimer.singleShot(0, _apply)

    def _retheme_apply(self, mode: str | None = None, accent: str | None = None,
                       pack=_UNSET) -> None:
        """真正换肤的那一半（不含遮罩）。重活都在这里，调用方负责挡镜头。"""
        from .theme import (apply_qss, apply_theme_pack, find_theme_pack,
                            set_accent_color, set_theme_mode)
        if pack is not _UNSET:
            if isinstance(pack, dict):
                apply_theme_pack(pack)
            else:
                apply_theme_pack(find_theme_pack(pack) if pack else None)
        if mode:
            set_theme_mode(mode)
        if accent:
            set_accent_color(accent)
        # now=True：apply_qss() 平时是「下一个 tick 再贴」的合并写法。这里必须
        # 确认样式已经贴上去，遮罩才能开始撤——否则淡出完还会再闪一次，白做。
        apply_qss(now=True)
        home = getattr(self, "home", None)
        if home is not None:
            try:
                home._refresh_overlay_style()
            except Exception:  # noqa: BLE001 - 样式刷新失败不该阻断换肤
                pass
        # round-260 批次2：首页卡片边框/星标/按钮是构造期内联色，不吃全局
        # QSS。逐个 retheme 只改颜色，不重建布局。
        lay = getattr(self, "inst_grid_lay", None)
        if lay is not None:
            try:
                for i in range(lay.count()):
                    w = lay.itemAt(i).widget()
                    if isinstance(w, _InstanceCard):
                        w.retheme()
            except Exception:  # noqa: BLE001 - 卡片换肤失败不该阻断换肤
                pass
        # round-261：首页留意行的严重度圆点也是构造期内联色。
        attn_lay = getattr(home, "attention_lay", None) if home is not None else None
        if attn_lay is not None:
            try:
                for i in range(attn_lay.count()):
                    w = attn_lay.itemAt(i).widget()
                    if isinstance(w, _AttentionRow):
                        w.retheme()
            except Exception:  # noqa: BLE001
                pass

    def _veil_snapshot(self):
        """把当前窗口画成一张图盖在最上层（约 8ms），供交叉淡出用。"""
        try:
            pm = self.grab()
        except Exception:  # noqa: BLE001
            return None
        veil = QLabel(self)
        veil.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        veil.setScaledContents(True)   # 高分屏 dpr 取整差 1px 也不会露底
        veil.setPixmap(pm)
        veil.setGeometry(self.rect())
        veil.show()
        veil.raise_()
        # 先把「旧画面已就位」这件事推到屏幕上，再让调用方去换肤。
        veil.repaint()
        return veil

    def _veil_fade_out(self, veil, ms: int = 170) -> None:
        """遮罩淡出后自毁（一次性 effect，不留常驻图层）。"""
        from PySide6.QtCore import QEasingCurve, QPropertyAnimation
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        dur = int(motion_ms(ms))
        if dur <= 0:
            # 减少动效：渐变本身就是被禁的东西，遮罩直接撤掉（不要用
            # max(60, …) 兜底，那等于绕过无障碍开关自己造了个动效）。
            veil.hide()
            veil.deleteLater()
            return
        eff = QGraphicsOpacityEffect(veil)
        veil.setGraphicsEffect(eff)
        anim = QPropertyAnimation(eff, b"opacity", veil)
        anim.setDuration(dur)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)

        def _done():
            try:
                veil.setGraphicsEffect(None)
                veil.hide()
                veil.deleteLater()
            except RuntimeError:
                pass

        anim.finished.connect(_done)
        veil._fade_anim = anim      # 保引用：局部变量被回收会让动画瞬间结束
        anim.start()

    def _maybe_save_settings(self) -> bool:
        """Ask about unsaved settings. Returns True if we may proceed navigating
        away (changes saved or discarded), False if the user cancelled."""
        sp = getattr(self, "settings_page", None)
        if sp is None or not sp.is_dirty():
            return True
        if getattr(self, "_skip_settings_prompt", False):
            return True
        choice = sp.ask_save_dialog()
        if choice == "save":
            sp._save()
            return True
        if choice == "discard":
            sp.discard_changes()
            return True
        return False

    # ── round-244：整窗拖入整合包 ───────────────────────────────────────
    @staticmethod
    def _dropped_pack_paths(e) -> list[str]:
        out = []
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p and p.lower().endswith((".mrpack", ".zip")):
                out.append(p)
        return out

    def dragEnterEvent(self, e):
        if self._dropped_pack_paths(e):
            e.acceptProposedAction()
            return
        super().dragEnterEvent(e)

    def dropEvent(self, e):
        packs = self._dropped_pack_paths(e)
        if packs:
            e.acceptProposedAction()
            self._show_page("instances")
            page = getattr(self, "instances_page", None)
            if page is None:
                return
            for p in packs:
                page._import_pack_path(p)
            return
        super().dropEvent(e)

    def _show_page(self, key: str):
        """Programmatically switch the content stack to the given nav key."""
        # round-167：旧别名（music/achievements/console）先解析成 feature: key；
        # 包被玩家删除时回首页并提示，而不是落在空白页。
        key = self._resolve_page_key(key)
        if self.nav_layout == "pcl2":
            self._pcl2_goto(key)
            return
        # round-236：mods/versions 已恢复到侧栏「游戏」分组；music/achievements/console 仍为功能扩展包。
        rows = {k: r for r, k in self._nav_row_map.items()}
        if key in rows:
            row = rows[key]
            if self.nav.currentRow() == row:
                # round-120：从「版本库」等无导航行的子页面返回时，侧栏仍高亮
                # 父行（如首页）。setCurrentRow 到同一行不会再发 currentRowChanged
                # → 页面永远切不回去；此时必须直接切栈。
                idx = self._page_index_of_key(key)
                if idx is not None:
                    self._switch_stack(idx)
            else:
                self.nav.setCurrentRow(row)
            return
        idx = self._page_index_of_key(key)
        if idx is not None:
            self._switch_stack(idx)

    def _page_index_of_key(self, key: str) -> int | None:
        """nav key / feature: key → 栈索引；不存在返回 None（round-167）。"""
        if key.startswith("feature:"):
            return self._feature_index.get(key.split(":", 1)[1])
        return STACK_INDEX.get(key)

    def show_page(self, key: str) -> bool:
        """Public page switch (nav key → page).

        Used by the live-view control port so the tool never has to reach
        into private internals (``_switch_stack`` / ``_show_page``), which
        break the moment the window is refactored.  Returns False when the
        key names no page.
        """
        key = (key or "").strip()
        if not key:
            return False
        if (key not in STACK_INDEX and key not in FEATURE_ALIASES
                and not key.startswith("feature:")
                and key not in getattr(self, "_nav_row_map", {})):
            return False
        self._show_page(key)
        return True

    def _on_account_btn_clicked(self):
        """Top-bar account button: no account → straight to login; has account
        → pop the account menu (switch / skin / remove / add another)."""
        if self.current_account:
            self.account_menu.popup(
                self.account_btn.mapToGlobal(self.account_btn.rect().bottomLeft())
            )
        else:
            self._open_account()

    def _open_account(self):
        from .login_dialog import LoginDialog

        dlg = LoginDialog(self)
        dlg.exec()
        if dlg.account:
            self.current_account = dlg.account
            self.accounts_manager.set_current(dlg.account["id"])
            from .achievements import achievements as _ach
            _ach.unlock("first_login")
            self.account_btn.setText(dlg.account.get("name", t("topbar.login")))
            self._refresh_account_avatar()
            self._refresh_home_after_account()
            self.statusBar().showMessage(
                t("status.logged_in", name=dlg.account.get("name", ""))
            )
            # The real skin is fetched asynchronously inside LoginDialog;
            # refresh the avatar again once it lands.
            skin_w = getattr(dlg, "_skin_worker", None)
            if skin_w is not None:
                try:
                    skin_w.finished.connect(
                        lambda _r=None: self._after_login_skin()
                    )
                except Exception:
                    pass

    def _after_login_skin(self):
        """Repaint after the login-time skin fetch, and say so if it failed."""
        self._refresh_account_avatar()
        acc = self.current_account
        if (acc and acc.get("type") == "microsoft"
                and not skin_manager().active_path(acc["id"])):
            # Silent fallback to Steve is confusing — tell the player why and
            # where to retry (skin library has a manual refresh button now).
            self.statusBar().showMessage(t("status.skin_fetch_failed"), 10000)

    def _startup_skin_refresh(self):
        """Boot-time skin fetch for an already-signed-in premium account.

        round-125（启动时皮肤识别不到）：登录时 LoginDialog 会拉一次
        皮肤，但那是上一次会话的事。重启后 ``skins.json`` 里可能根本没有 active
        条目，首页只能退回默认 Steve，皮肤库也显示为空——用户会以为启动器认不出
        他的账号。这里只在「正版账号 + 本地无 active 皮肤」时后台补拉一次，
        已有缓存就不打扰 Mojang。
        """
        acc = self.current_account
        if not acc or acc.get("type") != "microsoft":
            return
        if not (acc.get("access_token") or "").strip():
            return
        if skin_manager().active_path(acc["id"]):
            return
        from .worker import Worker
        # P0（横向审计）：profile 的 UUID 在 "id"，不是 "uuid"。
        _ident = launch_identity(acc)
        w = Worker(skin_manager().fetch_account_skin,
                   _ident["username"], _ident["uuid"])
        self._startup_skin_worker = w  # 挂引用防 QThread 被回收
        w.finished.connect(
            lambda entry, aid=acc["id"]: self._after_startup_skin(entry, aid))
        w.error.connect(lambda _e: None)  # 网络失败不打扰用户
        w.start()

    def _after_startup_skin(self, entry, account_id: str):
        """Apply the boot-time fetched skin and repaint anything showing it."""
        if entry:
            try:
                skin_manager().set_active(account_id, entry["id"])
            except Exception:  # noqa: BLE001 - a bad write must not break the UI
                pass
        self._refresh_account_avatar()
        # The fetched skin must also land on the home showcase (round-126:
        # previously only the top-bar avatar was refreshed).
        try:
            self.home._refresh_character()
        except Exception:
            pass
        # A skin dialog may already be open (the user opened it before the fetch
        # landed, which is exactly how "皮肤库为空" was reported) — rebuild it.
        from .skin_dialog import SkinDialog
        for wdg in QApplication.topLevelWidgets():
            if isinstance(wdg, SkinDialog) and wdg.isVisible():
                try:
                    wdg._rebuild()
                    wdg._rebuild_capes()
                except Exception:  # noqa: BLE001
                    pass

    def _open_skin_library(self):
        """Open the skin library for the current (or none) account."""
        from .skin_dialog import SkinDialog
        dlg = SkinDialog(
            self,
            self.current_account["id"] if self.current_account else None,
        )
        dlg.exec()
        # round-260 批次2：弹窗内的删除/设当前已经即时通知过主窗，
        # 这里只在没通知过时补刷，避免模态路径重复刷头像和角色卡。
        if not getattr(dlg, "_parent_notified", False):
            self._refresh_account_avatar()
            try:
                self.home._refresh_character()
            except Exception:
                pass

    def _build_account_menu(self):
        """Populate the account dropdown with saved identities + add/remove."""
        menu = self.account_menu
        menu.clear()
        cur_id = (self.current_account or {}).get("id")
        for acc in self.accounts_manager.list():
            label = f"{acc.get('name', '?')}  ·  {type_label(acc.get('type', ''))}"
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(acc.get("id") == cur_id)
            aid = acc["id"]
            a.triggered.connect(lambda _checked=False, aid=aid: self._switch_account(aid))
        menu.addSeparator()
        add = menu.addAction(t("account.login_other"))
        add.triggered.connect(self._open_account)
        if self.current_account:
            rm = menu.addAction(t("account.remove_current"))
            rm.triggered.connect(self._remove_current_account)
        menu.addSeparator()
        skin_act = menu.addAction(icon("skin"), t("skin.manage"))
        skin_act.triggered.connect(self._open_skin_library)

    def _switch_account(self, account_id: str):
        acc = self.accounts_manager.get(account_id)
        if not acc:
            return
        self.accounts_manager.set_current(account_id)
        self.current_account = acc
        self.account_btn.setText(acc.get("name", t("topbar.login")))
        self._refresh_account_avatar()
        self._refresh_home_after_account()
        self.statusBar().showMessage(
            t("status.logged_in", name=acc.get("name", ""))
        )

    def _remove_current_account(self):
        if not self.current_account:
            return
        self.accounts_manager.remove(self.current_account["id"])
        self.current_account = self.accounts_manager.current()
        if self.current_account:
            self.account_btn.setText(self.current_account.get("name", t("topbar.login")))
            self._refresh_account_avatar()
        else:
            self.account_btn.setText(t("topbar.login"))
            self.account_btn.setIcon(icon("account"))
        self._refresh_home_after_account()
        self.statusBar().showMessage(t("account.remove_current"))

    def _refresh_home_after_account(self) -> None:
        """账号状态变了：首页「请先登录」留意行要立刻跟着变。"""
        try:
            self.home._refresh()
        except Exception:  # noqa: BLE001 - 首页未构建/已销毁时忽略
            pass

    def _refresh_account_avatar(self):
        """Update account button icon to show skin head (or default icon)."""
        acc = self.current_account
        path = skin_manager().active_path(acc["id"]) if acc else None
        if path and os.path.exists(path):
            self.account_btn.setIcon(render_head(path, 24))
        else:
            self.account_btn.setIcon(icon("account"))
        # Keep the home character card in sync with the account/skin change.
        try:
            self.home._refresh_character()
        except Exception:  # noqa: BLE001 - home may be mid-rebuild
            pass

    def _open_settings(self):
        """Open the embedded settings page (nav row triggers reload + switch)."""
        try:
            self._show_page("settings")
        except Exception:
            pass  # never let a broken settings page crash the nav

    def _select_settings_section(self, key: str) -> None:
        """Open settings and focus a section by its ``UserRole`` data key.

        round-153：首页「安装 Java」动作落到 Java 分区，而不是设置页顶部。
        """
        try:
            self._open_settings()
            lst = getattr(self, "_sec_list", None)
            if lst is None:
                return
            for i in range(lst.count()):
                if lst.item(i).data(Qt.UserRole) == key:
                    lst.setCurrentRow(i)
                    return
        except Exception:  # noqa: BLE001 - 定位失败停在设置页即可
            pass

    def _on_settings_saved(self):
        """Settings saved: language/theme may have changed → refresh all UI."""
        self.cfg = load_config()
        self.retranslate_ui()  # resets nav + stack to home
        self.home._refresh()
        # round-136：标题栏不随 retranslate_ui 重建 → 品牌自定义要手动刷新
        self._refresh_titlebar_brand()
        self._apply_window_icon()

    def retranslate_ui(self):
        """Reload all user-facing strings after a language change."""
        # Skip the expensive home rebuild when nothing actually changed —
        # startup calls retranslate_ui() unconditionally, and a full home
        # rebuild (~0.5s) is what made the welcome screen feel like it
        # "loads forever". First call still rebuilds (builds the page).
        try:
            from .i18n import get_language
            _now = get_language()
        except Exception:
            _now = None
        _lang = getattr(self, "_app_lang", None)
        if _lang == _now and getattr(self, "_home_built", False):
            return  # no language change → skip the expensive home rebuild
        self._app_lang = _now
        self._home_built = True

        # 1. Nav — layout-specific (the nav widget differs between AC / top-nav).
        if self.nav_layout == "pcl2":
            for k, b in self._pcl2_top_btns.items():
                b.setText(t(self._pcl2_top_labels[k]))
            # round-262 批次5b：不要再按 **顶栏 key**（launch/download/...）去查
            # STACK_INDEX（home/instances/...）。_pcl2_select_top 内部已经通过
            # _pcl2_apply_sub 切到当前子页；这行覆盖除 settings 外全部回退 0，
            # 切语言后会把「下载/联机」页错误打回首页（顶栏、侧栏、内容三者不一致）。
            self._pcl2_select_top(self._pcl2_active_top)
        else:
            # round-263：PCL2 分支已能切语言后停留在原页，AC 分支却在
            # _populate_ac_nav()（内部写死 setCurrentRow(0)）之后无条件
            # setCurrentIndex(0)，把正在编辑/下载/设置的页面打回首页。
            # 与 PCL2 同构：重建前记下当前页 key，重建后按 key 恢复 row 与栈。
            saved_key = self._nav_row_map.get(self.nav.currentRow())
            self.nav.blockSignals(True)
            self._populate_ac_nav()   # rebuilds groups + row map
            if saved_key:
                self.nav.setCurrentRow(self._nav_row(saved_key))
            self.nav.blockSignals(False)
            idx = self._page_index_of_key(saved_key) if saved_key else None
            self.stack.setCurrentIndex(idx if idx is not None else 0)

        # 2. Title bar
        self._refresh_win_icons()
        self.account_btn.setText(t("topbar.login"))
        if self.current_account:
            self.account_btn.setText(self.current_account.get("name", t("topbar.login")))

        # 3. Status bar
        self.statusBar().showMessage(t("status.ready"))

        # 4. Home page
        self.home.retranslate_ui()

        # 5. Other pages (titles and static labels)
        if hasattr(self, 'instances_page'):
            self.instances_page.retranslate_ui()
        if hasattr(self, 'mods_page'):
            self.mods_page.retranslate_ui()
        if hasattr(self, 'store_page'):
            self.store_page.retranslate_ui()
        if hasattr(self, 'versions_page'):
            self.versions_page.retranslate_ui()

        # 6. Lobby page (embedded, also needs refresh)
        if hasattr(self, '_lobby_title'):
            self._lobby_title.setText(t("lobby.title"))
            self._lobby_join_help.setText(t("lobby.join_help_page"))
            self._lobby_code_input.setPlaceholderText(t("lobby.join_code_ph"))
            self._lobby_join.setText(t("lobby.join"))
            self._lobby_create.setText(t("lobby.create"))
            self._lobby_create_help.setText(t("lobby.create_help"))

        # 7. round-167：已构建的功能扩展页（音乐/成就/控制台…）逐个重译；
        #    包被删除后对象不在字典里，自然跳过。
        for _fobj in getattr(self, "_feature_objects", {}).values():
            if hasattr(_fobj, "retranslate_ui"):
                try:
                    _fobj.retranslate_ui()
                except Exception:  # noqa: BLE001 - 单个扩展坏掉不拖垮全局
                    pass
        if hasattr(self, 'toolbox_widget') and hasattr(self.toolbox_widget, 'retranslate_ui'):
            self.toolbox_widget.retranslate_ui()
        if hasattr(self, 'settings_dialog') and self.settings_dialog is not None \
                and hasattr(self.settings_dialog, 'retranslate_ui'):
            try:
                self.settings_dialog.retranslate_ui()
            except Exception:
                pass

    def _open_server_favorites(self):
        """round-83 服务器收藏：浏览/增删改 + 一键直连（双击/按钮）。"""
        from .server_fav_dialog import ServerFavDialog
        dlg = ServerFavDialog(self, on_connect=self._direct_connect)
        dlg.exec()

    def _direct_connect(self, host: str, port: str = "") -> None:
        """用选中实例以 --server/--port 直连启动收藏服务器。

        实例选择优先级：实例页当前选中 > 最近启动/操作的实例 > 管理器当前实例；
        都没有则提示先创建一个实例（直连需要版本装载）。
        """
        try:
            inst = None
            if getattr(self, "instances_page", None) is not None:
                inst = self.instances_page.selected_instance()
            if inst is None:
                inst = getattr(self, "_last_inst", None)
            if inst is None:
                try:
                    from .instances import manager as _mgr
                    inst = _mgr.current()
                except Exception:  # noqa: BLE001
                    inst = None
            if inst is None:
                from .win_rounded import warn
                warn(self, t("server_fav.no_inst"), t("server_fav.no_inst_desc"))
                return
            self._show_page("instances")
            port = (port or "").strip()
            self._handle_play(inst, server=host.strip(), port=port or None)
        except Exception:  # noqa: BLE001 - 直连失败不能崩启动器
            pass

    def _join_lobby_code(self):
        """大厅页输入编号 → 打开大厅窗口并自动加入。

        编号从页面带进对话框，省掉「再点一次加入按钮」这一步；加入成功后
        对话框里能看到成员、编号与虚拟局域网状态。
        """
        code = ""
        try:
            code = self._lobby_code_input.text().strip()
        except Exception:  # noqa: BLE001 - 控件可能已被重建
            pass
        self._open_lobby(code=code)

    def _open_lobby(self, code: str = ""):
        from .lobby_dialog import LobbyDialog

        # round-216：改成非模态单窗口。以前是 exec()，玩家必须先关掉联机窗口
        # 才能点「启动游戏」，而关窗会停掉 EasyTier 节点 → 一启动就断线。
        prev = getattr(self, "_lobby_dlg", None)
        if prev is not None:
            try:
                if not prev.isHidden():
                    prev.raise_()
                    prev.activateWindow()
                    return
            except RuntimeError:   # 已被销毁
                self._lobby_dlg = None
        dlg = LobbyDialog(self, code=code)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.finished.connect(lambda *_: setattr(self, "_lobby_dlg", None))
        self._lobby_dlg = dlg
        dlg.show()

    def _open_diagnostics(self):
        from .diagnostics_dialog import DiagnosticsDialog

        DiagnosticsDialog(self).exec()

    def _confirm_java_before_launch(self, inst, settings) -> tuple[bool, str, bool]:
        """round-153 / round-163：启动前 Java 三选一确认。

        Returns ``(proceed, java_override, force)``：
          * 自动模式且没有实例级固定 Java → 不换，直接放行 ``(True, "", False)``；
          * 指定的 Java 兼容 / 找不到替代 / 版本未知 → 放行；
          * 实例或全局已开启「允许强制使用不兼容的 Java」→ 不弹框，
            直接 ``(True, 当前路径, True)``；
          * 指定的 Java 不兼容且有替代 → 弹三选一：本次改用替代 Java
            ``(True, alt, False)`` / 强行用不兼容的 Java ``(True, 当前路径, True)``
            / 取消 ``(False, "", False)``；
          * 指定的 Java 不兼容且无替代 → 弹确认：强行使用或取消（默认取消）。

        ``force=True`` 时 ``launch_instance(force_java=True)`` 只提示不再拦截。
        只影响这一次启动：不写实例/全局设置（与 Lumilio 的启动前确认一致）。
        """
        try:
            from .core.java import (find_version_json, is_java_compatible,
                                    required_java_major_for, scan_javas,
                                    select_java)
        except Exception:  # noqa: BLE001 - Java 模块不可用时不拦启动
            return True, "", False

        try:
            auto = bool(settings.get("java_auto", True))
            inst_path = (getattr(inst, "java_path", "") or "").strip()
            if auto and not inst_path:
                return True, "", False
            user_path = inst_path or (settings.get("java_path") or "").strip()
            if not user_path or not os.path.isfile(user_path):
                return True, "", False  # 无效路径交给 launch_instance 的既有报错

            version = getattr(inst, "version_id", "") or getattr(inst, "game_version", "")
            vjson = find_version_json(getattr(inst, "mc_dir", "") or "", version)
            need = required_java_major_for(
                getattr(inst, "game_version", ""),
                getattr(inst, "loader", "") or "", version_json=vjson)

            norm = os.path.normcase(os.path.normpath(user_path))
            major = 0
            for j in scan_javas(deep=False):
                if os.path.normcase(os.path.normpath(j.get("path") or "")) == norm:
                    major = int(j.get("major") or 0)
                    break
            if not major or is_java_compatible(need, major):
                return True, "", False

            # round-163：玩家/实例已开启强制 → 不弹框，直接授权本次强制启动。
            if bool(getattr(inst, "java_force", False)) \
                    or bool(settings.get("java_force_incompatible", False)):
                return True, user_path, True

            alt = select_java(getattr(inst, "game_version", ""),
                              java_auto=True, need_override=need)
            _has_alt = bool(alt) and \
                os.path.normcase(os.path.normpath(alt)) != norm
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(t("launch.java_confirm_title"))
            box.setText(t(
                "launch.java_confirm_msg2", need=need, major=major,
                default=("指定的 Java {major} 不适用于这个版本（需要 Java {need}）。\n"
                         "本次要改用兼容的 Java，还是仍用 Java {major}（可能启动失败）？"
                         if _has_alt else
                         "指定的 Java {major} 不适用于这个版本（需要 Java {need}），"
                         "且没找到可替代的 Java。\n仍要强制用 Java {major} 启动吗（可能失败）？")))
            if _has_alt:
                alt_major = 0
                alt_norm = os.path.normcase(os.path.normpath(alt))
                for j in scan_javas(deep=False):
                    if os.path.normcase(os.path.normpath(j.get("path") or "")) == alt_norm:
                        alt_major = int(j.get("major") or 0)
                        break
                display = alt_major or need
                use_btn = box.addButton(
                    t("launch.java_confirm_use", major=display),
                    QMessageBox.ButtonRole.AcceptRole)
                force_btn = box.addButton(
                    t("launch.java_force_btn", major=major,
                      default="仍然使用 Java {major}（不兼容）"),
                    QMessageBox.ButtonRole.DestructiveRole)
                box.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole)
                box.setDefaultButton(use_btn)
                box.exec()
                clicked = box.clickedButton()
                if clicked is use_btn:
                    return True, alt, False
                if clicked is force_btn:
                    return True, user_path, True
                return False, "", False

            # 没有替代 Java：只能「强行用不兼容」或取消，默认落在取消。
            force_btn = box.addButton(
                t("launch.java_force_btn", major=major,
                  default="仍然使用 Java {major}（不兼容）"),
                QMessageBox.ButtonRole.AcceptRole)
            cancel_btn = box.addButton(t("common.cancel"),
                                       QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(cancel_btn)
            box.exec()
            if box.clickedButton() is force_btn:
                return True, user_path, True
            return False, "", False
        except Exception:  # noqa: BLE001 - 确认失败绝不阻断启动
            return True, "", False

    def _resolve_missing_game_dir(self, inst, gdir: str) -> bool:
        """round-170：实例目录丢失时的三选一处置。

        返回 True = 目录可用了（已新建），继续启动；False = 用户放弃。
        「打开所在位置」只打开最近的现存上级目录，不阻塞、不改任何文件。
        """
        import sys
        import subprocess
        import html as _html
        from .win_rounded import ask, toast

        parent = os.path.dirname(gdir) or gdir
        while parent and not os.path.isdir(parent):
            _up = os.path.dirname(parent)
            if not _up or _up == parent:
                break
            parent = _up
        _new = t("launch.dir_new")
        _open = t("launch.dir_open")
        try:
            ans = ask(self, t("launch.dir_missing_title"),
                      t("launch.dir_missing_msg",
                        name=_html.escape(getattr(inst, "name", "") or ""),
                        path=_html.escape(gdir)),
                      buttons=(t("common.cancel"), _open, _new),
                      icon="warning")
        except Exception:  # noqa: BLE001 - 弹窗不可用就当用户取消
            return False
        if ans == _new:
            try:
                os.makedirs(gdir, exist_ok=True)
            except OSError as e:
                try:
                    toast(self, t("launch.dir_new_failed_title"),
                          t("launch.dir_new_failed", err=e), duration=5000)
                except Exception:  # noqa: BLE001
                    pass
                return False
            try:
                toast(self, t("launch.dir_missing_title"),
                      t("launch.dir_created", path=gdir))
            except Exception:  # noqa: BLE001
                pass
            return os.path.isdir(gdir)
        if ans == _open:
            try:
                if sys.platform == "win32":
                    os.startfile(parent)  # noqa: S606 - 本地目录，无外部输入
                else:
                    subprocess.Popen(["xdg-open", parent])
            except Exception:  # noqa: BLE001 - 打不开就静默放弃
                pass
        return False

    # -------------------------------------------------------------------------- #
    # round-174: Pre-launch health check interception
    # -------------------------------------------------------------------------- #
    def _confirm_health_before_launch(self, inst, settings) -> tuple[bool, bool]:
        """启动前实例体检确认。

        Returns ``(proceed, applied_fixes)``:
          * No fixable issues (critical/warning with safe fix) → (True, False)
          * Fixable issues found → shows dialog with "Fix and launch" / "Launch anyway" / "Cancel"
            - "Fix and launch": applies all safe fixes, saves instance, returns (True, True)
            - "Launch anyway": proceeds without fixes, returns (True, False)
            - "Cancel": returns (False, False)
          * Any error during check → (True, False) to never block launch on check failure

        Only checks for CRITICAL and WARNING findings with safe fixes (FIX_SAFE).
        INFO findings are not blocking. Install-type fixes (mode=="install") are not
        auto-applied here — they require network and user consent via the full HealthDialog.
        """
        try:
            from .core import instance_health
        except Exception:  # noqa: BLE001 - health module unavailable
            return True, False

        try:
            result = instance_health.scan_health(inst, settings)
        except Exception:  # noqa: BLE001 - scan failed, don't block
            return True, False

        findings = result.get("findings") or []
        if not findings:
            return True, False

        # Collect only safe-fixable CRITICAL/WARNING findings
        fixable_critical = []
        fixable_warning = []
        for f in findings:
            fx = getattr(f, "fix", None)
            if not isinstance(fx, dict):
                continue
            if fx.get("safety", instance_health.FIX_SAFE) != instance_health.FIX_SAFE:
                continue
            if fx.get("mode") == "install":
                continue  # network installs need full HealthDialog
            if f.severity == instance_health.SEV_CRITICAL:
                fixable_critical.append(f)
            elif f.severity == instance_health.SEV_WARNING:
                fixable_warning.append(f)

        n_critical = len(fixable_critical)
        n_warning = len(fixable_warning)
        n_fixable = n_critical + n_warning

        if n_fixable == 0:
            return True, False  # nothing to auto-fix, proceed

        # Show confirmation dialog
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(t("launch.health_confirm_title"))
        box.setText(t(
            "launch.health_confirm_msg",
            name=getattr(inst, "name", "") or "?",
            critical=n_critical,
            warning=n_warning,
            info=result.get("info", 0),
            fixable=n_fixable,
        ))
        fix_btn = box.addButton(
            t("launch.health_confirm_fix"),
            QMessageBox.ButtonRole.AcceptRole)
        anyway_btn = box.addButton(
            t("launch.health_confirm_anyway"),
            QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton(
            t("common.cancel"),
            QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(fix_btn)
        box.exec()

        clicked = box.clickedButton()
        if clicked is cancel_btn:
            return False, False
        if clicked is anyway_btn:
            return True, False

        # Fix and launch: apply all safe fixes — collect labels for feedback
        applied = 0
        applied_labels: list[str] = []
        failed_labels: list[str] = []
        for f in fixable_critical + fixable_warning:
            fx = getattr(f, "fix", None)
            if not isinstance(fx, dict):
                continue
            if fx.get("safety", instance_health.FIX_SAFE) != instance_health.FIX_SAFE:
                continue
            # Localize the fix label (same logic as HealthPanel._build_card)
            try:
                label = t(fx.get("label") or "health.fix",
                          **(fx.get("label_kwargs") or {}))
                if "{" in label:  # placeholder not resolved → fallback
                    label = t("health.fix")
            except Exception:  # noqa: BLE001
                label = t("health.fix")
            try:
                if instance_health.apply_fix(inst, fx):
                    applied += 1
                    applied_labels.append(label)
                else:
                    failed_labels.append(label + "（无变化）")
            except Exception as exc:  # noqa: BLE001
                failed_labels.append(f"{label}（{exc}）")
        if applied > 0 and self.inst_mgr is not None:
            try:
                self.inst_mgr.save(inst)
            except Exception:  # noqa: BLE001
                pass
        # Show detailed toast + statusBar
        try:
            from .win_rounded import toast
            if applied_labels or failed_labels:
                lines = [t("launch.health_fixed_toast", n=applied)]
                if applied_labels:
                    lines.append("✅ " + "、".join(applied_labels))
                if failed_labels:
                    lines.append("⚠️ " + "、".join(failed_labels))
                detail = "\n".join(lines)
                toast(self, detail, duration=4000)
                self.statusBar().showMessage(detail, 8000)
            else:
                toast(self, t("launch.health_fixed_toast", n=0), duration=2500)
        except Exception:  # noqa: BLE001
            pass
        return True, applied > 0

    def _handle_play(self, inst: Instance, *, server: str | None = None,
                     port: str | None = None, quick_play: str = ""):
        self._last_inst = inst  # round-46：记住实例，Java 选完可重试
        if self._play_worker is not None and self._play_worker.isRunning():
            # round-168：刚点过「取消启动」→ 说明还在收尾，别让玩家以为没反应。
            if self._play_stopping:
                self.statusBar().showMessage(t("status.launch_cancelling"), 5000)
            return
        # round-81 多实例并行：同一实例已在运行 → 提示不重复启动
        # （双开同一实例会争抢存档/资源，同款护栏；不同实例可并行）
        if getattr(inst, "id", "") in getattr(self, "_game_procs", {}):
            self.statusBar().showMessage(t("status.instance_running", name=inst.name))
            return
        # round-146：该实例后台下载没结束 → 直接拒绝启动（不再给「取消下载
        # 并启动」的逃生口）。下载中不同时拉起游戏，避免
        # 同一目录双写；启动入口在首页 / 实例页都会经过这里。
        _dl = getattr(self, "_dl_workers", {}).get(getattr(inst, "id", ""))
        if _dl is not None and _dl.isRunning():
            pct = self._dl_pct.get(getattr(inst, "id", ""), 0)
            self.statusBar().showMessage(
                t("status.download_blocked_launch", name=inst.name), 6000)
            from .win_rounded import toast
            toast(self, t("launch.dl_busy_toast",
                          default="「{name}」仍在下载（{pct}%），完成后再启动。",
                          name=inst.name, pct=pct))
            return
        account = self.current_account or OFFLINE_ACCOUNT
        settings = load_config()
        # round-116 P0-1 低内存警告：实例覆盖内存优先，超「可提交内存余量」时警告。
        # 判据用 commit headroom（CommitLimit - CommitTotal），不用「当前可用物理
        # 内存」——堆是虚拟预留+按需提交，别的程序占着物理内存不代表提交不了。
        ram = int(getattr(inst, "ram_mb", 0) or 0) or int(settings.get("ram_mb", 4096) or 0)
        headroom = _commit_headroom_mb()
        if ram > 0 and headroom is not None and ram > headroom:
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(t("launch.low_mem_title"))
            box.setText(t("launch.low_mem_msg", ram=ram, avail=headroom))
            dont = box.addButton(t("launch.low_mem_continue"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole)
            # 默认按钮必须落在「仍然启动」：误报时用户按回车 = 直接启动。
            # （buttons() 顺序为插入序，[−1] 是「取消」——旧代码在这里取反了。）
            box.setDefaultButton(dont)
            box.exec()
            if box.clickedButton() is not dont:
                return
        # round-116 P0-2 磁盘空间预检：剩余空间不足时弹警告。
        # 判据是固定的最小可用空间常量，不再由内存大小推导（内存与磁盘需求
        # 没有因果关系）。世界存档/日志/Mod 缓存都要写盘，空间不足会让游戏
        # 静默损坏存档。
        _free_mb = None
        _gdir = ""
        try:
            from .launch import resolve_game_dir
            _gdir = resolve_game_dir(inst, settings)
        except Exception:  # noqa: BLE001 - 路径解析失败就跳过磁盘检查
            _gdir = ""
        # round-170：目录丢失处置向导——不再只报错，给「新建空目录 / 打开
        # 所在位置 / 取消」三条出路（对齐 LumilioCL 的目录修复体验）。
        if _gdir and not os.path.isdir(_gdir):
            if not self._resolve_missing_game_dir(inst, _gdir):
                return
        if _gdir:
            try:
                import shutil
                _du = shutil.disk_usage(_gdir)
                _free_mb = _du.free // (1024 * 1024)
            except Exception:  # noqa: BLE001 - 取不到空间就跳过（宁可漏报不误报）
                _free_mb = None
        if _free_mb is not None and _free_mb < MIN_FREE_DISK_MB:
            from PySide6.QtWidgets import QMessageBox
            _box = QMessageBox(self)
            _box.setIcon(QMessageBox.Icon.Warning)
            _box.setWindowTitle(t("launch.low_disk_title"))
            _box.setText(t("launch.low_disk_msg",
                            need=MIN_FREE_DISK_MB, path=_gdir, free=_free_mb))
            _continue = _box.addButton(
                t("launch.low_disk_continue"), QMessageBox.ButtonRole.AcceptRole)
            _box.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole)
            _box.setDefaultButton(_continue)
            _box.exec()
            if _box.clickedButton() is not _continue:
                return
        # round-174 启动前体检拦截：发现可修复的严重/注意项时先确认。
        _health_ok, _health_fixed = self._confirm_health_before_launch(inst, settings)
        if not _health_ok:
            return
        # round-153 启动前 Java 确认：会更换玩家指定的 Java 时先问一次，
        # 同意则本次直接用替代路径（只影响这一次，不改设置）。
        # round-163：三选一 —— 改用兼容 Java / 强制用不兼容 Java / 取消。
        _java_ok, _java_override, _force_java = self._confirm_java_before_launch(inst, settings)
        if not _java_ok:
            return
        # 记住最近一次启动（首页「继续哪个」依据），并记录会话开始。
        try:
            import time as _time
            inst.last_played = _time.time()
            if self.inst_mgr is not None:
                self.inst_mgr.save(inst)
        except Exception:  # noqa: BLE001 - 记录失败不影响启动
            pass
        try:
            from .core import last_session
            last_session.record(getattr(inst, "id", ""), "starting")
        except Exception:  # noqa: BLE001
            pass
        log_dir = get_data_dir()
        # round-71 借鉴主流实现：保存本次登录 token，console 展示打码用。
        # P0（横向审计）：token 实际存在 profile 的 "access_token" 键。
        self._game_token = launch_identity(account)["token"]

        # signature launch chime when starting the game
        try:
            from .core.sound import play_launch_sound
            play_launch_sound("game", slim.effective(settings))
        except Exception:
            pass
        self._progress.setVisible(True)
        self._progress.setMaximum(0)
        self.statusBar().showMessage(t("status.play_request", ver=inst.name))

        # round-52 启动进度对话框（对齐主流的启动检查步骤面板）：
        # 隐藏只收起点窗口，启动仍由后台 worker 继续（状态栏进度兜底）。
        from .launch_dialog import LaunchProgressDialog
        # round-151：记住本次启动是从哪一页发起的（点状态栏召回时切回去）。
        self._task_page_key = self._current_page_key()
        # round-154：启动也是任务中心的一条记录（失败原因进历史）
        try:
            from .core.task_center import get_task_center
            _task = get_task_center().start(
                "launch", inst.name or "Minecraft",
                target_page=self._task_page_key or "home")
            self._launch_task_id = _task.id
        except Exception:  # noqa: BLE001 - 任务记录失败不阻断启动
            pass
        self._launch_dlg = LaunchProgressDialog(inst, parent=self)
        # round-168：面板底部「取消启动」→ 主窗口确认后中断准备阶段。
        self._launch_dlg.cancel_requested.connect(
            lambda: self._cancel_launch(inst))
        self._launch_dlg.show()

        self._play_worker = ProgressWorker(
            launch_instance, inst, account, settings, log_dir=log_dir,
            server_override=server, port_override=port,
            java_override=_java_override, force_java=_force_java,
            # round-267：存档页「进入世界」只给本次启动挂 Quick Play 参数。
            extra_game_args=(quick_play_args(quick_play) if quick_play else None),
        )
        # round-177：同上，启动 worker 也走归属槽，取消/失败后不再抢状态栏。
        self._bind_status_worker(self._play_worker)
        self._play_worker.status.connect(self._on_launch_status)
        self._play_worker.step.connect(self._launch_dlg.set_step)
        self._play_worker.status.connect(self._launch_dlg.set_status_text)
        self._play_worker.speed.connect(self._launch_dlg.set_speed)
        self._play_worker.progress.connect(self._on_launch_progress)
        self._play_worker.progress.connect(self._launch_dlg.set_progress)
        # launch_instance 返回 (proc, log_path, degraded)；round-34 把 proc 交给进程跟踪
        self._play_worker.finished.connect(
            lambda _res: self._on_launch_done(
                inst,
                _res[0] if isinstance(_res, (tuple, list)) and _res else None,
                _res[1] if isinstance(_res, (tuple, list)) and len(_res) > 1 else None,
                _res[2] if isinstance(_res, (tuple, list)) and len(_res) > 2 else ""))
        self._play_worker.error.connect(self._on_launch_error)
        # round-168：取消后 worker 仍可能已 spawn 游戏进程 → 交给强杀兜底。
        _pw = self._play_worker
        _pw.cancelled.connect(
            lambda res, ww=_pw: self._on_launch_cancelled(inst, res, ww))
        self._play_stopping = False
        self._play_worker.start()

    def _on_launch_status(self, text: str) -> None:
        """round-155：启动/安装阶段文本 + 来源链写进任务记录与对话框。"""
        try:
            from .core.task_center import get_task_center
            if self._launch_task_id:
                get_task_center().update(self._launch_task_id, stage=text)
        except Exception:  # noqa: BLE001
            pass
        self._push_sources(self._launch_task_id,
                           getattr(self, "_play_worker", None),
                           getattr(self, "_launch_dlg", None))

    def _on_launch_progress(self, value: int, maximum: int) -> None:
        """round-154：启动进度写入任务记录。"""
        try:
            from .core.task_center import get_task_center
            if self._launch_task_id:
                get_task_center().update(self._launch_task_id,
                                         completed=max(0, value),
                                         total=max(0, maximum))
        except Exception:  # noqa: BLE001
            pass

    def _on_launch_done(self, inst: Instance, _proc=None, _log_path=None, degraded=""):
        self._unbind_status_worker(getattr(self, "_play_worker", None))
        self._progress.setVisible(False)
        self._set_speed("")
        # round-155：启动成功前把来源链一并落进任务记录。
        self._push_sources(self._launch_task_id,
                           getattr(self, "_play_worker", None),
                           getattr(self, "_launch_dlg", None))
        _done_text = (t("status.launched_degraded", name=inst.name)
                      if degraded else t("status.launched", name=inst.name))
        try:
            from .core.task_center import get_task_center
            if self._launch_task_id:
                get_task_center().finish(self._launch_task_id, _done_text)
                self._launch_task_id = ""
        except Exception:  # noqa: BLE001
            pass
        try:
            from .core import last_session
            # round-262 批次5b：补库未补齐仍宽容启动时，进程起来但很可能
            # 缺库秒退；旧实现一律 record("ok")，下次诊断把「秒退」误判成
            # 健康实例。记成 degraded + 原因，UI 文案同时提示可点「补全文件」。
            # P1 复扫修复：last_session 契约要求 reason 是**本地化的人读文案**，
            # 旧实现直接 str(degraded) 把机器枚举塞进去，首页即便读了也显示
            # "missing_libs" 给玩家；未知值留兜底，不为难翻译。
            _degraded_reason = ""
            if degraded:
                _reason_key = {
                    "missing_libs": "status.degraded.missing_libs",
                    "repair_failed": "status.degraded.repair_failed",
                }.get(str(degraded), "status.degraded.generic")
                _degraded_reason = t(_reason_key)
            last_session.record(getattr(inst, "id", ""),
                                "degraded" if degraded else "ok",
                                _degraded_reason)
        except Exception:  # noqa: BLE001 - 会话记录失败不影响 UI
            pass
        self.statusBar().showMessage(_done_text)
        self.home.play_btn.setEnabled(True)
        # round-242：按用户最终选择分流——
        #   默认：进度框点亮「启动游戏✔」→ 停留 900ms → 自动关闭（回到原行为）；
        #   开发者模式：进度框切成「游戏运行中·实时日志」窗，不自动关，
        #              启动器最小化到托盘后可从托盘唤出看 mod 加载进度。
        _dlg = getattr(self, "_launch_dlg", None)
        _dev = bool(self.cfg.get("dev_mode", False))
        if _dlg is not None:
            if _dev:
                try:
                    _dlg.mark_launched(_log_path or "")
                    try:
                        _dlg.open_console_requested.connect(
                            lambda: self._show_page("console"))
                    except Exception:
                        pass
                except Exception:  # noqa: BLE001
                    try:
                        _dlg.close()
                    except RuntimeError:
                        pass
                # 保留引用供托盘唤出 / 游戏退出收尾
            else:
                try:
                    _dlg.mark_launched()      # 只点亮步骤，不切日志
                    QTimer.singleShot(900, _dlg.close)
                except Exception:  # noqa: BLE001
                    try:
                        _dlg.close()
                    except RuntimeError:
                        pass
                self._launch_dlg = None

        # round-34：游戏进程生命周期——保存 proc 引用并轮询退出状态
        self._track_game_process(_proc, inst.name, _log_path, inst)

    def _cancel_launch(self, inst, *, confirmed: bool = False,
                       silent: bool = False) -> bool:
        """round-168：取消启动准备阶段（协作式中断安装/修复）。

        已确认取消后不会弹「启动失败」错误框；若 worker 已 spawn 游戏进程，
        由 :meth:`_on_launch_cancelled` 强杀，绝不留孤儿进程。
        """
        w = getattr(self, "_play_worker", None)
        try:
            running = bool(w is not None and w.isRunning())
        except RuntimeError:  # C++ 对象已删除
            running = False
        if not running:
            return False
        name = getattr(inst, "name", "") or "Minecraft"
        if not confirmed:
            try:
                from .win_rounded import ask
                _yes = t("launch.cancel_launch")
                ans = ask(self, t("launch.cancel_launch_title"),
                          t("launch.cancel_launch_msg", name=name),
                          buttons=(t("common.cancel"), _yes))
            except Exception:  # noqa: BLE001 - 确认框不可用就不取消
                return False
            if ans != _yes:
                return False
        self._play_stopping = True
        try:
            w.abort()
            w.requestInterruption()
        except Exception:  # noqa: BLE001
            pass
        try:
            from .core.task_center import get_task_center
            if self._launch_task_id:
                get_task_center().cancel(self._launch_task_id,
                                         t("launch.cancelled"))
                self._launch_task_id = ""
        except Exception:  # noqa: BLE001
            pass
        try:
            self._progress.setVisible(False)
            self._set_speed("")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.home.play_btn.setEnabled(True)
        except Exception:  # noqa: BLE001
            pass
        if not silent:
            try:
                self.statusBar().showMessage(
                    t("status.launch_cancelled", name=name), 6000)
            except Exception:  # noqa: BLE001
                pass
        dlg = getattr(self, "_launch_dlg", None)
        if dlg is not None:
            try:
                dlg.mark_cancelled(t("launch.cancelled"))
                QTimer.singleShot(1200, dlg.close)
            except Exception:  # noqa: BLE001
                pass
            self._launch_dlg = None
        # 兜底：cancelled 信号可能因异常路径不发出 → 轮询线程退出后复位状态。
        QTimer.singleShot(300, lambda ww=w: self._poll_play_stopping(ww))
        return True

    def _poll_play_stopping(self, worker, tries: int = 0) -> None:
        """round-168：轮询取消收尾的启动 worker（最多约 18 秒）。"""
        if not getattr(self, "_play_stopping", False):
            return
        if getattr(self, "_play_worker", None) is not worker:
            self._play_stopping = False
            return
        try:
            running = bool(worker.isRunning())
        except RuntimeError:  # C++ 对象已删除
            running = False
        if not running or tries >= 60:
            self._on_launch_cancelled(
                getattr(self, "_last_inst", None), None, worker)
            return
        QTimer.singleShot(
            300, lambda: self._poll_play_stopping(worker, tries + 1))

    def _on_launch_cancelled(self, inst, res, worker=None) -> None:
        """round-168：取消后的收尾；取消竞态下已 spawn 的游戏进程必须强杀。"""
        if worker is not None and getattr(self, "_play_worker", None) is not worker:
            return  # 已开始新的启动任务 → 旧 worker 的收尾不碰当前状态
        self._play_stopping = False
        self._unbind_status_worker(getattr(self, "_play_worker", None))
        self._play_worker = None
        proc = None
        if isinstance(res, (tuple, list)) and res:
            proc = res[0]
        if proc is not None:
            # round-206：与首页「结束游戏」共用批量强杀入口，不再另写一份
            # 串行 taskkill，也不再把失败静默吞掉。
            from .core.proc_kill import terminate_all
            killed = terminate_all([proc])
            try:
                if killed.get("failed"):
                    detail = "；".join(
                        str(x) for x in (killed.get("errors") or []))[:160]
                    self.statusBar().showMessage(
                        t("status.game_kill_partial", detail=detail), 8000)
                else:
                    self.statusBar().showMessage(
                        t("status.launch_cancelled",
                          name=getattr(inst, "name", "") or "Minecraft"), 6000)
            except Exception:  # noqa: BLE001
                pass
        dlg = getattr(self, "_launch_dlg", None)
        if dlg is not None:
            try:
                dlg.close()
            except Exception:  # noqa: BLE001
                pass
            self._launch_dlg = None
        try:
            from .core.task_center import get_task_center
            if self._launch_task_id:
                get_task_center().cancel(self._launch_task_id,
                                         t("launch.cancelled"))
                self._launch_task_id = ""
        except Exception:  # noqa: BLE001
            pass

    def _track_game_process(self, proc, name: str, log_path: str | None = None, instance=None):
        """注册游戏进程（round-81 多实例并行）。

        ``_game_procs[inst_id]`` 按实例登记每个运行中游戏；``_game_proc`` 等
        成员保留「最近启动」引用，供控制台页绑定 / 崩溃诊断读取。轮询共用
        一个 2s 定时器，退出时逐条从 dict 移除。

        ``instance`` 可选：round-55 用于解析实例级「退出后命令」（空回退全局）。
        """
        # 同实例已有进程在跑（竞态兜底，正常路径在 _handle_play 已拦）→ 忽略
        if instance is not None:
            _iid = getattr(instance, "id", "") or "_unknown"
            if _iid in getattr(self, "_game_procs", {}):
                return
        else:
            _iid = "_unknown"
        exit_cmd = ""
        cwd = ""
        if instance is not None:
            try:
                from .settings_dialog import load_config
                _cfg = load_config()
                exit_cmd = (
                    (getattr(instance, "exit_cmd", "") or "").strip()
                    or _cfg.get("exit_cmd", ""))
                # round-57：退出命令工作目录跟随游戏真实数据目录（版本隔离感知）
                try:
                    from .launch import resolve_game_dir
                    cwd = resolve_game_dir(instance, _cfg)
                except Exception:  # noqa: BLE001 - 解析失败退回实例根目录
                    cwd = getattr(instance, "mc_dir", "")
            except Exception:  # noqa: BLE001 - 读配置失败则无退出钩子
                pass
        # 登记多实例表 + 保留「最近启动」引用（console / 崩溃诊断用）
        self._game_procs[_iid] = {
            "proc": proc, "name": name, "log_path": log_path or "",
            "exit_cmd": exit_cmd, "cwd": cwd,
        }
        if proc is not None:
            self._game_proc = proc
            self._game_name = name
            self._game_log_path = log_path or ""
            self._game_exit_cmd = exit_cmd
            self._game_cwd = cwd
        # 控制台页（若已构建）绑定最近一次运行的日志，实时显示输出
        _cp = getattr(self, "console_page", None)
        if _cp is not None and proc is not None:
            try:
                _cp.set_game(log_path, name, getattr(self, "_game_token", ""))
            except Exception:
                pass
        if not self._game_poll_timer:
            self._game_poll_timer = QTimer(self)
            self._game_poll_timer.setInterval(2000)
            self._game_poll_timer.timeout.connect(self._poll_game)
        if not self._game_poll_timer.isActive():
            self._game_poll_timer.start()
        # round-37 轴心3：游戏运行中显示「结束游戏」按钮
        self._set_game_running_ui(True)
        # round-50 退出释放资源：启动后游戏进程稳定存活则自动关闭启动器
        if proc is not None:
            self._maybe_auto_close_launcher(name)

    def _maybe_auto_close_launcher(self, name: str) -> None:
        """启动后自动隐藏窗口（历史键名 ``close_after_launch``，语义已改）。

        2026-11-06 修订：原实现真 `close()` → `QApplication.quit()`，把
        ``_game_poll_timer``（``QTimer(self)``）连同主窗口一起销毁，于是
        ``explain_exit()`` 退出码分类、崩溃弹窗、``last_session`` 崩溃记录、
        退出后命令、控制台结束标记、托盘「结束全部游戏」全部失效，玩家退出
        游戏后也找不到启动器。round-57 曾为「退出后命令」单独加过常驻守卫，
        正是这个缺陷的局部补丁。

        现在改为：游戏稳定存活后隐藏到系统托盘（无托盘则最小化到任务栏），
        **进程常驻**；游戏退出时由 ``_poll_game`` 自动恢复窗口。想真正释放
        内存可从托盘右键「退出启动器」。配置 ``close_after_launch=False``
        时连窗口也不隐藏。
        """
        try:
            from .settings_dialog import load_config
            if not load_config().get("close_after_launch", True):
                return
            delay = max(1, int(load_config().get("close_after_launch_delay", 5)))
            from PySide6.QtCore import QTimer
            QTimer.singleShot(
                delay * 1000,
                lambda: self._auto_close_if_game_running(name),
            )
        except Exception:  # noqa: BLE001 - 自动隐藏失败绝不能崩启动器
            pass

    def _auto_close_if_game_running(self, name: str) -> None:
        """回调：游戏仍在跑 → 藏进托盘（绝不 quit），保留全部退出检测链路。"""
        try:
            if not getattr(self, "_game_procs", None):
                return
            self.statusBar().showMessage(
                t("status.auto_minimize", name=name), 6000)
            self._auto_hidden_for_game = True
            if getattr(self, "_tray", None) is not None:
                self.hide()
                self._tray_notify_hide()
            else:
                # 无系统托盘可用时退化为任务栏最小化：同样不退出进程。
                self.showMinimized()
        except Exception:  # noqa: BLE001
            pass

    def _poll_game(self):
        """轮询全部游戏进程（round-81 多实例）：poll() 非 None = 已退出，逐条清理。"""
        procs = getattr(self, "_game_procs", None)
        if not procs:
            try:
                self._game_poll_timer.stop()
            except Exception:
                pass
            return
        for _iid, entry in list(procs.items()):
            p = entry.get("proc") if isinstance(entry, dict) else None
            code = p.poll() if p is not None else -1
            if code is None:
                continue  # 仍在运行
            del procs[_iid]
            # 2026-11-06：若窗口是「启动后自动隐藏」的，游戏一退出就还回来。
            # 必须放在 _show_crash_dialog 之前——模态弹窗 parent 是隐藏窗口时
            # 不会显示，玩家会完全看不到崩溃诊断。
            if getattr(self, "_auto_hidden_for_game", False):
                self._auto_hidden_for_game = False
                try:
                    if getattr(self, "_tray", None) is not None:
                        self._tray_show()
                    else:
                        self.showNormal()
                        self.raise_()
                        self.activateWindow()
                except Exception:  # noqa: BLE001 - 恢复失败不阻断退出诊断
                    pass
            name = entry.get("name", "") if isinstance(entry, dict) else ""
            log_path = entry.get("log_path", "") if isinstance(entry, dict) else ""
            cwd = entry.get("cwd", "") if isinstance(entry, dict) else ""
            exit_cmd = entry.get("exit_cmd", "") if isinstance(entry, dict) else ""
            # 若退出的是「最近启动」引用 → 指向剩余任一进程，避免悬垂
            if self._game_proc is p:
                nxt = next((e["proc"] for e in procs.values() if e.get("proc")), None)
                self._game_proc = nxt
            # round-55 退出后命令：游戏进程退出时执行（实例/全局，失败静默）。
            try:
                from .launch import run_hook_cmd
                run_hook_cmd(exit_cmd, cwd)
            except Exception:  # noqa: BLE001 - 退出钩子失败不影响状态展示
                pass
            # 控制台页：游戏退出 → 停止 tail 并追加结束标记
            _cp = getattr(self, "console_page", None)
            if _cp is not None:
                try:
                    _cp.set_game_finished(code)
                except Exception:
                    pass
            # round-241：游戏退出 → 日志窗停止 tail、退出「可召回」模式，
            # 玩家关掉时正常销毁；不再无限留引用。
            _ldlg = getattr(self, "_launch_dlg", None)
            if _ldlg is not None:
                try:
                    _ldlg.stop_log_tail()
                    _ldlg._live_log_mode = False
                    _ldlg.status_lbl.setText(
                        t("status.game_exited", name=name, code=code))
                except Exception:
                    pass
                self._launch_dlg = None
            # round-48 C：退出原因分类——用退出码 + 崩溃日志特征给出可操作提示
            base = t("status.game_exited", name=name, code=code)
            try:
                from .launch import explain_exit
                reason = explain_exit(code, log_path)
            except Exception:  # noqa: BLE001 - 分类失败退回到通用文案
                reason = ""
            self.statusBar().showMessage(f"{base} · {reason}" if reason else base)
            # round-80 崩溃诊断：非零退出时弹窗给可操作按钮（不只改状态栏）
            if code not in (0, None):
                try:
                    from .core import last_session
                    last_session.record(_iid, "crashed",
                                        reason or f"exit {code}")
                except Exception:  # noqa: BLE001 - 会话记录失败不影响诊断
                    pass
                self._show_crash_dialog(code, log_path=log_path, base_dir=cwd, inst_id=_iid)
        if not procs:
            try:
                self._game_poll_timer.stop()
            except Exception:
                pass
            self._set_game_running_ui(False)

    def _show_crash_dialog(self, code: int, log_path: str = "", base_dir: str = "",
                           inst_id: str = "") -> None:
        """round-80 崩溃诊断弹窗：游戏异常退出时列出关键日志 + 操作按钮。

        round-81 多实例：``log_path``/``base_dir``/``inst_id`` 可以是退出实例
        自己的值；为空时回退到「最近启动」的全局引用。

        round-92 崩溃策略接线：读取模块市场 ``crash_pol`` 模块的
        ``active_crash_policy()``——action=restart 时追加「重启游戏」按钮并设为
        默认；auto_analyze=true 时弹窗关闭后自动打开日志分析器（非模态）。

        内容 = latest.log 尾部 + crash-reports 最新文件摘要；三种按钮：
        打开日志目录（优先 crash-reports）/ 复制诊断信息（方便贴给
        整合包作者）/ 好。数据不足时按 reason 兜底，绝不阻塞 UI。
        """
        try:
            from PySide6.QtWidgets import QMessageBox, QApplication
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            from .launch import explain_exit

            log_path = log_path or getattr(self, "_game_log_path", None) or ""
            base_dir = (base_dir or getattr(self, "_game_cwd", "") or
                        (os.path.dirname(log_path) if log_path else "")) or ""
            crash_dir = os.path.join(base_dir, "crash-reports") if base_dir else ""
            log_dir = os.path.join(base_dir, "logs") if base_dir else ""

            # ── 收集诊断文本 ──
            parts: list[str] = []
            if log_path and os.path.isfile(log_path):
                try:
                    with open(log_path, "rb") as f:
                        f.seek(0, os.SEEK_END)
                        size = f.tell()
                        f.seek(max(0, size - 4096))
                        tail = f.read().decode("utf-8", errors="replace")
                    parts.append("== latest.log（尾部）==\n" + tail)
                except Exception:  # noqa: BLE001
                    pass
            if crash_dir and os.path.isdir(crash_dir):
                try:
                    cands = []
                    for fn in os.listdir(crash_dir):
                        if fn.endswith((".txt", ".html")):
                            p = os.path.join(crash_dir, fn)
                            if os.path.isfile(p):
                                cands.append((os.path.getmtime(p), p))
                    if cands:
                        _, latest = max(cands)
                        with open(latest, "r", encoding="utf-8", errors="replace") as f:
                            head = f.read(3000)
                        parts.append(
                            f"== crash-reports/{os.path.basename(latest)}（头部）==\n" + head)
                except Exception:  # noqa: BLE001
                    pass
            detail = "\n\n".join(parts) or t(
                "exit.crash_no_log",
                default="未找到日志内容，可打开日志目录查看。")
            if len(detail) > 8000:
                detail = detail[:8000] + "\n…（过长已截断，请打开日志目录查看完整内容）"

            # ── 弹窗 ──
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(t("exit.crash_title", default="游戏崩溃了"))
            try:
                reason = explain_exit(code, log_path)
            except Exception:  # noqa: BLE001
                reason = t("exit.generic", default="游戏异常退出（退出码 {code}）", code=code)
            # round-204：不再只给「退出码一句话」。真的去读日志，给出
            # 「最可疑的 mod / jar」与「关键错误行 —— 这才是玩家能照着做的结论。
            _diag = {}
            try:
                from . import crash_analysis as _crash
                _diag = _crash.diagnose_latest(base_dir)
            except Exception:  # noqa: BLE001 - 分析失败退回原提示
                _diag = {}
            _culprit = str(_diag.get("culprit") or "")
            _exc = str(_diag.get("exception") or "")
            _text = reason
            if _culprit:
                _text += "\n" + t("exit.culprit", default="最可疑：{name}",
                                  name=_culprit)
            box.setText(_text)
            _hint = t(
                "exit.crash_hint",
                default="以下是崩溃关键信息。可打开日志目录查看完整日志，"
                        "或复制诊断信息粘贴给整合包作者。")
            if _exc:
                _hint = t("exit.crash_evidence", default="关键错误：{line}",
                          line=_exc) + "\n" + _hint
            box.setInformativeText(_hint)
            # 诊断结论放在详情最上面，复制诊断信息时也会一并带上。
            if _diag:
                _head = ["== 分析结论 =="]
                if _diag.get("kind"):
                    # round-263：不把 mod_dep_missing 这类源码枚举原样写进
                    # 玩家可见的详情/复制诊断（硬性要求：UI 不出现英文源码名）。
                    # crash_analysis 每条规则都带 crash.kind.<kind> 文案键。
                    _kind = str(_diag["kind"])
                    _kind_key = "crash.kind." + _kind
                    _kind_label = t(_kind_key)
                    # 未命中时 t() 会回退成 key 原文 —— 仍会泄漏源码名，兜底。
                    if not _kind_label or _kind_label == _kind_key:
                        _kind_label = t("crash.kind.fatal_exception")
                    _head.append("%s：%s" % (
                        t("exit.diag_kind"), _kind_label))
                if _culprit:
                    _head.append("culprit: %s" % _culprit)
                if _exc:
                    _head.append("error: %s" % _exc)
                for _line in (_diag.get("evidence") or [])[:6]:
                    _head.append("  " + str(_line))
                detail = "\n".join(_head) + "\n\n" + detail
            box.setDetailedText(detail)
            open_btn = box.addButton(
                t("exit.crash_open_dir", default="打开日志目录"),
                QMessageBox.ButtonRole.AcceptRole)
            copy_btn = box.addButton(
                t("exit.crash_copy", default="复制诊断信息"),
                QMessageBox.ButtonRole.ActionRole)
            analyze_btn = box.addButton(
                t("exit.crash_view_analysis", default="查看分析"),
                QMessageBox.ButtonRole.ActionRole)
            box.addButton(QMessageBox.StandardButton.Ok)
            # ── round-92 崩溃策略接线（modules.apply_crash_module → active_crash_policy）──
            # action=restart → 追加「重启游戏」按钮并设为默认；auto_analyze=true →
            # 弹窗关闭后自动打开日志分析器。策略读取/实例解析失败一律按无策略兜底。
            _relaunch = None
            restart_btn = None
            try:
                from .modules import active_crash_policy
                _policy = active_crash_policy() or {}
            except Exception:  # noqa: BLE001 - 策略读取失败按无策略兜底
                _policy = {}
            _action = str(_policy.get("action") or "")
            _auto_analyze = bool(_policy.get("auto_analyze"))
            if inst_id and (_action == "restart" or _auto_analyze):
                try:
                    from .instances import manager as _mgr
                    for _mi in _mgr().list():
                        if getattr(_mi, "id", "") == inst_id:
                            _relaunch = _mi
                            break
                except Exception:  # noqa: BLE001 - 找不到实例就不给这些附加行为
                    _relaunch = None
            if _action == "restart" and _relaunch is not None:
                restart_btn = box.addButton(
                    t("exit.crash_restart", default="重启游戏"),
                    QMessageBox.ButtonRole.AcceptRole)
                box.setDefaultButton(restart_btn)
            # 可点标题栏/X 关掉场景（自动关闭启动器前游戏就崩了）→ 非模态兜底
            box.exec()
            clicked = box.clickedButton()
            if clicked is restart_btn:
                # 崩溃策略：一键重启（复用完整启动流程，含内存/磁盘预检）
                self._handle_play(_relaunch)
            elif clicked is open_btn:
                _open = crash_dir if os.path.isdir(crash_dir) else (
                    log_dir if os.path.isdir(log_dir) else (base_dir or os.path.expanduser("~")))
                QDesktopServices.openUrl(QUrl.fromLocalFile(_open))
            elif clicked is copy_btn:
                QApplication.clipboard().setText(detail)
            elif clicked is analyze_btn:
                # P0 #3: 手动点击「查看分析」→ 模态打开崩溃分析器
                if _relaunch is not None:
                    self._open_crash_analyzer(_relaunch)
            # 崩溃策略 auto_analyze：关闭崩溃弹窗后非模态打开日志分析器
            if _auto_analyze and _relaunch is not None:
                self._open_crash_analyzer(_relaunch)
            # 崩溃策略 open_logs=true：玩家未点「打开日志目录/复制/重启/查看分析」而直接
            # 关闭弹窗时，自动打开日志目录（对应 crash_pol policy.json 的 open_logs 声明）
            if (_policy.get("open_logs")
                    and clicked is not open_btn
                    and clicked is not copy_btn
                    and clicked is not restart_btn
                    and clicked is not analyze_btn):
                _auto_dir = crash_dir if os.path.isdir(crash_dir) else (
                    log_dir if os.path.isdir(log_dir) else "")
                if _auto_dir:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(_auto_dir))
        except Exception:  # noqa: BLE001 - 崩溃诊断绝不允许二次炸 UI
            pass

    def _open_crash_analyzer(self, inst) -> None:
        """round-92 崩溃策略 auto_analyze：为指定实例非模态打开日志分析器。

        持引用防 GC（与 modules_page 的 _ext_windows 同做法），多次崩溃只保留
        最近一个引用，避免列表无限增长。
        """
        try:
            from PySide6.QtCore import Qt as _Qt
            from .crash_dialog import CrashAnalyzerDialog
            dlg = CrashAnalyzerDialog(inst=inst, parent=self)
            dlg.setWindowModality(_Qt.WindowModality.NonModal)
            dlg.show()
            self._pending_analyzers = [dlg]  # 只保最近一个，防 GC + 防泄漏
        except Exception:  # noqa: BLE001 - 自动分析失败不二次弹错
            pass

    def _set_game_running_ui(self, running: bool = True):
        """同步首页 kill 按钮 / 启动按钮状态（round-81 多实例）。

        running 由 _game_procs 是否还有进程决定（忽略入参，多开时一个退出
        另一个还在 → 保持"运行中"）。启动按钮始终可点，允许并行再开新实例。
        """
        try:
            running = bool(getattr(self, "_game_procs", None))
            home = getattr(self, "home", None)
            if home is None:
                return
            kill = getattr(home, "kill_btn", None)
            if kill is not None:
                kill.setVisible(running)
            play = getattr(home, "play_btn", None)
            if play is not None:
                # 多实例并行：运行中允许再点启动新实例（同款做法）
                play.setEnabled(True)
                play.setText(t("home.play_again") if running else t("home.play"))
        except Exception:
            pass
        # round-156 启动即降载：游戏运行中暂停装饰动画、释放壁纸大图/全景缓存。
        try:
            from .effects import set_game_running
            set_game_running(running)
        except Exception:  # noqa: BLE001 - 动画开关失败不影响功能
            pass
        backdrop = getattr(self, "backdrop", None)
        if backdrop is not None:
            try:
                # round-203：游戏运行期间**不关闭**背景壁纸 / 全景图 —— 只停
                # 逐帧播放，画面保留最后一帧。旧实现走 suspend() 丢大图并隐藏
                # 整层，游戏启动后启动器背景变成纯色（实测）。
                if hasattr(backdrop, "set_game_running"):
                    backdrop.set_game_running(running)
                # 兼容历史 suspend 状态：若上一次运行残留了降载标记，退出时恢复。
                if not running and getattr(backdrop, "_suspended", False):
                    backdrop.resume()
                    self._apply_wallpaper()
            except Exception:  # noqa: BLE001 - 壁纸降载失败不影响游戏
                pass

    def kill_game(self) -> bool:
        """强制结束全部游戏进程（多实例并行）。返回是否真的处理了进程。

        round-206：旧实现在 UI 主线程里逐个 ``taskkill(timeout=10)`` 串行执行，
        多开 N 个最坏阻塞 10N 秒，且异常全吞 —— 就是「点了没反应」的根因。
        现在统一走 ``core.proc_kill.terminate_all``（Windows 单次批量命令、
        3s 超时），执行前先把「正在结束」刷到状态栏，失败逐项回报。
        """
        from .core.proc_kill import terminate_all
        procs = getattr(self, "_game_procs", None) or {}
        entries = [e for e in procs.values()
                   if isinstance(e, dict) and e.get("proc")]
        if not entries:
            return False
        # 先给可见反馈；同步命令期间若不让 Qt 处理一次事件，状态栏不会重绘。
        try:
            from PySide6.QtWidgets import QApplication
            self.statusBar().showMessage(t("status.game_killing"))
            QApplication.processEvents()
        except Exception:  # noqa: BLE001 - 强退期间窗口可能已不可用
            pass
        result = terminate_all([e["proc"] for e in entries])
        try:
            self._game_poll_timer.stop()
        except Exception:
            pass
        self._game_procs.clear()
        self._game_proc = None
        self._set_game_running_ui(False)
        failed = result.get("failed") or []
        errors = result.get("errors") or []
        try:
            if failed:
                detail = "；".join(str(x) for x in (errors or failed))[:160]
                self.statusBar().showMessage(
                    t("status.game_kill_partial", detail=detail), 8000)
            else:
                self.statusBar().showMessage(
                    t("status.game_killed",
                      name=", ".join(e.get("name", "") for e in entries)))
        except Exception:  # noqa: BLE001 - 强制退出期间窗口可能已不可用
            pass
        return result.get("attempted", 0) > 0

    def _on_launch_error(self, msg: str):
        self._unbind_status_worker(getattr(self, "_play_worker", None))
        self._progress.setVisible(False)
        self._set_speed("")
        # round-155：失败前把逐源原因写进任务记录。
        self._push_sources(self._launch_task_id,
                           getattr(self, "_play_worker", None),
                           getattr(self, "_launch_dlg", None))
        try:
            from .core.task_center import get_task_center
            if self._launch_task_id:
                get_task_center().fail(self._launch_task_id, msg or "")
                self._launch_task_id = ""
        except Exception:  # noqa: BLE001
            pass
        try:
            from .core import last_session
            inst = getattr(self, "_last_inst", None)
            if inst is not None:
                last_session.record(getattr(inst, "id", ""), "failed", msg or "")
        except Exception:  # noqa: BLE001 - 会话记录失败不影响 UI
            pass
        # round-52：关闭启动进度对话框（避免错误弹窗与进度面板叠着）
        _dlg = getattr(self, "_launch_dlg", None)
        if _dlg is not None:
            try:
                _dlg.close()
            except Exception:  # noqa: BLE001
                pass
            self._launch_dlg = None
        self.statusBar().showMessage(t("status.launch_error", err=msg))
        self.home.play_btn.setEnabled(True)
        # 所有启动错误都显示对话框，不再只针对 Java 错误
        try:
            from PySide6.QtWidgets import QMessageBox, QFileDialog
            from .i18n import t as _t
            is_java_error = "java" in (msg or "").lower()
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(_t("err.launch_failed", default="启动失败"))
            box.setText(_t("err.launch_error_title", default="游戏启动失败"))
            box.setInformativeText(msg)
            
            if is_java_error:
                box.setDetailedText(msg)
                pick_btn = box.addButton(
                    _t("err.java_pick_btn", default="选择 Java..."),
                    QMessageBox.ButtonRole.AcceptRole)
                install_btn = box.addButton(
                    _t("err.java_install_btn", default="安装 Java"),
                    QMessageBox.ButtonRole.ActionRole)
                box.addButton(QMessageBox.StandardButton.Ok)
                box.exec()
                clicked = box.clickedButton()
                if clicked is pick_btn:
                    path, _ = QFileDialog.getOpenFileName(
                        self,
                        _t("err.java_pick_title", default="选择 java.exe"),
                        "",
                        "Java (java.exe javaw.exe);;All files (*)",
                    )
                    if path and os.path.isfile(path):
                        # 走统一配置入口。旧实现写到 get_data_dir()/launcher_config.json，
                        # 而启动器读的是 get_config_path()（settings_dialog.CONFIG_FILE）——
                        # 手选的 Java 永远不生效；且裸写非原子、读失败会清空整份配置。
                        try:
                            cfg = load_config()
                            cfg["java_auto"] = False
                            cfg["java_path"] = path
                            save_config(cfg)          # tmp + os.replace 原子写
                            self.cfg = cfg            # 同步进程内快照，防退出时旧 cfg 回写覆盖
                        except Exception as _e:
                            QMessageBox.warning(
                                self,
                                _t("err.launch_failed", default="启动失败"),
                                _t("err.config_save_failed",
                                   default="设置保存失败，所选 Java 未生效：{err}",
                                   err=str(_e)),
                            )
                            return
                        # 重试用玩家选的 java
                        self.statusBar().showMessage(_t("status.retry_with_new_java"))
                        self._handle_play(self._last_inst or self.get_current_instance())
                elif clicked is install_btn:
                    # 打开设置页 Java 分区（让玩家一键安装）
                    self._open_settings()
                    if hasattr(self, "_sec_list") and hasattr(self, "_sec_stack"):
                        for i in range(self._sec_list.count()):
                            if self._sec_list.item(i).data(Qt.UserRole) == "java" \
                                    or i == 1:  # 第二项是 Java 分区
                                self._sec_list.setCurrentRow(i)
                                break
            else:
                # 非 Java 错误：简单显示错误信息，提供重试按钮
                retry_btn = box.addButton(
                    _t("err.retry", default="重试"),
                    QMessageBox.ButtonRole.AcceptRole)
                box.addButton(QMessageBox.StandardButton.Ok)
                box.exec()
                if box.clickedButton() is retry_btn:
                    self._handle_play(self._last_inst or self.get_current_instance())
        except Exception:
            pass
