"""
SettingsPage — categorised settings, embedded in the main window's content
stack (no more popup dialog). Left menu has flat categories (no collapsing):
  · Basic / Appearance / Launch / Network / Sound / Account / Advanced
  · Java / Modules — kept as their own sections (single entry point each)

The page is a plain QWidget added to MainWindow.stack; "保存" persists the
config and emits `saved` (MainWindow refreshes UI + navigates home).
"""
import json, os, sys, threading

from PySide6.QtCore import QSize, Qt, Signal, QEvent, QTimer
from PySide6.QtGui import QFontDatabase, QFont, QIcon

from PySide6.QtWidgets import (
    QApplication,
    QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QLineEdit, QSpinBox, QTextEdit, QGroupBox, QCheckBox, QComboBox,
    QDoubleSpinBox,
    QWidget, QRadioButton, QButtonGroup,
    QSlider, QProgressBar,
    QScrollArea, QListWidget, QListWidgetItem, QStackedWidget, QFrame,
    QSizePolicy, QStyledItemDelegate, QStyleOptionViewItem,
)

from .theme import COLORS, RoundedCard, set_accent_color, set_theme_mode, apply_qss, with_alpha
from . import ui_kit
from .icons import icon, pixmap as icon_pixmap
from .paths import get_config_path, get_data_dir
from .i18n import t, set_language
from .brand import APP_DISPLAY
from . import brand_custom
from .worker import Worker
from .core import authlib as authlib_dl
from .core.java import scan_javas
from .win_rounded import info, warn, confirm, pick_files, dark_color

CONFIG_FILE = get_config_path("launcher_config.json")
# round-83 设置导出/导入：这些键永不写入/还原备份文件（密钥/脏开关）。
# round-211：单一口径改由 Qt-free 的 core.support_bundle 提供，避免与诊断包
# 的敏感键清单漂移（旧两份缺 win_geometry / 代理凭据等）。保留别名，
# 因为 tests/test_functional.py 等回归按这个名字取常量。
from .core.support_bundle import SENSITIVE_CONFIG_KEYS as _SENSITIVE_CFG_KEYS  # noqa: E402
_DEFAULTS = {
    # ---- quick ----
    "ram_mb": 4096,
    # round-262：内存推荐场景（只影响「按场景推荐」按钮的档位），
    # 必须登记默认值——_sync_ui_to_cfg 会写它，缺键会让新设置页 is_dirty 恒真。
    "ram_scene": "auto",
    # round-226：侧栏收起状态会被写盘，不登记就会被导出/导入/重置丢掉。
    "nav_collapsed": False,
    # round-111 修：`jvm_aikars` 是 **派生键**（_sync_ui_to_cfg 里
    # `target["jvm_aikars"] = target["jvm_preset"] == "aikar"`），必须与
    # `jvm_preset` 一致。原先这里是 True 而 jvm_preset 默认是 "default"，
    # 自相矛盾 → is_dirty() 恒为真 → 每次进设置页再离开都弹「有未保存的更改」。
    "jvm_aikars": False,
    "window_mode": "windowed",       # windowed / borderless / fullscreen
    # round-188：启动前内存优化（全局默认关）+ 内存管理（GC）全局档。
    # gc_mode: "" 不额外指定 / zgc / zgc_gen / g1 / g1_tuned / none
    # round-191：默认开启启动前内存优化
    "mem_optimize": True,
    # 迁移标记：老配置里是 False（round-188 的默认值），要一次性改成 True；
    # 玩家之后自己关掉就尊重玩家，不再覆盖。
    "mem_optimize_defaulted": False,
    "gc_mode": "",
    # round-182 亮度（gamma）覆盖：写进游戏 options.txt，启动前生效，
    # 退出不还原（玩家要的就是「改了就一直亮」）。
    "gamma_override": False,
    "gamma_value": 1.0,
    "language": "zh-CN",
    "accent_color": "#7C3AED",        # hex
    "wallpaper_mode": "none",      # none / solid / image / version / gif / video
    "wallpaper_color": "#1E1E1E",
    "wallpaper_image": "",
    "wallpaper_opacity": 1.0,          # 0..1
    "wallpaper_video_vol": 0.0,        # 0..1, video wallpaper volume
    # round-52 玻璃拟态恢复：半透明卡片（配合系统 Acrylic 透底）
    # round-99 极简第一波：默认改 False —— 花哨外观保留但需用户自选，
    # 默认走实色卡片（可读性优先）。
    "frosted_theme": False,
    "home_style": "ac_default",        # 固定 AC 默认模板（模板切换已删除 round-32）
    # ---- advanced ----
    "java_auto": True,
    "java_path": "",
    "java_force_incompatible": False,
    "jvm_args": "",
    # round-55 启动高级设置（对齐主流「启动游戏/版本设置」）：
    "jvm_preset": "default",           # default / aikar / custom
    "game_args": "",                   # 游戏附加参数（--server <ip> 直连等）
    "version_isolation": "default",    # default / isolated
    "post_launch_cmd": "",             # 游戏启动后执行命令（shell）
    "exit_cmd": "",                    # 游戏退出后执行命令（shell）
    # round-170（对齐 LumilioCL / 主流）：启动前命令（等待完成）+ 包装命令。
    "pre_launch_cmd": "",              # 启动前执行并等待（失败中止启动）
    "wrapper_cmd": "",                 # 包装 Java 命令（{java} 指定插入位置）
    "ms_client_id": "",
    "authlib_path": "",
    # round-108 第三方服务：CurseForge 官方 API 需要用户自己的 3rd-party key。
    # 公开发布版不捆绑 key —— 谁用谁填。免 key 通道（MCIM 镜像搜索 +
    # cfwidget/forgecdn 直链，HMCL/PCL2-CE 同款）round-140 起默认开——
    # 搜索 + 下载全默认开，无 key 也能搜能下。
    "curseforge_api_key": "",
    "curseforge_keyless": True,
    "launch_sound": True,
    "launch_sound_trigger": "game",
    "launch_sound_file": "",
    "launch_sound_vol": 0.8,
    # ---- background music (loop) ----
    "bgm_enabled": False,
    "bgm_file": "",
    "bgm_vol": 0.4,
    "bgm_mode": "loop",                 # loop / sequential / shuffle
    "bgm_files": [],                    # multi-file playlist (replaces bgm_file)
    # ---- UI sound effects ----
    "sfx_enabled": False,
    "sfx_click": "",
    "sfx_hover": "",
    "sfx_success": "",
    "sfx_error": "",
    "sfx_vol": 0.6,
    "splash_enabled": True,
    # ---- round-136 品牌自定义 ----
    # 用户自定义标志图：标题栏左上角 + 窗口/任务栏图标 + 启动页标志共用同一张。
    "custom_logo_path": "",
    # 标题栏左上角文本（logo 右侧）；留空 = 用 APP_DISPLAY。
    "custom_title_text": "",
    # 启动页背景图；留空 = 启动页保持现有透明背景。
    "splash_bg_image": "",
    # ---- launcher window geometry (persisted across sessions) ----
    "win_geometry": None,            # [x, y, w, h] or None → use default size
    "win_maximized": False,
    # ---- theme ----
    "theme_mode": "light",           # light / dark
    "theme_pack": "",                # ""=none (built-in) / "control" / user pack id
    # ---- 液态流光 effect（round-49 新增）----
    # round-99 极简第一波：默认关（花哨自选）
    "effect_light_trail": False,     # 卡片流体曳光 + 反射扫光
    "window_opacity": 1.0,           # 全局透明度 0.5..1.0（1.0=不透）
    # round-51 透底效果：系统级 Acrylic 真毛玻璃（半透明无边框窗口 + 圆角镂空）
    # round-99 极简第一波：默认关，避免实色可读性被透底拖累
    "transparent_window": False,     # 开启后窗口透桌面模糊（可读性依赖实色卡片）
    # round-107 页面切换淡入：已改为「可选模块」（默认不装 → 默认关）。
    "page_transition": False,        # 页面切换淡入动画
    # round-152 无障碍：减少动效。与上面几个「可选模块」不同——它不是装饰，
    # 而是让所有过渡瞬时完成（页面切换/列表淡入/流光/toast 滑入），
    # 因此不受 EFFECT_CONFIG_KEYS 的模块归属回写影响。
    "reduce_motion": False,
    # round-236b 交互反馈
    "feedback_press_scale": True,    # 按钮按下时轻微缩放（默认开）
    "feedback_ripple": False,        # 点击波纹（Material 风格，默认关）
    "feedback_hover_glow": False,    # 悬停发光阴影（默认关）
    "feedback_focus_ring": True,     # 键盘聚焦环（无障碍必须，默认开）
    # round-167 低配模式：压制壁纸/动效/音效/启动画面等重效果（不改写玩家偏好）
    "slim_mode": False,
    # ---- 启动后窗口行为（round-50 引入，2026-11-06 改语义）----
    # True = 游戏稳定启动后隐藏到托盘（进程常驻，崩溃检测 / 退出后命令照跑），
    # 游戏退出时自动恢复窗口；False = 窗口一直保持显示。真退出走托盘右键。
    "close_after_launch": True,
    "close_after_launch_delay": 5,   # 判定「游戏稳定运行」的等待秒数
    # round-83 系统托盘（关窗藏托盘）：True = 点关闭按钮只是隐藏到托盘，
    # 游戏进程/下载任务不受影响；False = 恢复「关闭即退出」。
    # round-92 默认改「关闭即退出」：玩家点 X 即退出是主流直觉；想藏托盘可勾选。
    "tray_minimize": False,
    # ---- round-161 启动器更新（签名信任链）----
    # 留空 = 官方 GitHub Releases latest.json；填写则覆盖为自建源（必须 https）。
    "update_manifest_url": "",
    # ---- round-162 条款版本化：低于当前版本时启动需重新同意 ----
    "terms_accepted_version": 0,
    # ---- download mirror ----
    # round-113 实测改默认：官方源 8.35MB/s vs BMCLAPI 0.84MB/s（同口径
    # 80 个资源对象），官方 CDN 是 TCP_HIT 无 302 抖动，BMCLAPI 单连接只有
    # 0.02~1.35MB/s 剧烈波动（旧结论基于跨境链路，本机实测已反转）。
    # BMCLAPI 仍可在设置里手动选。
    "download_mirror": "official",  # official (官方 Mojang) / bmclapi (国内镜像) / auto (测速选优)
    # ---- network proxy for downloads ----
    "download_proxy": "",            # ""=system proxy, "none"=direct, or "http://host:port"
    # round-110 C 下载诊断日志：每请求的 status/耗时/声明字节/是否走镜像写入
    # data/logs/download.log，用于排查「慢 / 卡住到底卡在哪一跳」。默认关闭。
    "download_diag_log": False,
    # round-68 Quilt 加载器显示开关（close → 新建实例页隐藏 Quilt）
    "show_quilt": True,
    # round-78 联机工具偏好（round-64 三选一弹窗完善）：ask=每次弹选择器；
    # easytier=未安装时自动内置下载，不再询问（可在设置里改回 ask）
    "lobby_tool": "ask",
    # round-69 游戏进程优先级（对齐主流「进程优先级」；Windows creationflags）
    "process_priority": "normal",   # normal / high / realtime
    # ---- developer mode (gates experimental/test features) ----
    "dev_mode": False,               # enabled only after key verification
    "dev_mode_key": "",              # stored only for UI display; real key comes from env/file
    # ---- round-93 模块化内容市场 ----
    "enabled_modules": [],            # 已启用内容模块 id 集合
    "crash_policy": None,             # 已应用的崩溃策略载荷（crash 流程消费）
    "_jvm_module": "",                # 当前 JVM 预设来源模块 id
    "_sfx_module": "",                # 当前音效来源模块 id
    "_crash_module": "",              # 当前崩溃策略来源模块 id
    # ---- round-111 补齐：_sync_ui_to_cfg 会写入但此前 _DEFAULTS 缺的 4 个键 ----
    # 缺了它们，is_dirty() 会把「键不存在」当成「UI 改过」→ 每次进设置页再离开
    # 都弹「有未保存的更改」。取值必须与 UI 初始态 / _sync_ui_to_cfg 一致。
    "font_family": "",                # round-87 全局字体；空=跟随主题默认
    "nav_layout": "ac",               # ac（侧边导航）/ pcl2（顶部，需 dev_mode）
    "topmost": False,                 # 窗口置顶
    # round-179：启动格式完整性查验（AC 专属布局标识的读写开关）
    "verify_layout_integrity": True,
    "warn_non_ascii_path": True,      # 非 ASCII 路径警告
}


# round-161：TrustError.code → 用户可读文案；未知码回退 update_err_other。
_UPDATE_ERROR_KEYS = {
    "network": "settings.update_err_network",
    "manifest_https": "settings.update_err_url",
    "manifest_url": "settings.update_err_url",
    "signature_invalid": "settings.update_err_signature",
    "signature_unknown_key": "settings.update_err_key",
    "signature_json": "settings.update_err_signature",
    "signature_too_large": "settings.update_err_signature",
    "manifest_too_large": "settings.update_err_manifest",
    "manifest_json": "settings.update_err_manifest",
    "manifest_schema": "settings.update_err_manifest",
    "manifest_kind": "settings.update_err_manifest",
    "manifest_version": "settings.update_err_manifest",
    "manifest_asset": "settings.update_err_manifest",
    "manifest_notes": "settings.update_err_manifest",
    "manifest_field": "settings.update_err_manifest",
    "manifest_requires_newer": "settings.update_err_requires",
    "asset_size": "settings.update_err_asset",
    "asset_hash": "settings.update_err_asset",
    "asset_missing": "settings.update_err_asset",
    "asset_write": "settings.update_err_asset",
    "too_large": "settings.update_err_asset",
    "upgrade_dev_build": "settings.update_dev_only",
}


def _migrate_mem_optimize(cfg: dict) -> bool:
    """老配置把「启动前内存优化」从 False 一次性升到 True（round-191）。

    为什么需要迁移而不是只改默认值：``_DEFAULTS`` 只在缺键时生效，而老版本
    已经把 ``mem_optimize: false`` 写进配置文件了 —— 光改默认值，老用户永远
    不会生效。用 ``mem_optimize_defaulted`` 做一次性开关：迁过就不再动，
    玩家之后手动关掉也不会被反复改回去。
    """
    if cfg.get("mem_optimize_defaulted"):
        return False
    if cfg.get("mem_optimize") is False:
        cfg["mem_optimize"] = True
    cfg["mem_optimize_defaulted"] = True
    return True


def _quarantine_corrupt_config() -> None:
    """坏配置留一份取证副本（同一损坏文件只备一份），供事后排查。

    文件名带原文件 mtime：损坏期间反复 ``load_config`` 不会刷出一堆重复副本；
    之后 ``save_config`` 覆盖原文件时副本仍保留。复制失败静默，绝不阻塞启动。
    """
    try:
        st = os.stat(CONFIG_FILE)
        bak = "%s.corrupt-%d.bak" % (CONFIG_FILE, int(st.st_mtime_ns))
        if not os.path.exists(bak):
            import shutil
            shutil.copy2(CONFIG_FILE, bak)
    except OSError:
        pass


def load_config() -> dict:
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        # round-34 加固：合法 JSON 但非 dict（如 "[1]"、"\"str\""）→ 用默认值，
        # 否则 `{**_DEFAULTS, **data}` 抛 TypeError 导致启动崩溃。
        if isinstance(data, dict):
            cfg = {**_DEFAULTS, **data}
        else:
            _quarantine_corrupt_config()
            return dict(_DEFAULTS)
    except FileNotFoundError:
        return dict(_DEFAULTS)
    except (json.JSONDecodeError, TypeError, ValueError, OSError):
        # round-269：坏 JSON / 编码损坏 / 权限或杀软占用（PermissionError 属 OSError）
        # 先留取证副本再回落默认值；下次 save_config 覆盖也不丢原始证据。
        _quarantine_corrupt_config()
        return dict(_DEFAULTS)
    # round-62 默认合规：顶部导航是实验功能（round-32 已删除设置入口，
    # 正常玩家无任何 UI 路径切过去）。配置文件里残留 "pcl2" 一律视为脏数据/
    # 手工编辑/测试脚本残留——除非同时显式开启了开发者模式（dev_mode=True），
    # 否则强制回退 AC 侧边导航默认值。
    if cfg.get("nav_layout") != "ac" and not cfg.get("dev_mode", False):
        cfg["nav_layout"] = "ac"
        cfg["dev_mode"] = False
    # round-191：一次性把「启动前内存优化」升到默认开（见 _migrate_mem_optimize）
    if _migrate_mem_optimize(cfg):
        try:
            save_config(cfg)
        except Exception:  # noqa: BLE001 - 写不进去也不该影响读取
            pass
    return cfg


_CONFIG_WRITE_LOCK = threading.Lock()


def save_config(cfg: dict) -> None:
    """原子写：唯一临时文件 + os.replace，且整段写入持有进程内锁。

    round-226：旧实现固定 ``CONFIG_FILE + ".tmp"``，两个 save_config 重叠时
    后者会覆盖前者的 tmp、或把对方刚写好的 tmp 删掉。
    """
    import tempfile
    with _CONFIG_WRITE_LOCK:
        d = os.path.dirname(CONFIG_FILE) or "."
        fd, tmp_path = tempfile.mkstemp(prefix=".cfg-", suffix=".tmp", dir=d)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, CONFIG_FILE)
        except Exception:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise
    # round-248：所有保存路径统一在这里把 feedback_* 同步到运行时。
    # 此前这些开关只有设置页 checkbox、没有任何消费端读取 → 改了不生效。
    try:
        from .feedback import FeedbackConfig
        FeedbackConfig.apply_config(cfg)
    except Exception:  # noqa: BLE001 - 反馈开关失败不阻断配置落盘
        pass


def _cfg_float(cfg: dict, key: str, default: float) -> float:
    """round-39 P2-4 加固：非法配置值（None/字符串/缺失）→ 默认值，不抛异常。"""
    try:
        return float(cfg.get(key, default))
    except (TypeError, ValueError):
        return default


def dev_mode_key() -> str:
    """Return the developer unlock key from environment or local file.

    The key is intentionally NOT shipped in the repository. Packagers or
    testers set AC_LAUNCHER_DEV_KEY in the environment, or place it in
    <data_dir>/.dev_key, to unlock experimental UI options.
    """
    env = os.environ.get("AC_LAUNCHER_DEV_KEY", "").strip()
    if env:
        return env
    p = os.path.join(get_data_dir(), ".dev_key")
    try:
        with open(p, "r", encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


# ── preset color palette ──────────────────────────────────────────────────
ACCENT_PRESETS = [
    ("#7C3AED", "紫罗兰"),
    ("#6366F1", "靛蓝"),
    ("#3B82F6", "天蓝"),
    ("#22C55E", "翠绿"),
    ("#EAB308", "琥珀"),
    ("#EF4444", "赤红"),
    ("#EC4899", "玫粉"),
    ("#14B8A6", "青碧"),
]

# round-91 字体下拉：不再枚举候选列表，改为自动检测系统全部已安装字体
# （QFontDatabase.families()），每项用自身字形预览（_FontItemDelegate）。
class _FontItemDelegate(QStyledItemDelegate):
    """全量字体下拉的列表项 delegate：每项用其字体族名渲染，即时预览效果。

    普通 QComboBox 只列名字，全系统几百个字体时来回切换看不出差别；
    此 delegate 在弹层列表里把每个字体以自身字形渲染，所见即所得。
    「跟随系统默认」首项 data 为空字符串，走默认字体（不套字体族）。
    """

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        fam = index.data(Qt.UserRole) or ""
        if fam:
            opt.font.setFamily(fam)
            opt.font.setPointSize(11)
        super().paint(painter, opt, index)


def _do_clear_cache(data_dir: str) -> int:
    """真实删除下载/图标缓存并返回成功删除的字节数（round-276 F-025）。

    旧实现先 ``freed += size`` 再删，且 ``rmtree(ignore_errors=True)`` 吞掉
    删除失败 → 锁住的 1MB 文件仍报「已释放约 1.3 MB」。这里只有删除真正
    成功才累加字节，目录逐文件删空再 ``rmdir``，同样不吞失败。
    """
    freed = 0
    for sub in ("cache/icons", "cache"):
        p = os.path.join(data_dir, sub)
        if not os.path.isdir(p):
            continue
        for name in os.listdir(p):
            fp = os.path.join(p, name)
            try:
                if os.path.isfile(fp):
                    sz = os.path.getsize(fp)
                    os.remove(fp)
                    freed += sz
                elif os.path.isdir(fp):
                    dir_freed = 0
                    ok = True
                    for r, _dn, ns in os.walk(fp, topdown=False):
                        for f in ns:
                            fpath = os.path.join(r, f)
                            try:
                                sz = os.path.getsize(fpath)
                                os.remove(fpath)
                                dir_freed += sz
                            except OSError:
                                ok = False
                        try:
                            os.rmdir(r)
                        except OSError:
                            ok = False
                    if ok:
                        freed += dir_freed
            except OSError:
                pass
    return freed


class SettingsPage(QWidget):
    """Embedded settings page (main window stack), replacing the old dialog."""

    # Emitted after a successful save so MainWindow can refresh + navigate.
    saved = Signal()
    # Emitted by "取消" so MainWindow can leave the settings page.
    close_requested = Signal()
    # round-107 页面入口：设置页内按钮跳转到其它页（音乐 / 成就 / 控制台，
    # 这几个入口已从左侧导航移除）。载荷是页面 key。
    open_page = Signal(str)
    # round-161 更新下载进度（worker 线程 emit → 主线程槽，Qt 自动排队）。
    update_progress_sig = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rebuilding = False
        # Back-reference to the MainWindow; set after construction. Used for
        # live-refreshing home/wallpaper when a setting changes.
        self._window = None
        # round-161 更新器状态
        self._update_manifest = None
        self._update_worker = None
        self._update_cancel_evt = None
        self.update_progress_sig.connect(self._on_update_progress)
        self._build_ui()

    def eventFilter(self, obj, event):
        # Disable mouse-wheel on scroll-sensitive controls so scrolling the
        # settings page does NOT accidentally bump resolution / memory /
        # combo-box values. round-66：从仅 QSpinBox 扩展到 QComboBox + QSlider
        # （此前内存滑条、语言/JVM 预设、透明度等悬停滚轮仍会误调数值）。
        if event.type() == QEvent.Wheel and isinstance(obj, (QSpinBox, QComboBox, QSlider)):
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    # ═══════════════════════════════════════════════════════════════════════
    # UI BUILD
    # ═══════════════════════════════════════════════════════════════════════
    def _sync_font_btn(self, *_):
        """round-91 字体下拉按钮文字用当前选中的字体族渲染。

        列表项预览由 _FontItemDelegate 负责；按钮（折叠态）文字也同步成
        该字体字形，「跟随系统默认」恢复 QFont()。
        """
        fam = self.font_combo.currentData() or ""
        self.font_combo.setFont(QFont(fam, 11) if fam else QFont())

    def _wrap_hint(self, text: str) -> QLabel:
        """round-52 自适应：创建可换行的次级说明标签。

        长 hint 文本若不换行，会把所在 GroupBox 的 minimumSizeHint 撑到
        700+px，窄窗口下横向溢出（且横向滚动条被禁用 → 内容被截断）。
        """
        lbl = QLabel(text)
        lbl.setProperty("cls", "sub")
        lbl.setWordWrap(True)
        return lbl

    def _wrap_scroll(self, content: QWidget) -> QScrollArea:
        """Wrap a tab page in a QScrollArea so overflowing content stays reachable.

        round-90 UI 原则：不出现底部横条滚动。横向溢出改由内容自身收缩
        （sizePolicy=Ignored：忽略内容固有宽度、强制贴合视口宽），长文本
        文本自动换行、QGroupBox 标题自动省略，右侧内容永远完整可见。
        纵向仍然保留滚动。
        """
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content.setMinimumWidth(0)
        content.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        sa.setWidget(content)
        sa.setFrameShape(QScrollArea.NoFrame)
        return sa

    def _build_ui(self, *, preserve_cfg: bool = False):
        # round-260 批次3 #13：切语言重建 UI 时**不能**从磁盘重读 cfg ——
        # 那会把玩家未保存的草稿（RAM/JVM/命令等，只存在 widget 里）冲掉。
        # 常规入口（首次构造 / reload）仍从磁盘读；语言切换走 preserve_cfg，
        # 草稿已在 _rebuild → _sync_ui_to_cfg 回收到 self.cfg，原样回填。
        if not preserve_cfg:
            self.cfg = load_config()
        self._lang_switching = False   # round-260 批次3 #13：切语言期间保草稿
        self._custom_color = ""
        # round-66：对整个设置对话框安装事件过滤器，覆盖窗口内所有
        # QSpinBox / QComboBox / QSlider —— 滚动页面时悬停不再误调数值。
        self.installEventFilter(self)

        # Reuse the existing layout if reload() already cleared it; otherwise
        # attach a new one. Creating `QVBoxLayout(self)` when the widget
        # already has a layout makes the new layout orphan — every widget
        # added to it disappears from the rendered tree (the bug that left
        # the settings page blank after navigation).
        existing = self.layout()
        root = existing if existing is not None else QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._root_layout = root

        # ── page header ──
        root.addWidget(ui_kit.page_header(
            t("settings.title"), icon_key="settings"))

        # ── round-46 左分区菜单 + 右内容（禁用底部滑动）──
        # round-68 设置简化：左分区从三分区（快速设置/Java/高级设置）
        # 合并为两分区（设置 / Java 管理）；右：QStackedWidget
        body = QWidget()
        bl = QHBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)

        self._sec_list = QListWidget()
        self._sec_list.setObjectName("settings-sections")
        self._sec_list.setFixedWidth(168)
        self._sec_list.setIconSize(QSize(18, 18))
        self._sec_list.setSpacing(2)
        self._sec_list.setContentsMargins(8, 12, 8, 12)
        # round-104 设置页重构：3 段（设置/Java/模块）+ 27 折叠组 →
        # 7 个扁平分类（组内不再折叠）+ Java / 模块。左菜单分类导航，对齐
        # Prism / HMCL 的做法。
        for key, ico in (
            ("basic", "settings"), ("appearance", "sun"), ("modules", "store"),
            ("launch", "play"), ("network", "server"), ("sound", "music"),
            ("account", "account"), ("advanced", "tools"), ("java", "java"),
        ):
            it = QListWidgetItem(icon(ico), t(f"settings.sec_{key}"))
            # round-276 F-019：分区项带 key，供「安装 Java / 定位 Java 分区」直达
            it.setData(Qt.UserRole, key)
            self._sec_list.addItem(it)
        bl.addWidget(self._sec_list)

        self._sec_stack = QStackedWidget()
        # round-46 设置页挤压根治：内容多必然超一屏（快速设置 6+ grp），
        # 不滚动 = grp 被压扁。恢复每页独立
        # QScrollArea（纵向滚动正常；横向滚动条禁用），内容按 Preferred 排满。
        # round-119：分区懒加载。9 个分区全量构建实测 ~450ms，点开设置会卡
        # 一下；这里只放占位页，切到哪页才构建哪页。未构建分区的控件值由
        # _safe() 回落到 cfg（见 _sync_ui_to_cfg），保存/脏检查不受影响。
        self._sec_builders = (
            self._page_basic, self._page_appearance, self._build_modules,
            self._page_launch, self._page_network, self._page_sound,
            self._page_account, self._page_advanced, self._build_java_group,
        )
        self._sec_pages = [None] * len(self._sec_builders)
        for _ in self._sec_builders:
            self._sec_stack.addWidget(QWidget())
        bl.addWidget(self._sec_stack, stretch=1)
        self._sec_list.currentRowChanged.connect(self._show_section)
        self._sec_list.setCurrentRow(0)
        root.addWidget(body, stretch=1)

        # ── footer ──
        footer = QWidget()
        footer.setFixedHeight(60)
        footer.setProperty("cls", "page-footer")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(20, 0, 20, 0)
        # round-271 F-018：底部与三选一弹窗的「取消」语义相反（丢弃退出 vs
        # 留在编辑），改文案消歧；底部保存按 ia 注解回首页。
        save = QPushButton(t("settings.footer_save"))
        save.setProperty("cls", "accent")
        save.setMinimumHeight(38)
        save.clicked.connect(self._save_and_close)
        cancel = QPushButton(t("settings.footer_discard"))
        cancel.setMinimumHeight(38)
        cancel.clicked.connect(self.close_requested)
        fl.addStretch(1)
        fl.addWidget(cancel)
        fl.addWidget(save)

        root.addWidget(footer)

    # ia[settings]: 点左侧分区 | 设置左栏 | 首次进入时构建该分区，之后只切换（未保存草稿保留）
    def _show_section(self, idx: int) -> None:
        """Build the section on first visit, then switch the stack to it.

        Companion to the lazy placeholders created in ``_build_ui``: the
        expensive pages (modules / java) and the other seven categories are
        only constructed when the player actually opens them.
        """
        if idx < 0 or idx >= len(self._sec_builders):
            return
        if self._sec_pages[idx] is None:
            page = self._sec_builders[idx]()
            wrapper = QWidget()
            wl = QVBoxLayout(wrapper)
            wl.setContentsMargins(0, 0, 0, 0)
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setFrameShape(QFrame.NoFrame)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            # round-90 横溢出修复：内容强制收缩到视口宽度，右侧永远完整可见。
            page.setMinimumWidth(0)
            page.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            sa.setWidget(page)
            wl.addWidget(sa)
            old = self._sec_stack.widget(idx)
            self._sec_stack.insertWidget(idx, wrapper)
            self._sec_stack.removeWidget(old)
            old.deleteLater()
            self._sec_pages[idx] = wrapper
        self._sec_stack.setCurrentIndex(idx)

    def reload(self, *, preserve_cfg: bool = False):
        """Tear down and rebuild all controls from the current config.

        Called by MainWindow when re-entering the settings page (e.g. after a
        language switch) so the UI reflects the latest cfg and translations.

        round-260 批次3 #13：``preserve_cfg=True`` 或 ``_lang_switching``
        时保留内存里的草稿，不从磁盘重读（切语言专用；普通进入设置页仍读盘
        拿最新值）。主窗 retranslate_ui 调 reload() 不带参数，靠这个标志感知。
        """
        if not preserve_cfg:
            preserve_cfg = bool(getattr(self, "_lang_switching", False))
        self._rebuilding = True
        try:
            # Delete old widgets first, then rebuild in place.
            while self._root_layout.count():
                item = self._root_layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)
                    w.deleteLater()
                elif item.layout() is not None:
                    self._clear_layout(item.layout())
            # Clear every self.<widget> reference so any signal/slot still in
            # the dispatch queue cannot deref a C++-deleted wrapper between
            # this point and the moment _build_ui() finishes reassigning them.
            # Without this, ``self.java_auto`` (etc.) would briefly point at
            # the old, about-to-be-destroyed widget and a click on the new save
            # button (or any other in-flight signal) could raise
            # ``RuntimeError: Internal C++ object already deleted``.
            for _name in list(self.__dict__.keys()):
                obj = self.__dict__[_name]
                if isinstance(obj, QWidget):
                    self.__dict__[_name] = None
            self._build_ui(preserve_cfg=preserve_cfg)
        finally:
            self._rebuilding = False

    # ═══════════════════════════════════════════════════════════════════════
    # MODULES PANEL（round-93：模块化内容市场）
    # ═══════════════════════════════════════════════════════════════════════
    def _build_modules(self) -> QWidget:
        """「模块」分区：模块市场 / 已装模块 / 从文件安装。

        独立分区而不是塞进「设置」页，因其操作（安装/卸载/应用）都是
        立即生效型，不参加 _save 收集；每次进入本页时重建（reload 安全）。
        """
        from .modules_page import ModulesPage
        return ModulesPage(self)

    # ═══════════════════════════════════════════════════════════════════════
    # round-104 设置页分类（7 扁平页，组内不再折叠）
    # ═══════════════════════════════════════════════════════════════════════
    @staticmethod
    def _page_wrap() -> tuple:
        """Create one settings category page: widget + its root layout."""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)
        return w, lay

    # ── 基础：语言 / 界面字体 / 窗口模式 / 分辨率 / 缓存 ──────────────────
    def _page_basic(self) -> QWidget:
        w, lay = self._page_wrap()

        # ── Language ──
        lang_grp = QGroupBox(t("settings.language"))
        langl = QVBoxLayout(lang_grp)
        self.lang_btns = QButtonGroup()
        lang_row = QHBoxLayout()
        for code, label in [
            ("zh-CN", t("settings.lang_zh")),
            # round-79：英文标“实验性”（未全量中文化）
            ("en-US", t("settings.lang_en_lab")),
        ]:
            btn = QRadioButton(label)
            btn.setChecked(self.cfg.get("language", "zh-CN") == code)
            btn.lang_code = code
            self.lang_btns.addButton(btn)
            lang_row.addWidget(btn)
        langl.addLayout(lang_row)
        for b in self.lang_btns.buttons():
            b.toggled.connect(self._on_lang_toggle)
        lay.addWidget(lang_grp)

        # ── Interface font（round-87 玩家可改全局字体；round-91 全量字体）──
        font_grp = QGroupBox(t("settings.font_family"))
        fntl = QVBoxLayout(font_grp)
        fntl.setSpacing(8)
        self.font_combo = QComboBox()
        # 自动检测系统全部已安装字体（字母序，中文系统返回中文字体名）
        _families = list(QFontDatabase.families()) if QFontDatabase is not None else []
        _families = sorted({f for f in _families if f}, key=str.lower)
        self.font_combo.addItem(t("settings.font_default"), "")   # 跟随系统默认
        for _fam in _families:
            self.font_combo.addItem(_fam, _fam)
        # round-91 列表项各用自身字形预览；按钮文字跟随当前选中字体
        self.font_combo.setItemDelegate(_FontItemDelegate(self.font_combo))
        self.font_combo.currentIndexChanged.connect(self._sync_font_btn)
        _cur_font = self.cfg.get("font_family", "") or ""
        _fi = self.font_combo.findData(_cur_font)
        self.font_combo.setCurrentIndex(_fi if _fi >= 0 else 0)
        self._sync_font_btn()
        fntl.addWidget(self.font_combo)
        fntl.addWidget(self._wrap_hint(t("settings.font_family_hint")))
        lay.addWidget(font_grp)

        # ── Window mode ──
        mode_grp = QGroupBox(t("settings.window_mode"))
        ml = QVBoxLayout(mode_grp)
        self.mode_btns = QButtonGroup()
        mode_row = QHBoxLayout()
        for key, label in [
            ("windowed", t("settings.win_windowed")),
            ("borderless", t("settings.win_borderless")),
            ("fullscreen", t("settings.win_fullscreen")),
        ]:
            btn = QRadioButton(label)
            btn.setChecked(self.cfg.get("window_mode", "windowed") == key)
            btn.mode_key = key
            self.mode_btns.addButton(btn)
            mode_row.addWidget(btn)
        ml.addLayout(mode_row)
        lay.addWidget(mode_grp)

        # ── 亮度（gamma）覆盖 ──
        gamma_grp = QGroupBox(t("settings.gamma_group"))
        gl = QVBoxLayout(gamma_grp)
        g_row = QHBoxLayout()
        self.gamma_chk = QCheckBox(t("settings.gamma_enable"))
        self.gamma_chk.setChecked(bool(self.cfg.get("gamma_override", False)))
        g_row.addWidget(self.gamma_chk)
        self.gamma_spin = QDoubleSpinBox()
        self.gamma_spin.setRange(0.0, 10.0)
        self.gamma_spin.setSingleStep(0.5)
        self.gamma_spin.setDecimals(1)
        try:
            self.gamma_spin.setValue(float(self.cfg.get("gamma_value", 1.0)))
        except (TypeError, ValueError):
            self.gamma_spin.setValue(1.0)
        self.gamma_spin.setEnabled(self.gamma_chk.isChecked())
        self.gamma_chk.toggled.connect(self.gamma_spin.setEnabled)
        # round-251：截图实看发现「启动时覆盖游戏亮度 1.0 ▲▼」挤成一团，
        # checkbox 文字与 spinbox 之间没有留白。加固定间距。
        g_row.addSpacing(12)
        g_row.addWidget(self.gamma_spin)
        g_row.addStretch(1)
        gl.addLayout(g_row)
        gl.addWidget(self._wrap_hint(t("settings.gamma_hint")))
        lay.addWidget(gamma_grp)

        # ── round-167 性能：低配模式（压制重效果，配置偏好原样保留）──
        perf_grp = QGroupBox(t("settings.performance"))
        pl = QVBoxLayout(perf_grp)
        self.slim_chk = QCheckBox(t("settings.slim_mode"))
        self.slim_chk.setChecked(bool(self.cfg.get("slim_mode", False)))
        pl.addWidget(self.slim_chk)
        pl.addWidget(self._wrap_hint(t("settings.slim_mode_hint")))
        # round-169：低配模式与外观/音效开关并存时给出「暂不生效」提示，
        # 避免玩家以为两套开关互相冲突（偏好仍保留，关闭低配即恢复）。
        self.slim_note = self._wrap_hint(t("settings.slim_inactive_note"))
        self.slim_note.setObjectName("slim_note")
        pl.addWidget(self.slim_note)
        self.slim_chk.toggled.connect(self._sync_slim_hint)
        lay.addWidget(perf_grp)

        # ── Cache cleanup（独立 grp，避免和外观挤一起）──
        cache_grp = QGroupBox(t("settings.cache_section"))
        cgl = QVBoxLayout(cache_grp)
        cl_row = QHBoxLayout()
        cl_btn = QPushButton(t("settings.clear_cache"))
        self.clear_cache_btn = cl_btn
        cl_btn.setMinimumHeight(30)
        cl_btn.clicked.connect(self._clear_cache)
        cl_row.addWidget(cl_btn)
        cl_hint = QLabel(t("settings.clear_cache_hint"))
        cl_hint.setProperty("cls", "sub")
        cl_row.addWidget(cl_hint, stretch=1)
        cgl.addLayout(cl_row)
        lay.addWidget(cache_grp)

        lay.addStretch(1)
        return w

    # ── 外观：主题色/明暗/特效/透明度 / 主题包 / 壁纸 ─────────────────────
    def _page_appearance(self) -> QWidget:
        w, lay = self._page_wrap()

        # ── Appearance: color picker + theme mode + effects + opacity ──
        app_grp = QGroupBox(t("settings.appearance"))
        apl = QVBoxLayout(app_grp)
        apl.setSpacing(12)

        # Accent color dots
        cl = QHBoxLayout()
        cl.addWidget(QLabel(t("settings.color_label")))
        self.color_btns = []
        current_accent = self.cfg.get("accent_color", "#7C3AED")
        self._selected_color = current_accent
        for hex_c, name in ACCENT_PRESETS:
            dot = QPushButton()
            dot.setFixedSize(30, 30)
            dot.setCursor(Qt.PointingHandCursor)
            dot.setToolTip(name)
            dot.color_hex = hex_c
            dot._is_selected = (hex_c == current_accent)
            dot.clicked.connect(lambda checked, h=hex_c: self._pick_color(h))
            self._apply_dot_style(dot)
            self.color_btns.append(dot)
            cl.addWidget(dot)
        # custom color button
        custom_dot = QPushButton("…")
        custom_dot.setFixedSize(28, 28)
        custom_dot.setCursor(Qt.PointingHandCursor)
        custom_dot.setToolTip(t("settings.color_custom"))
        custom_dot.setStyleSheet(
            # round-100：硬编码深灰 → 主题 token（亮色下不再是突兀深色块）
            f"QPushButton {{ background: {COLORS['bg_input']}; border-radius: 14px; "
            f"border: 1px dashed {COLORS['border']}; font-size: 14px; color: {COLORS['text_sub']}; }}"
            f"QPushButton:hover {{ border-color: {COLORS['text_sub']}; }}"
        )
        custom_dot.clicked.connect(self._pick_color_custom)
        cl.addWidget(custom_dot)
        cl.addStretch(1)
        apl.addLayout(cl)

        # Light / Dark theme toggle
        th_row = QHBoxLayout()
        th_row.addWidget(QLabel(t("settings.theme_mode")))
        self.theme_btns = QButtonGroup()
        for mode, label, icon_name in [
            ("light", t("settings.theme_light"), "sun"),
            ("dark", t("settings.theme_dark"), "moon"),
        ]:
            rb = QRadioButton(label)
            rb.setIcon(QIcon(icon_pixmap(icon_name, 18)))
            # round-251：截图实看 ☀/月亮 图标与「浅色/暗色」文字粘在一起
            # （历史遗留观察项「4列radio挤压」坐实）。QRadioButton 默认
            # icon-text 间距太小，用 QSS 撑开 8px。
            rb.setStyleSheet("QRadioButton::indicator { width: 14px; height: 14px; }"
                             "QRadioButton { spacing: 8px; padding-left: 2px; }")
            rb.setChecked(self.cfg.get("theme_mode", "light") == mode)
            rb.theme_mode_val = mode
            self.theme_btns.addButton(rb)
            th_row.addWidget(rb)
        th_row.addStretch(1)
        apl.addLayout(th_row)
        self.theme_btns.buttonClicked.connect(self._on_theme_toggle)

        # round-49 液态流光 effect：流光卡片 / 页面动画 / 全局透明度
        # round-103：改两列网格——此前 8 个复选框挤在一行，窄窗口下标签被截断。
        # round-107：毛玻璃/透底/流光/页面动画/成就弹窗 5 项已移出设置页（改为
        # 「可选模块」，设置 → 模块与扩展，默认不装）。此处保留窗口行为开关
        # 与 round-152 的「减少动效」（无障碍，不属装饰模块）。
        fx_grid = QGridLayout()
        fx_grid.setHorizontalSpacing(24)
        fx_grid.setVerticalSpacing(6)
        # round-50 退出释放资源：游戏启动后自动关闭启动器
        self.close_launch_chk = QCheckBox(t("settings.close_after_launch"))
        self.close_launch_chk.setChecked(self.cfg.get("close_after_launch", True))
        # round-83 系统托盘：关窗最小化到托盘（无窗口图标全托给托盘常驻）
        self.tray_chk = QCheckBox(t("settings.tray_minimize"))
        self.tray_chk.setChecked(self.cfg.get("tray_minimize", False))
        self.tray_chk.setToolTip(t("settings.tray_minimize_hint"))
        # round-79b 窗口置顶（B 节补完）：阅读/写关卡时固定在最前
        self.topmost_chk = QCheckBox(t("settings.always_on_top"))
        self.topmost_chk.setChecked(self.cfg.get("topmost", False))
        self.topmost_chk.toggled.connect(self._on_topmost_toggle)
        # round-152 减少动效：页面切换/列表淡入/流光/toast 全部瞬时完成
        self.reduce_motion_chk = QCheckBox(t("settings.reduce_motion"))
        self.reduce_motion_chk.setChecked(self.cfg.get("reduce_motion", False))
        self.reduce_motion_chk.setToolTip(t("settings.reduce_motion_hint"))
        # round-179：关闭后不读写 .ac-layout.json，每次实时识别
        self.verify_layout_chk = QCheckBox(
            t("settings.verify_layout_integrity"))
        self.verify_layout_chk.setChecked(
            self.cfg.get("verify_layout_integrity", True))
        self.verify_layout_chk.setToolTip(
            t("settings.verify_layout_integrity_hint"))
        _fx_boxes = [self.close_launch_chk, self.tray_chk, self.topmost_chk,
                     self.reduce_motion_chk, self.verify_layout_chk]

        # round-236b 交互反馈：按下缩放 / 点击波纹 / 悬停发光 / 焦点环
        fb_grid = QGridLayout()
        fb_grid.setHorizontalSpacing(24)
        fb_grid.setVerticalSpacing(6)
        self.feedback_press_scale_chk = QCheckBox(t("settings.feedback_press_scale"))
        self.feedback_press_scale_chk.setChecked(
            self.cfg.get("feedback_press_scale", True))
        self.feedback_press_scale_chk.setToolTip(t("settings.feedback_press_scale_hint"))
        self.feedback_ripple_chk = QCheckBox(t("settings.feedback_ripple"))
        self.feedback_ripple_chk.setChecked(
            self.cfg.get("feedback_ripple", False))
        self.feedback_ripple_chk.setToolTip(t("settings.feedback_ripple_hint"))
        self.feedback_hover_glow_chk = QCheckBox(t("settings.feedback_hover_glow"))
        self.feedback_hover_glow_chk.setChecked(
            self.cfg.get("feedback_hover_glow", False))
        self.feedback_hover_glow_chk.setToolTip(t("settings.feedback_hover_glow_hint"))
        self.feedback_focus_ring_chk = QCheckBox(t("settings.feedback_focus_ring"))
        self.feedback_focus_ring_chk.setChecked(
            self.cfg.get("feedback_focus_ring", True))
        self.feedback_focus_ring_chk.setToolTip(t("settings.feedback_focus_ring_hint"))
        _fb_boxes = [self.feedback_press_scale_chk, self.feedback_ripple_chk,
                     self.feedback_hover_glow_chk, self.feedback_focus_ring_chk]
        for _i, _cb in enumerate(_fb_boxes):
            fb_grid.addWidget(_cb, _i // 2, _i % 2)
        fb_grid.setColumnStretch(2, 1)
        fb_grp = QGroupBox(t("settings.feedback"))
        fb_grp_lay = QVBoxLayout(fb_grp)
        fb_grp_lay.addLayout(fb_grid)
        apl.addWidget(fb_grp)
        for _i, _cb in enumerate(_fx_boxes):
            fx_grid.addWidget(_cb, _i // 2, _i % 2)
        fx_grid.setColumnStretch(2, 1)
        apl.addLayout(fx_grid)
        # round-169：跨字段冲突说明——「启动后自动关闭」与托盘常驻/退出后命令
        # 可以同时勾选，但优先级在运行期才生效，这里把规则显式写出来。
        self.behavior_note = self._wrap_hint("")
        self.behavior_note.setObjectName("behavior_note")
        apl.addWidget(self.behavior_note)
        self.close_launch_chk.toggled.connect(self._sync_behavior_hints)
        self.tray_chk.toggled.connect(self._sync_behavior_hints)
        self._sync_behavior_hints()
        self._sync_slim_hint()

        op_row = QHBoxLayout()
        op_row.setSpacing(8)
        op_row.addWidget(QLabel(t("settings.window_opacity")))
        self.win_opacity = QSlider(Qt.Horizontal)
        self.win_opacity.setRange(50, 100)
        self.win_opacity.setValue(
            int(round(self.cfg.get("window_opacity", 1.0) * 100)))
        self.win_opacity.setFixedWidth(220)
        self.win_opacity.valueChanged.connect(self._on_opacity_changed)
        op_row.addWidget(self.win_opacity)
        self.opacity_lbl = QLabel(f"{self.win_opacity.value()}%")
        self.opacity_lbl.setProperty("cls", "sub")
        op_row.addWidget(self.opacity_lbl)
        op_row.addStretch(1)
        apl.addLayout(op_row)
        lay.addWidget(app_grp)

        # ── 主题包（独立 grp：下拉 + 导入/导出 + 提示）──
        pack_grp = QGroupBox(t("settings.theme_pack_section"))
        pkl = QVBoxLayout(pack_grp)
        pkl.setSpacing(10)
        pk_row = QHBoxLayout()
        self.pack_combo = QComboBox()
        self.pack_combo.setMinimumHeight(30)
        self.pack_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.pack_combo.setMaximumWidth(320)
        pk_row.addWidget(self.pack_combo, stretch=1)
        import_btn = QPushButton(t("settings.theme_pack_import"))
        import_btn.setMinimumHeight(30)
        import_btn.clicked.connect(self._import_theme_pack)
        pk_row.addWidget(import_btn)
        export_btn = QPushButton(t("settings.theme_pack_export"))
        export_btn.setMinimumHeight(30)
        export_btn.clicked.connect(self._export_theme_pack)
        pk_row.addWidget(export_btn)
        pkl.addLayout(pk_row)
        pk_hint = QLabel(t("settings.theme_pack_hint"))
        pk_hint.setProperty("cls", "sub")
        pk_hint.setWordWrap(True)
        pkl.addWidget(pk_hint)
        lay.addWidget(pack_grp)
        self._reload_pack_combo()
        self.pack_combo.currentIndexChanged.connect(self._on_pack_changed)

        # ── 壁纸（独立 grp：模式 + 浏览 + 不透明度/音量 + hint）──
        wp_grp = QGroupBox(t("settings.wallpaper_section"))
        wpl = QVBoxLayout(wp_grp)
        wpl.setSpacing(10)

        wp_row = QHBoxLayout()
        wp_row.addWidget(QLabel(t("settings.wallpaper_label")))
        self.wp_modes = QButtonGroup()
        # round-52 自适应：6 个 radio 拆成两行（3+3），窄窗口下不再横向溢出。
        wp_items = [
            ("none", t("settings.wp_none")),
            ("solid", t("settings.wp_solid")),
            ("image", t("settings.wp_image")),
            ("version", t("settings.wp_version")),
            ("gif", t("settings.wp_gif")),
            ("video", t("settings.wp_video")),
        ]
        for mode, label in wp_items[:3]:
            rb = QRadioButton(label)
            rb.setChecked(self.cfg.get("wallpaper_mode", "none") == mode)
            rb.wp_mode = mode
            self.wp_modes.addButton(rb)
            wp_row.addWidget(rb)
        wp_row.addStretch(1)
        wpl.addLayout(wp_row)
        wp_row2 = QHBoxLayout()
        for mode, label in wp_items[3:]:
            rb = QRadioButton(label)
            rb.setChecked(self.cfg.get("wallpaper_mode", "none") == mode)
            rb.wp_mode = mode
            self.wp_modes.addButton(rb)
            wp_row2.addWidget(rb)
        self.wp_browse = QPushButton(t("settings.wp_browse_btn"))
        self.wp_browse.setCursor(Qt.PointingHandCursor)
        self.wp_browse.setMinimumHeight(30)
        self.wp_browse.setProperty("cls", "accent")
        self.wp_browse.clicked.connect(self._browse_wallpaper)
        wp_row2.addWidget(self.wp_browse)
        wp_row2.addStretch(1)
        wpl.addLayout(wp_row2)

        wp_more = QHBoxLayout()
        self.wp_opacity = QSlider(Qt.Horizontal)
        self.wp_opacity.setRange(0, 100)
        self.wp_opacity.setMinimumWidth(120)
        self.wp_opacity.setMaximumWidth(240)
        self.wp_opacity.setValue(int(_cfg_float(self.cfg, "wallpaper_opacity", 1.0) * 100))
        wp_more.addWidget(QLabel(t("settings.wp_opacity")))
        wp_more.addWidget(self.wp_opacity, stretch=1)
        self.wp_vol = QSlider(Qt.Horizontal)
        self.wp_vol.setRange(0, 100)
        self.wp_vol.setMinimumWidth(120)
        self.wp_vol.setMaximumWidth(240)
        self.wp_vol.setValue(int(_cfg_float(self.cfg, "wallpaper_video_vol", 0.0) * 100))
        wp_more.addWidget(QLabel(t("settings.wp_volume")))
        wp_more.addWidget(self.wp_vol, stretch=1)
        wpl.addLayout(wp_more)
        # round-52 自适应：长 hint 文本必须换行，否则把 GroupBox 最小宽度撑到
        # 700+px，窄窗口下横向溢出（无法滚动）。
        wpl.addWidget(self._wrap_hint(t("settings.wp_hint")))
        lay.addWidget(wp_grp)

        # ── 品牌自定义（round-136：左上角标志 / 左上角文本）──
        brand_grp = QGroupBox(t("settings.brand"))
        bl = QVBoxLayout(brand_grp)
        bl.setSpacing(10)

        # 标志图：一张图三处共用（标题栏 / 窗口图标 / 启动页标志）
        logo_row = QHBoxLayout()
        logo_row.addWidget(QLabel(t("settings.brand_logo")))
        self.brand_logo_path = QLineEdit(self.cfg.get("custom_logo_path", ""))
        self.brand_logo_path.setReadOnly(True)
        self.brand_logo_path.setMinimumWidth(0)
        self.brand_logo_path.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        logo_row.addWidget(self.brand_logo_path, stretch=1)
        self.brand_logo_pick = QPushButton(t("settings.brand_logo_pick"))
        self.brand_logo_pick.setProperty("cls", "accent")
        self.brand_logo_pick.setMinimumHeight(30)
        self.brand_logo_pick.clicked.connect(self._browse_brand_logo)
        logo_row.addWidget(self.brand_logo_pick)
        self.brand_logo_clear = QPushButton(t("settings.brand_logo_clear"))
        self.brand_logo_clear.setMinimumHeight(30)
        self.brand_logo_clear.clicked.connect(self._clear_brand_logo)
        logo_row.addWidget(self.brand_logo_clear)
        bl.addLayout(logo_row)

        self.brand_logo_preview = QLabel()
        self.brand_logo_preview.setFixedSize(40, 40)
        self.brand_logo_preview.setProperty("cls", "sub")
        self.brand_logo_preview.setAlignment(Qt.AlignCenter)
        bl.addWidget(self.brand_logo_preview)
        self._refresh_brand_logo_preview()
        bl.addWidget(self._wrap_hint(t("settings.brand_logo_hint")))

        # 左上角文本（logo 右侧）
        text_row = QHBoxLayout()
        text_row.addWidget(QLabel(t("settings.brand_title_text")))
        self.brand_title_text = QLineEdit(self.cfg.get("custom_title_text", ""))
        self.brand_title_text.setPlaceholderText(APP_DISPLAY)
        self.brand_title_text.setMinimumWidth(0)
        self.brand_title_text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        text_row.addWidget(self.brand_title_text, stretch=1)
        bl.addLayout(text_row)
        bl.addWidget(self._wrap_hint(t("settings.brand_title_text_hint")))
        lay.addWidget(brand_grp)

        lay.addStretch(1)
        return w

    # ── 启动：游戏内存 / JVM / 版本隔离·优先级 / 启动退出命令 / 加载器 / 启动动画 ──
    def _page_launch(self) -> QWidget:
        w, lay = self._page_wrap()

        # ── 游戏内存（round-104 合并：预设按钮 + 滑块同组，双向联动）──
        ram_grp = QGroupBox(t("settings.ram_preset"))
        rl = QVBoxLayout(ram_grp)
        rl.setSpacing(8)
        self.ram = QSlider(Qt.Horizontal)
        # 最小 1024MB（MC 1.6+ 硬性下限）；最大取物理内存一半 + 2GB，最高 32GB。
        total_mb = self._physical_memory_mb()
        ram_max = min(32768, max(4096, total_mb // 2 + 2048))
        self.ram.setRange(1024, ram_max)
        self.ram.setSingleStep(512)
        self.ram.setValue(int(self.cfg.get("ram_mb", 4096)))
        rl.addWidget(self.ram)
        self.ram_label = QLabel()
        self.ram.valueChanged.connect(
            lambda v: self.ram_label.setText(f"{v} MB  ({v // 1024} GB)"))
        rl.addWidget(self.ram_label)
        self.ram_btns = QButtonGroup()
        ram_row = QHBoxLayout()
        for val, label in [
            (2048, t("settings.ram_2g")),
            (4096, t("settings.ram_4g")),
            (8192, t("settings.ram_8g")),
            (16384, t("settings.ram_16g")),
        ]:
            btn = QRadioButton(label)
            btn.setProperty("cls", "ram-preset")
            btn.val = val
            btn.clicked.connect(lambda _c, v=val: self.ram.setValue(v))
            self.ram_btns.addButton(btn, val)
            ram_row.addWidget(btn)
        rl.addLayout(ram_row)
        self.ram.valueChanged.connect(self._sync_ram_preset)
        self.ram.valueChanged.emit(self.ram.value())

        # round-262 内存推荐（方案 A+B）：场景下拉 + 一键推荐，只填滑块。
        # 全局页没有实例上下文，mod_count 按 0 处理；实例页会按模组数重算。
        rec_row = QHBoxLayout()
        rec_row.addWidget(QLabel(t("settings.ram_scene")))
        self.ram_scene_combo = QComboBox()
        for _key in ("auto", "vanilla", "light", "pack", "shader"):
            self.ram_scene_combo.addItem(t("mem.scene_" + _key), _key)
        _si = self.ram_scene_combo.findData(self.cfg.get("ram_scene", "auto"))
        self.ram_scene_combo.setCurrentIndex(_si if _si >= 0 else 0)
        rec_row.addWidget(self.ram_scene_combo, stretch=1)
        self.ram_recommend_btn = QPushButton(t("settings.ram_recommend"))
        self.ram_recommend_btn.clicked.connect(self._apply_ram_recommend)
        rec_row.addWidget(self.ram_recommend_btn)
        rl.addLayout(rec_row)
        self.ram_reason_lbl = QLabel(t("settings.ram_recommend_hint"))
        self.ram_reason_lbl.setProperty("cls", "sub")
        self.ram_reason_lbl.setWordWrap(True)
        rl.addWidget(self.ram_reason_lbl)
        lay.addWidget(ram_grp)

        # ── JVM（round-104 合并：预设下拉 + JVM 参数文本框同组，去重）──
        jvm_grp = QGroupBox(t("settings.jvm_opts"))
        ol = QVBoxLayout(jvm_grp)
        ol.setSpacing(8)
        opt_hint = QLabel(t("settings.jvm_opts_hint"))
        opt_hint.setProperty("cls", "sub")
        opt_hint.setWordWrap(True)
        ol.addWidget(opt_hint)
        # round-55：Aikars 单勾选 → 三档预设下拉（默认 / Aikar 优化 / 自定义）。
        # 旧配置 jvm_aikars=True 自动映射到 aikar，不丢用户已有选择。
        _preset = self.cfg.get("jvm_preset", "") or (
            "aikar" if self.cfg.get("jvm_aikars", True) else "default")
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel(t("settings.jvm_preset")))
        self.jvm_preset_combo = QComboBox()
        self.jvm_preset_combo.addItem(t("settings.jvm_preset_default"), "default")
        self.jvm_preset_combo.addItem(t("settings.jvm_preset_auto"), "auto")
        self.jvm_preset_combo.addItem(t("settings.jvm_preset_aikar"), "aikar")
        self.jvm_preset_combo.addItem(t("settings.jvm_preset_custom"), "custom")
        _idx = self.jvm_preset_combo.findData(_preset)
        self.jvm_preset_combo.setCurrentIndex(_idx if _idx >= 0 else 0)
        preset_row.addWidget(self.jvm_preset_combo, stretch=1)
        ol.addLayout(preset_row)
        self.jvm = QTextEdit(self.cfg["jvm_args"])
        self.jvm.setPlaceholderText(t("settings.jvm_placeholder"))
        self.jvm.setMaximumHeight(80)
        ol.addWidget(self.jvm)
        lay.addWidget(jvm_grp)

        # ── 版本隔离 + 进程优先级（原「游戏附加参数」组拆分）──
        viso_grp = QGroupBox(t("settings.version_isolation"))
        vil = QVBoxLayout(viso_grp)
        vil.setSpacing(8)
        self.version_iso_combo = QComboBox()
        self.version_iso_combo.addItem(
            t("settings.version_isolation_default"), "default")
        self.version_iso_combo.addItem(
            t("settings.version_isolation_isolated"), "isolated")
        _idx = self.version_iso_combo.findData(
            self.cfg.get("version_isolation", "default"))
        self.version_iso_combo.setCurrentIndex(_idx if _idx >= 0 else 0)
        vil.addWidget(self.version_iso_combo)
        vil.addWidget(self._wrap_hint(t("settings.version_isolation_hint")))
        # round-69 进程优先级（对齐主流「进程优先级」，Windows creationflags 生效）
        pri_row = QHBoxLayout()
        pri_row.addWidget(QLabel(t("settings.process_priority")))
        self.priority_combo = QComboBox()
        self.priority_combo.addItem(t("settings.priority_normal"), "normal")
        self.priority_combo.addItem(t("settings.priority_high"), "high")
        self.priority_combo.addItem(t("settings.priority_realtime"), "realtime")
        _p = self.cfg.get("process_priority", "normal")
        _idx = self.priority_combo.findData(_p)
        self.priority_combo.setCurrentIndex(_idx if _idx >= 0 else 0)
        pri_row.addWidget(self.priority_combo, stretch=1)
        vil.addLayout(pri_row)
        vil.addWidget(self._wrap_hint(t("settings.process_priority_hint")))
        lay.addWidget(viso_grp)

        # ── 启动前 / 启动后 / 退出后命令（round-55，对齐主流「启动后执行命令」）──
        hook_grp = QGroupBox(t("settings.hook_cmd"))
        hl = QVBoxLayout(hook_grp)
        # round-170：启动前命令（等它跑完再继续）+ 包装命令（wrapper）。
        hl.addWidget(QLabel(t("settings.pre_launch_cmd")))
        self.pre_cmd_edit = QLineEdit(self.cfg.get("pre_launch_cmd", ""))
        self.pre_cmd_edit.setPlaceholderText(t("settings.hook_ph"))
        self.pre_cmd_edit.setMinimumWidth(0)
        self.pre_cmd_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        hl.addWidget(self.pre_cmd_edit)
        hl.addWidget(self._wrap_hint(t("settings.pre_launch_hint")))
        hl.addWidget(QLabel(t("settings.wrapper_cmd")))
        self.wrapper_cmd_edit = QLineEdit(self.cfg.get("wrapper_cmd", ""))
        self.wrapper_cmd_edit.setPlaceholderText(
            t("settings.wrapper_ph"))
        self.wrapper_cmd_edit.setMinimumWidth(0)
        self.wrapper_cmd_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        hl.addWidget(self.wrapper_cmd_edit)
        hl.addWidget(self._wrap_hint(t("settings.wrapper_hint")))
        hl.addWidget(QLabel(t("settings.post_launch_cmd")))
        self.post_cmd_edit = QLineEdit(self.cfg.get("post_launch_cmd", ""))
        self.post_cmd_edit.setPlaceholderText(t("settings.hook_ph"))
        self.post_cmd_edit.setMinimumWidth(0)
        self.post_cmd_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        hl.addWidget(self.post_cmd_edit)
        hl.addWidget(QLabel(t("settings.exit_cmd")))
        self.exit_cmd_edit = QLineEdit(self.cfg.get("exit_cmd", ""))
        self.exit_cmd_edit.setPlaceholderText(t("settings.hook_ph"))
        self.exit_cmd_edit.setMinimumWidth(0)
        self.exit_cmd_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        hl.addWidget(self.exit_cmd_edit)
        # round-169：退出后命令会让「启动后自动关闭」在运行期被跳过，
        # 文字变化时同步刷新外观页的冲突说明。
        self.exit_cmd_edit.textChanged.connect(self._sync_behavior_hints)
        hl.addWidget(self._wrap_hint(t("settings.hook_hint")))
        lay.addWidget(hook_grp)

        # ── 加载器显示（round-68 Quilt 开关 / round-71 非 ASCII 路径警告）──
        loader_grp = QGroupBox(t("settings.loader"))
        lgl = QVBoxLayout(loader_grp)
        lgl.setSpacing(8)
        self.show_quilt_chk = QCheckBox(t("settings.show_quilt"))
        self.show_quilt_chk.setChecked(bool(self.cfg.get("show_quilt", True)))
        lgl.addWidget(self.show_quilt_chk)
        lgl.addWidget(self._wrap_hint(t("settings.show_quilt_hint")))
        self.warn_non_ascii_chk = QCheckBox(t("settings.warn_non_ascii_path"))
        self.warn_non_ascii_chk.setChecked(bool(self.cfg.get("warn_non_ascii_path", True)))
        lgl.addWidget(self.warn_non_ascii_chk)
        lgl.addWidget(self._wrap_hint(t("settings.warn_non_ascii_path_hint")))
        lay.addWidget(loader_grp)

        # ── 启动动画（原「启动项」组）──
        boot_grp = QGroupBox(t("settings.boot"))
        bl = QVBoxLayout(boot_grp)
        bl.setSpacing(8)
        self.splash_on = QCheckBox(t("settings.splash_enable"))
        self.splash_on.setChecked(bool(self.cfg.get("splash_enabled", True)))
        bl.addWidget(self.splash_on)
        bl.addWidget(QLabel(t("settings.splash_hint")))
        # round-136：启动页背景图（留空 = 保持透明背景）
        bg_row = QHBoxLayout()
        bg_row.addWidget(QLabel(t("settings.splash_bg")))
        self.splash_bg_edit = QLineEdit(self.cfg.get("splash_bg_image", ""))
        self.splash_bg_edit.setReadOnly(True)
        self.splash_bg_edit.setMinimumWidth(0)
        self.splash_bg_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        bg_row.addWidget(self.splash_bg_edit, stretch=1)
        self.splash_bg_pick = QPushButton(t("settings.brand_logo_pick"))
        self.splash_bg_pick.setProperty("cls", "accent")
        self.splash_bg_pick.setMinimumHeight(30)
        self.splash_bg_pick.clicked.connect(self._browse_splash_bg)
        bg_row.addWidget(self.splash_bg_pick)
        self.splash_bg_clear = QPushButton(t("settings.brand_logo_clear"))
        self.splash_bg_clear.setMinimumHeight(30)
        self.splash_bg_clear.clicked.connect(self._clear_splash_bg)
        bg_row.addWidget(self.splash_bg_clear)
        bl.addLayout(bg_row)
        bl.addWidget(self._wrap_hint(t("settings.splash_bg_hint")))
        lay.addWidget(boot_grp)

        lay.addStretch(1)
        return w

    # ── 网络：下载镜像 / 代理 / 联机大厅工具 ─────────────────────────────
    def _page_network(self) -> QWidget:
        w, lay = self._page_wrap()

        # Download mirror (BMCLAPI)
        mirror_grp = QGroupBox(t("settings.mirror"))
        ml = QVBoxLayout(mirror_grp)
        self.mirror_btns = QButtonGroup()
        self.mirror_btns.setExclusive(True)
        mrow = QHBoxLayout()
        for key, label in [
            ("auto", t("settings.mirror_auto")),
            ("official", t("settings.mirror_official")),
            ("bmclapi", t("settings.mirror_bmclapi")),
        ]:
            rb = QRadioButton(label)
            rb.setChecked(self.cfg.get("download_mirror", "official") == key)
            rb.mirror_key = key
            self.mirror_btns.addButton(rb)
            mrow.addWidget(rb)
        mrow.addStretch(1)
        ml.addLayout(mrow)
        # round-52 自适应：长 hint 文本换行，避免撑大 GroupBox 最小宽度。
        ml.addWidget(self._wrap_hint(t("settings.mirror_hint")))
        # round-79b 下载源测速（B 节补完）：一键探测并自动勾选最快源
        st_row = QHBoxLayout()
        self.mirror_test_btn = QPushButton(t("settings.mirror_speedtest"))
        self.mirror_test_btn.setProperty("cls", "secondary")
        self.mirror_test_btn.clicked.connect(self._on_mirror_speedtest)
        st_row.addWidget(self.mirror_test_btn)
        self.mirror_test_lbl = QLabel("")
        self.mirror_test_lbl.setProperty("cls", "sub")
        st_row.addWidget(self.mirror_test_lbl, stretch=1)
        ml.addLayout(st_row)
        lay.addWidget(mirror_grp)

        # 联机工具（round-78：未安装虚拟局域网工具时的 3 选 1 弹窗完善——
        # 可选「每次询问」或「自动用内置 EasyTier」；默认每次询问）
        lobby_grp = QGroupBox(t("settings.lobby_tool"))
        lg = QVBoxLayout(lobby_grp)
        self.lobby_tool_btns = QButtonGroup()
        self.lobby_tool_btns.setExclusive(True)
        lt_row = QHBoxLayout()
        for key, label in [
            ("ask", t("settings.lobby_tool_ask")),
            ("easytier", t("settings.lobby_tool_easytier")),
        ]:
            rb = QRadioButton(label)
            rb.setChecked(self.cfg.get("lobby_tool", "ask") == key)
            rb.lobby_key = key
            self.lobby_tool_btns.addButton(rb)
            lt_row.addWidget(rb)
        lt_row.addStretch(1)
        lg.addLayout(lt_row)
        lg.addWidget(self._wrap_hint(t("settings.lobby_tool_hint")))
        lay.addWidget(lobby_grp)

        # Network proxy (for downloads behind a corporate / GFW proxy)
        proxy_grp = QGroupBox(t("settings.proxy"))
        pl = QVBoxLayout(proxy_grp)
        pl.setSpacing(8)
        self.proxy_btns = QButtonGroup()
        proxy_row = QHBoxLayout()
        for key, label in [
            ("none", t("settings.proxy_none")),
            ("system", t("settings.proxy_system")),
            ("custom", t("settings.proxy_custom")),
        ]:
            rb = QRadioButton(label)
            rb.proxy_key = key
            rb.setChecked(self._proxy_is(key))
            self.proxy_btns.addButton(rb)
            proxy_row.addWidget(rb)
        proxy_row.addStretch(1)
        pl.addLayout(proxy_row)
        self.proxy_btns.buttonClicked.connect(self._on_proxy_toggle)
        self.proxy_edit = QLineEdit(
            self.cfg.get("download_proxy", "") if "://" in str(self.cfg.get("download_proxy", "")) else ""
        )
        self.proxy_edit.setPlaceholderText(t("settings.proxy_ph"))
        # round-52 自适应：placeholder 长文本会撑大 minimumSizeHint 导致窄窗口
        # 横向溢出。禁止按 placeholder 撑宽 + 弹性伸缩，输入框随窗口收缩。
        self.proxy_edit.setMinimumWidth(0)
        self.proxy_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.proxy_edit.textChanged.connect(lambda _: self._on_proxy_toggle())
        pl.addWidget(self.proxy_edit)
        # round-52 自适应：长 hint 文本必须换行，否则撑大 GroupBox 最小宽度。
        pl.addWidget(self._wrap_hint(t("settings.proxy_hint")))
        # round-110 C：下载诊断日志（写入 data/logs/download.log），默认关闭。
        self.diag_log_chk = QCheckBox(t("settings.dl_diag"))
        self.diag_log_chk.setChecked(bool(self.cfg.get("download_diag_log", False)))
        pl.addWidget(self.diag_log_chk)
        pl.addWidget(self._wrap_hint(t("settings.dl_diag_hint")))
        lay.addWidget(proxy_grp)
        self._on_proxy_toggle()  # sync proxy_edit enabled state to the radio

        # 第三方服务（round-108）：CurseForge 官方 API Key。
        # 公开发布版不捆绑 key —— 谁用谁填，各自作为独立的 API 使用者，
        # 这才符合 CF 3rd Party API ToS 的年龄/署名要求。
        cf_grp = QGroupBox(t("settings.cf_group"))
        cl = QVBoxLayout(cf_grp)
        cl.setSpacing(8)
        self.cf_key_edit = QLineEdit(str(self.cfg.get("curseforge_api_key", "") or ""))
        self.cf_key_edit.setPlaceholderText(t("settings.cf_key_ph"))
        self.cf_key_edit.setMinimumWidth(0)
        self.cf_key_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        cl.addWidget(self.cf_key_edit)
        cl.addWidget(self._wrap_hint(t("settings.cf_key_hint")))
        # 免 key 通道（MCIM 镜像搜索 + cfwidget/forgecdn 直链）：round-140 起默认开。
        self.cf_keyless_chk = QCheckBox(t("settings.cf_keyless"))
        self.cf_keyless_chk.setChecked(bool(self.cfg.get("curseforge_keyless", True)))
        cl.addWidget(self.cf_keyless_chk)
        cl.addWidget(self._wrap_hint(t("settings.cf_keyless_hint")))
        lay.addWidget(cf_grp)

        lay.addStretch(1)
        return w

    # ── 音效：声音 / 背景音乐 / 音效包 ───────────────────────────────────
    def _page_sound(self) -> QWidget:
        w, lay = self._page_wrap()

        # Sound details
        sound_grp = QGroupBox(t("settings.sound"))
        sl = QVBoxLayout(sound_grp)
        sl.setSpacing(8)
        self.sound_on = QCheckBox(t("settings.sound_enable"))
        self.sound_on.setChecked(bool(self.cfg.get("launch_sound", True)))
        sl.addWidget(self.sound_on)
        trig_row = QHBoxLayout()
        self.sound_trig = QComboBox()
        self.sound_trig.addItems([
            t("settings.sound_trigger_game"),
            t("settings.sound_trigger_app"),
            t("settings.sound_trigger_both"),
            t("settings.sound_trigger_off"),
        ])
        _trig_map = {
            "game": t("settings.sound_trigger_game"),
            "app": t("settings.sound_trigger_app"),
            "both": t("settings.sound_trigger_both"),
            "off": t("settings.sound_trigger_off"),
        }
        self.sound_trig.setCurrentText(_trig_map.get(self.cfg.get("launch_sound_trigger", "game"), t("settings.sound_trigger_game")))
        trig_row.addWidget(QLabel(t("settings.sound_trigger")))
        trig_row.addWidget(self.sound_trig, stretch=1)
        sl.addLayout(trig_row)
        file_row = QHBoxLayout()
        self.sound_file = QLineEdit(self.cfg.get("launch_sound_file", ""))
        self.sound_file.setPlaceholderText(t("settings.sound_ph"))
        browse_s = QPushButton(t("settings.sound_browse"))
        browse_s.clicked.connect(self._browse_sound)
        file_row.addWidget(self.sound_file, stretch=1)
        file_row.addWidget(browse_s)
        sl.addWidget(QLabel(t("settings.sound_file")))
        sl.addLayout(file_row)
        vol_row = QHBoxLayout()
        self.sound_vol = QSlider(Qt.Horizontal)
        self.sound_vol.setRange(0, 100)
        self.sound_vol.setValue(int(_cfg_float(self.cfg, "launch_sound_vol", 0.8) * 100))
        vol_row.addWidget(QLabel(t("settings.sound_volume")))
        vol_row.addWidget(self.sound_vol, stretch=1)
        sl.addLayout(vol_row)
        preview_row = QHBoxLayout()
        preview = QPushButton(t("settings.sound_preview"))
        preview.clicked.connect(self._preview_sound)
        reset = QPushButton(t("settings.sound_reset"))
        reset.clicked.connect(self._reset_sound)
        preview_row.addWidget(preview)
        preview_row.addWidget(reset)
        preview_row.addStretch(1)
        sl.addLayout(preview_row)
        lay.addWidget(sound_grp)

        # Background music (loop / sequential / shuffle, multi-file or folder)
        bgm_grp = QGroupBox(t("settings.bgm"))
        bl = QVBoxLayout(bgm_grp)
        bl.setSpacing(8)
        self.bgm_on = QCheckBox(t("settings.bgm_enable"))
        self.bgm_on.setChecked(bool(self.cfg.get("bgm_enabled", False)))
        bl.addWidget(self.bgm_on)
        # 播放模式（顺序/循环/随机）
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel(t("settings.bgm_mode")))
        self.bgm_mode = QComboBox()
        self.bgm_mode.addItems([
            t("settings.bgm_mode_loop"),      # 单曲循环
            t("settings.bgm_mode_sequential"),# 顺序播放
            t("settings.bgm_mode_shuffle"),   # 随机播放
        ])
        _mode_map = {
            "loop": t("settings.bgm_mode_loop"),
            "sequential": t("settings.bgm_mode_sequential"),
            "shuffle": t("settings.bgm_mode_shuffle"),
        }
        cur_mode = self.cfg.get("bgm_mode", "loop")
        self.bgm_mode.setCurrentText(_mode_map.get(cur_mode, t("settings.bgm_mode_loop")))
        mode_row.addWidget(self.bgm_mode, stretch=1)
        bl.addLayout(mode_row)
        # 文件列表（多文件）+ 快速添加文件夹
        list_lbl = QLabel(t("settings.bgm_files"))
        bl.addWidget(list_lbl)
        self.bgm_list = QListWidget()
        self.bgm_list.setMaximumHeight(110)
        for f in self.cfg.get("bgm_files", []) or ([]):
            self.bgm_list.addItem(f)
        bl.addWidget(self.bgm_list)
        bf_row = QHBoxLayout()
        add_file = QPushButton(t("settings.bgm_add_files"))
        add_file.clicked.connect(self._browse_bgm)
        add_dir = QPushButton(t("settings.bgm_add_folder"))
        add_dir.clicked.connect(self._browse_bgm_folder)
        clear = QPushButton(t("settings.bgm_clear"))
        clear.clicked.connect(self._clear_bgm_files)
        bf_row.addWidget(add_file)
        bf_row.addWidget(add_dir)
        bf_row.addWidget(clear)
        bf_row.addStretch(1)
        bl.addLayout(bf_row)
        # 兼容：单文件字段（老配置）
        self.bgm_file = QLineEdit(self.cfg.get("bgm_file", ""))
        self.bgm_file.setVisible(False)
        bv_row = QHBoxLayout()
        self.bgm_vol = QSlider(Qt.Horizontal)
        self.bgm_vol.setRange(0, 100)
        self.bgm_vol.setValue(int(_cfg_float(self.cfg, "bgm_vol", 0.4) * 100))
        bv_row.addWidget(QLabel(t("settings.bgm_volume")))
        bv_row.addWidget(self.bgm_vol, stretch=1)
        bl.addLayout(bv_row)
        bprev_row = QHBoxLayout()
        bgm_preview = QPushButton(t("settings.bgm_preview"))
        bgm_preview.clicked.connect(self._preview_bgm)
        bgm_reset = QPushButton(t("settings.bgm_reset"))
        bgm_reset.clicked.connect(self._reset_bgm)
        bprev_row.addWidget(bgm_preview)
        bprev_row.addWidget(bgm_reset)
        bprev_row.addStretch(1)
        bl.addLayout(bprev_row)
        bl.addWidget(QLabel(t("settings.bgm_hint")))
        lay.addWidget(bgm_grp)

        # round-107：音乐页入口已从左侧导航移除 → 在「音效」分区补一个入口按钮。
        music_row = QHBoxLayout()
        open_music = QPushButton(t("settings.open_music"))
        open_music.setMinimumHeight(32)
        open_music.clicked.connect(lambda: self.open_page.emit("music"))
        music_row.addWidget(open_music)
        music_row.addStretch(1)
        lay.addLayout(music_row)

        # UI sound effects
        sfx_grp = QGroupBox(t("settings.sfx"))
        xl = QVBoxLayout(sfx_grp)
        xl.setSpacing(8)
        self.sfx_on = QCheckBox(t("settings.sfx_enable"))
        self.sfx_on.setChecked(bool(self.cfg.get("sfx_enabled", False)))
        xl.addWidget(self.sfx_on)
        self.sfx_files: dict[str, QLineEdit] = {}
        for key in ("click", "hover", "success", "error"):
            row = QHBoxLayout()
            row.addWidget(QLabel(t(f"settings.sfx_{key}")))
            le = QLineEdit(self.cfg.get(f"sfx_{key}", ""))
            le.setPlaceholderText("—")
            browse = QPushButton(t("settings.browse"))
            browse.setFixedWidth(64)
            browse.clicked.connect(lambda checked, k=key, le=le: self._browse_sfx(k, le))
            row.addWidget(le, stretch=1)
            row.addWidget(browse)
            xl.addLayout(row)
            self.sfx_files[key] = le
        sv_row = QHBoxLayout()
        self.sfx_vol = QSlider(Qt.Horizontal)
        self.sfx_vol.setRange(0, 100)
        self.sfx_vol.setValue(int(_cfg_float(self.cfg, "sfx_vol", 0.6) * 100))
        sv_row.addWidget(QLabel(t("settings.sfx_volume")))
        sv_row.addWidget(self.sfx_vol, stretch=1)
        xl.addLayout(sv_row)
        xl.addWidget(QLabel(t("settings.sfx_hint")))
        lay.addWidget(sfx_grp)

        lay.addStretch(1)
        return w

    # ── 账号：外置登录（Authlib-Injector） ───────────────────────────────
    def _page_account(self) -> QWidget:
        w, lay = self._page_wrap()

        # Login / auth — 仅保留 Authlib-Injector 外置登录服务器代理。
        # 微软 client_id 已在 brand.py 内置 (MS_CLIENT_ID) —— 不暴露手动配置。
        login_grp = QGroupBox(t("settings.login_title"))
        ll = QVBoxLayout(login_grp)
        ll.setSpacing(8)
        al_row = QHBoxLayout()
        self.authlib = QLineEdit(self.cfg.get("authlib_path", ""))
        self.authlib.setPlaceholderText(t("settings.authlib_ph"))
        al_row.addWidget(self.authlib, stretch=1)
        self.authlib_dl = QPushButton(t("settings.authlib_download"))
        self.authlib_dl.setMinimumHeight(30)
        self.authlib_dl.clicked.connect(self._download_authlib)
        al_row.addWidget(self.authlib_dl)
        ll.addWidget(QLabel(t("settings.authlib")))
        ll.addLayout(al_row)
        ll.addWidget(QLabel(t("settings.authlib_hint")))
        lay.addWidget(login_grp)

        lay.addStretch(1)
        return w

    # ── 高级：游戏参数 / 配置备份 / 诊断 / 关于 ───────────────────────────
    def _page_advanced(self) -> QWidget:
        w, lay = self._page_wrap()

        # ── 游戏附加参数（--server <ip> 直连等）──
        ga_grp = QGroupBox(t("settings.game_args"))
        gal = QVBoxLayout(ga_grp)
        self.game_args_edit = QLineEdit(self.cfg.get("game_args", ""))
        self.game_args_edit.setPlaceholderText(t("settings.game_args_hint"))
        self.game_args_edit.setMinimumWidth(0)
        self.game_args_edit.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed)
        gal.addWidget(self.game_args_edit)
        lay.addWidget(ga_grp)

        # ── 配置备份（round-83：导出/导入全局设置，跳过敏感字段）──
        bk_grp = QGroupBox(t("settings.cfg_backup"))
        bkl = QVBoxLayout(bk_grp)
        bkl.setSpacing(8)
        bk_hint = QLabel(t("settings.cfg_backup_hint"))
        bk_hint.setProperty("cls", "sub")
        bk_hint.setWordWrap(True)
        bkl.addWidget(bk_hint)
        bk_row = QHBoxLayout()
        ex_b = QPushButton(t("settings.cfg_export_btn"))
        im_b = QPushButton(t("settings.cfg_import_btn"))
        ex_b.clicked.connect(self._export_settings)
        im_b.clicked.connect(self._import_settings)
        bk_row.addWidget(ex_b)
        bk_row.addWidget(im_b)
        bk_row.addStretch(1)
        bkl.addLayout(bk_row)
        lay.addWidget(bk_grp)

        # ── Diagnostics ──
        diag_grp = QGroupBox(t("diag.title"))
        dgl = QVBoxLayout(diag_grp)
        dgl.addWidget(QLabel(t("diag.desc")))
        open_diag = QPushButton(t("diag.open"))
        open_diag.setProperty("cls", "accent")
        open_diag.setMinimumHeight(34)
        open_diag.clicked.connect(self._open_diagnostics)
        dgl.addWidget(open_diag)
        lay.addWidget(diag_grp)

        # ── Crash Analysis (P0 #3) ──
        crash_grp = QGroupBox(t("settings.sec_crash"))
        cgl = QVBoxLayout(crash_grp)
        cgl.setSpacing(8)
        cgl.addWidget(QLabel(t("crash.open_analyzer_desc")))
        open_crash = QPushButton(t("crash.open_analyzer"))
        open_crash.setProperty("cls", "accent")
        open_crash.setMinimumHeight(34)
        open_crash.clicked.connect(self._open_crash_analyzer)
        cgl.addWidget(open_crash)
        lay.addWidget(crash_grp)

        # ── 页面入口：控制台从左侧导航移除，改由此处进入（成就页已下线）──
        links_grp = QGroupBox(t("settings.page_links"))
        lkl = QVBoxLayout(links_grp)
        lkl.setSpacing(8)
        links_row = QHBoxLayout()
        open_con = QPushButton(t("settings.open_console"))
        open_con.setMinimumHeight(32)
        open_con.clicked.connect(lambda: self.open_page.emit("console"))
        links_row.addWidget(open_con)
        links_row.addStretch(1)
        lkl.addLayout(links_row)
        lay.addWidget(links_grp)

        # ── 启动器更新（round-161：签名清单 → 下载校验 → 自替换重启）──
        upd_grp = QGroupBox(t("settings.update"))
        upl = QVBoxLayout(upd_grp)
        upl.setSpacing(8)
        src_row = QHBoxLayout()
        src_row.setSpacing(8)
        src_row.addWidget(QLabel(t("settings.update_source")))
        self.update_source_edit = QLineEdit(self.cfg.get("update_manifest_url", ""))
        from .core.update_trust import GITHUB_MANIFEST_URL
        self.update_source_edit.setPlaceholderText(GITHUB_MANIFEST_URL)
        self.update_source_edit.setMinimumWidth(0)
        self.update_source_edit.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed)
        src_row.addWidget(self.update_source_edit, stretch=1)
        upl.addLayout(src_row)
        upl.addWidget(self._wrap_hint(t("settings.update_source_hint")))

        upd_row = QHBoxLayout()
        upd_row.setSpacing(8)
        self.update_status = QLabel(t("settings.update_idle"))
        self.update_status.setProperty("cls", "sub")
        self.update_status.setWordWrap(True)
        self.update_check_btn = QPushButton(t("settings.update_check"))
        self.update_check_btn.setMinimumHeight(32)
        self.update_check_btn.clicked.connect(self._check_update)
        self.update_download_btn = QPushButton(t("settings.update_download"))
        self.update_download_btn.setProperty("cls", "accent")
        self.update_download_btn.setMinimumHeight(32)
        self.update_download_btn.setVisible(False)
        self.update_download_btn.clicked.connect(self._start_update_download)
        self.update_cancel_btn = QPushButton(t("settings.update_cancel"))
        self.update_cancel_btn.setMinimumHeight(32)
        self.update_cancel_btn.setVisible(False)
        self.update_cancel_btn.clicked.connect(self._cancel_update)
        upd_row.addWidget(self.update_status, stretch=1)
        upd_row.addWidget(self.update_check_btn)
        upd_row.addWidget(self.update_download_btn)
        upd_row.addWidget(self.update_cancel_btn)
        upl.addLayout(upd_row)

        self.update_progress = QProgressBar()
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.setTextVisible(False)
        self.update_progress.setVisible(False)
        upl.addWidget(self.update_progress)
        lay.addWidget(upd_grp)

        # ── 关于 / 守则（置底）──
        about_grp = QGroupBox(t("settings.about"))
        al = QVBoxLayout(about_grp)
        ver_row = QHBoxLayout()
        ver_row.addWidget(QLabel(t("settings.version")))
        from .brand import APP_VERSION
        ver_row.addWidget(QLabel(APP_VERSION))
        ver_row.addStretch(1)
        al.addLayout(ver_row)

        legal_row = QHBoxLayout()
        legal_row.setSpacing(10)
        for key in ["privacy", "tos", "disclaimer"]:
            btn = QPushButton(t(f"settings.{key}"))
            btn.setProperty("cls", "link")
            btn.setMinimumHeight(30)
            btn.setMinimumWidth(80)
            btn.clicked.connect(lambda checked, k=key: self._open_legal(k))
            legal_row.addWidget(btn)
        legal_row.addStretch(1)
        al.addLayout(legal_row)

        # Reset tutorial
        reset_btn = QPushButton(t("settings.reset_tutorial"))
        reset_btn.setMinimumHeight(32)
        reset_btn.clicked.connect(self._reset_tutorial)
        al.addWidget(reset_btn)

        lay.addWidget(about_grp)
        lay.addStretch(1)
        return w

    # ═══════════════════════════════════════════════════════════════════════
    # ADVANCED PANEL (original numeric controls)
    # ═══════════════════════════════════════════════════════════════════════
    @staticmethod
    def _physical_memory_mb() -> int:
        """Physical RAM in MB via ctypes — no third-party deps (psutil etc).

        Windows: GlobalMemoryStatusEx.  Other OS / failure: conservative 16 GB.
        """
        try:
            if sys.platform == "win32":
                import ctypes
                from ctypes import wintypes
                class MEMORYSTATUSEX(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", wintypes.DWORD),
                        ("dwMemoryLoad", wintypes.DWORD),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                    ]
                m = MEMORYSTATUSEX()
                m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                    return int(m.ullTotalPhys // (1024 * 1024))
            return 16 * 1024
        except Exception:
            return 16 * 1024

    def _sync_ram_preset(self, *_):
        """滑块变化 → 命中预设则勾选，否则取消全部预设勾选。"""
        cur = self.ram.value()
        match = None
        for b in self.ram_btns.buttons():
            if getattr(b, "val", None) == cur:
                match = b
                break
        self.ram_btns.setExclusive(False)
        for b in self.ram_btns.buttons():
            b.setChecked(b is match)
        self.ram_btns.setExclusive(True)

    def _apply_ram_recommend(self):
        """round-262：按场景填推荐值到滑块，不改启动逻辑、不写盘。"""
        from .core.mem_recommend import describe, recommend
        scene = self._safe(
            lambda: self.ram_scene_combo.currentData() or "auto", "auto")
        plan = recommend(total_mb=self._physical_memory_mb(), scene=scene)
        self.ram.setValue(plan.mb)
        self.ram_reason_lbl.setText(
            t("inst.mem_plan", mb=plan.gb_label, reason=describe(plan, t)))

    # ── round-169 跨字段冲突提示（只说明优先级，不改任何配置语义）──────

    def _sync_behavior_hints(self, *_):
        """刷新「启动后自动最小化 / 托盘常驻 / 退出后命令」的行为说明。"""
        lbl = getattr(self, "behavior_note", None)
        if lbl is None:
            return
        try:
            close_on = bool(self.close_launch_chk.isChecked())
            tray_on = bool(self.tray_chk.isChecked())
        except RuntimeError:  # 控件已随重建销毁
            return
        cmd = ""
        try:
            edit = getattr(self, "exit_cmd_edit", None)
            cmd = (edit.text() if edit is not None
                   else str(self.cfg.get("exit_cmd", "") or "")).strip()
        except RuntimeError:
            cmd = str(self.cfg.get("exit_cmd", "") or "").strip()
        lines = []
        # 2026-11-06：自动隐藏不再依赖 tray_chk（托盘图标始终常驻），
        # 只要开启「启动后自动最小化」就该说明恢复/退出方式。
        if close_on:
            lines.append(t("settings.behavior_note_tray"))
        if close_on and cmd:
            lines.append(t("settings.behavior_note_exit_cmd"))
        lbl.setText("\n".join(lines))
        lbl.setVisible(bool(lines))

    def _sync_slim_hint(self, *_):
        """低配模式开启时提示哪些开关暂时被压制（偏好保留）。"""
        lbl = getattr(self, "slim_note", None)
        chk = getattr(self, "slim_chk", None)
        if lbl is None or chk is None:
            return
        try:
            lbl.setVisible(bool(chk.isChecked()))
        except RuntimeError:
            pass

    def _sync_java_hints(self, *_):
        """自动检测 Java 开启时，强制不兼容 Java 没有作用对象 → 禁用并说明。"""
        auto = getattr(self, "java_auto", None)
        force = getattr(self, "java_force", None)
        note = getattr(self, "java_force_note", None)
        if auto is None or force is None:
            return
        try:
            on = bool(auto.isChecked())
            force.setEnabled(not on)
            if note is not None:
                note.setVisible(on)
        except RuntimeError:
            pass

    # ── helpers ────────────────────────────────────────────────────────────

    def _browse_bgm_folder(self):
        from .win_rounded import pick_folder
        folder = pick_folder(self, t("settings.bgm_pick_folder"))
        if not folder:
            return
        added = 0
        for name in sorted(os.listdir(folder)):
            if name.lower().endswith((".mp3", ".ogg", ".wav", ".flac", ".m4a")):
                self.bgm_list.addItem(os.path.join(folder, name))
                added += 1
        if added:
            from .win_rounded import info
            info(self, t("settings.bgm"), t("settings.bgm_folder_added", n=added))

    def _clear_bgm_files(self):
        self.bgm_list.clear()

    def _apply_dot_style(self, dot: QPushButton):
        """Apply a visible selection ring: dark border guarantees visibility on any theme.

        Uses a dark (#1F2937) 3px border for selected state — visible on both light
        and dark themes regardless of the accent color.
        """
        if dot._is_selected:
            dot.setStyleSheet(
                f"QPushButton {{ background: {dot.color_hex}; border-radius: 12px; "
                f"border: 3px solid #1F2937; }}"
                f"QPushButton:hover {{ border: 3px solid #1F2937; }}"
            )
        else:
            dot.setStyleSheet(
                f"QPushButton {{ background: {dot.color_hex}; border-radius: 12px; "
                f"border: 2px solid transparent; }}"
                f"QPushButton:hover {{ border: 2px solid #9CA3AF; }}"
            )

    # ── 换肤收口（round-243）────────────────────────────────────────
    # 以前每个入口都是「set_xxx() + apply_qss()」各写一遍，于是：
    #   ① 没有过渡，整窗瞬间换色（"外观更改卡顿"就是这一下的视觉跳变，
    #      实测 QSS 编译 0~2ms、重绘 4~8ms，Qt 一点都不慢，是"跳"不是"卡"）；
    #   ② 5 处各写一遍，漏一处就出「设置页换了、别的页没换」的不一致。
    # 现在统一走主窗 retheme()：先盖一张当前画面，换完再淡出。
    def _retheme(self, **kw):
        win = self._window
        if win is not None and hasattr(win, "retheme"):
            win.retheme(**kw)
            return
        # 回退：没挂在主窗上（独立预览 / 探针 / 单元测试）就直接换，行为不变。
        from .theme import (apply_qss, apply_theme_pack, find_theme_pack,
                            set_accent_color, set_theme_mode)
        if "pack" in kw:
            p = kw["pack"]
            apply_theme_pack(p if isinstance(p, dict)
                             else (find_theme_pack(p) if p else None))
        if kw.get("mode"):
            set_theme_mode(kw["mode"])
        if kw.get("accent"):
            set_accent_color(kw["accent"])
        apply_qss(now=True)

    def _pick_color(self, hex_color: str):
        """Preset color dot clicked — apply immediately."""
        from .achievements import achievements as _ach
        _ach.unlock("first_theme")
        self._selected_color = hex_color
        for dot in self.color_btns:
            dot._is_selected = (dot.color_hex == hex_color)
            self._apply_dot_style(dot)
        # Apply accent color globally so user sees the change instantly
        self._retheme(accent=hex_color)

    def _pick_color_custom(self):
        c = dark_color(self, self._custom_color or "#3B82F6")
        if c:
            self._selected_color = c
            self._custom_color = c
            for dot in self.color_btns:
                dot._is_selected = False
                self._apply_dot_style(dot)
            self._retheme(accent=c)

    def _browse_wallpaper(self):
        """Open file picker filtered by the currently selected wallpaper mode."""
        from .wallpaper import guess_mode

        # Determine which mode is selected → choose appropriate filter
        checked = self.wp_modes.checkedButton()
        mode = checked.wp_mode if checked else "image"

        filters = {
            "image": "Images (*.png *.jpg *.jpeg *.webp *.bmp);;All Files (*)",
            "gif":   "Animated (*.gif *.webp);;All Files (*)",
            "video": "Video (*.mp4 *.webm *.mkv);;All Files (*)",
        }
        title_map = {
            "image": t("settings.wp_browse_image"),
            "gif":   t("settings.wp_browse_gif"),
            "video": t("settings.wp_browse_video"),
        }

        filt = filters.get(mode, filters["image"])
        title = title_map.get(mode, t("settings.wp_browse_image"))

        # "version" mode also browses for a still image, but keeps the mode
        # so the image acts as an override on top of the version theme.
        if mode in ("none", "solid", "version"):
            mode = "image"
            filt = filters["image"]
            title = title_map["image"]

        path = pick_files(self, title, "", filt)
        if path:
            self.cfg["wallpaper_image"] = path
            # In version mode keep the mode; otherwise auto-detect from extension.
            if checked and getattr(checked, "wp_mode", None) != "version":
                self.cfg["wallpaper_mode"] = guess_mode(path)
                for rb in self.wp_modes.buttons():
                    if rb.wp_mode == self.cfg["wallpaper_mode"]:
                        rb.setChecked(True)
            # Preview immediately on home page
            try:
                from .main_window import MainWindow
                parent = self.parent()
                if isinstance(parent, MainWindow) and hasattr(parent, 'home'):
                    parent.home._apply_wallpaper(version_id=parent._current_version_id())
            except Exception:
                pass

    # ── round-136 品牌自定义：标志图 / 启动页背景图 ─────────────────────
    _BRAND_IMAGE_FILTER = (
        "Images (*.png *.jpg *.jpeg *.bmp *.webp *.svg *.ico);;All Files (*)"
    )

    def _browse_brand_logo(self):
        """Pick a custom logo image (titlebar + window icon + splash logo)."""
        path = pick_files(self, t("settings.brand_logo_pick"), "",
                          self._BRAND_IMAGE_FILTER)
        if path:
            self.brand_logo_path.setText(path)
            self._refresh_brand_logo_preview()

    def _clear_brand_logo(self):
        self.brand_logo_path.clear()
        self._refresh_brand_logo_preview()

    def _refresh_brand_logo_preview(self):
        """Show a thumbnail of the picked logo (or the built-in one)."""
        lbl = getattr(self, "brand_logo_preview", None)
        if lbl is None:
            return
        pm = brand_custom.load_pixmap(
            brand_custom.custom_logo_path({"custom_logo_path":
                                          self.brand_logo_path.text().strip()}),
            40)
        if pm is None:
            lbl.clear()
            lbl.setText("—")
            return
        lbl.setText("")
        lbl.setPixmap(pm)

    def _browse_splash_bg(self):
        """Pick the splash screen background image."""
        path = pick_files(self, t("settings.splash_bg"), "",
                          self._BRAND_IMAGE_FILTER)
        if path:
            self.splash_bg_edit.setText(path)

    def _clear_splash_bg(self):
        self.splash_bg_edit.clear()

    def _browse_bgm(self):
        from .core.sound import AUDIO_FILTER
        path = pick_files(
            self, t("settings.bgm_browse_title"), "",
            AUDIO_FILTER,
        )
        if path:
            self.bgm_file.setText(path)

    def _preview_bgm(self):
        from .core.sound import music
        p = self.bgm_file.text().strip()
        if p:
            music().play(p, self.bgm_vol.value() / 100.0)
        else:
            info(self, t("settings.bgm"), t("settings.bgm_file"))

    def _reset_bgm(self):
        self.bgm_file.clear()
        self.bgm_on.setChecked(False)

    def _browse_sfx(self, key: str, le: QLineEdit):
        from .core.sound import AUDIO_FILTER
        path = pick_files(
            self, t("settings.bgm_browse_title"), "",
            AUDIO_FILTER,
        )
        if path:
            le.setText(path)

    # ═══════════════════════════════════════════════════════════════════════
    # round-161 UPDATE FLOW
    #   check (signed manifest) → confirm → download+verify → write helper →
    #   launch helper → quit. The helper waits for our PID and swaps the exe.
    # ═══════════════════════════════════════════════════════════════════════
    @staticmethod
    def _update_check_job(url):
        from .core import update_trust as upd
        try:
            return ("ok", upd.check_for_update(manifest_url=url or None))
        except upd.TrustError as exc:
            return ("trust", exc.code)
        except Exception:  # noqa: BLE001 - surfaced without leaking details
            return ("error", "")

    @staticmethod
    def _update_download_job(manifest, cancel_evt, emit):
        from .core import update_install as upd_i, update_trust as upd
        try:
            path = upd_i.download_update(
                manifest, progress=emit, cancel=cancel_evt.is_set)
            script = upd_i.write_upgrade_script(manifest, path)
            return ("ok", script)
        except upd_i.UpdateCancelled:
            return ("cancelled",)
        except upd.TrustError as exc:
            return ("trust", exc.code)
        except Exception:  # noqa: BLE001
            return ("error", "")

    @staticmethod
    def _update_error_text(code):
        key = _UPDATE_ERROR_KEYS.get(code or "")
        return t(key) if key else t("settings.update_err_other", code=code or "?")

    def _reset_update_ui(self):
        self.update_progress.setVisible(False)
        self.update_progress.setValue(0)
        self.update_cancel_btn.setVisible(False)
        self.update_cancel_btn.setEnabled(True)
        self.update_check_btn.setEnabled(True)
        self.update_download_btn.setEnabled(True)

    def _check_update(self):
        from . import effects
        if effects.GAME_RUNNING:
            warn(self, t("settings.update"), t("settings.update_running"))
            return
        if self._update_worker is not None and self._update_worker.isRunning():
            return
        url = self.update_source_edit.text().strip()
        self.update_status.setText(t("settings.update_checking"))
        self.update_check_btn.setEnabled(False)
        self.update_download_btn.setVisible(False)
        w = Worker(self._update_check_job, url)
        w.finished.connect(self._on_update_checked)
        w.error.connect(self._on_update_worker_error)
        self._update_worker = w
        w.start()

    def _on_update_checked(self, result):
        self._update_worker = None
        self.update_check_btn.setEnabled(True)
        kind = result[0] if isinstance(result, tuple) and result else "error"
        if kind != "ok":
            code = result[1] if len(result) > 1 else ""
            self.update_status.setText(self._update_error_text(code))
            return
        check = result[1]
        manifest = getattr(check, "manifest", None)
        if getattr(check, "status", "") == "current":
            self._update_manifest = manifest
            self.update_status.setText(
                t("settings.update_latest", version=manifest.version))
            self.update_download_btn.setVisible(False)
            return
        self._update_manifest = manifest
        self.update_status.setText(
            t("settings.update_found", version=manifest.version))
        self.update_download_btn.setVisible(True)
        self.update_download_btn.setEnabled(True)

    def _start_update_download(self):
        m = self._update_manifest
        if m is None:
            return
        from . import effects
        if effects.GAME_RUNNING:
            warn(self, t("settings.update"), t("settings.update_running"))
            return
        if not getattr(sys, "frozen", False):
            warn(self, t("settings.update"), t("settings.update_dev_only"))
            return
        notes = "\n".join("· " + n for n in m.notes) or t("settings.update_no_notes")
        if not confirm(self, t("settings.update_confirm_title"),
                       t("settings.update_confirm_text", version=m.version), notes):
            return
        self._update_cancel_evt = threading.Event()
        self.update_progress.setVisible(True)
        self.update_progress.setValue(0)
        self.update_status.setText(t("settings.update_downloading", percent=0))
        self.update_check_btn.setEnabled(False)
        self.update_download_btn.setEnabled(False)
        self.update_cancel_btn.setVisible(True)
        self.update_cancel_btn.setEnabled(True)
        w = Worker(self._update_download_job, m, self._update_cancel_evt,
                   self.update_progress_sig.emit)
        w.finished.connect(self._on_update_downloaded)
        w.error.connect(self._on_update_worker_error)
        self._update_worker = w
        w.start()

    def _on_update_progress(self, received, total):
        pct = int(received * 100.0 / total) if total else 0
        pct = max(0, min(100, pct))
        self.update_progress.setValue(pct)
        self.update_status.setText(t("settings.update_downloading", percent=pct))

    def _cancel_update(self):
        if self._update_cancel_evt is not None:
            self._update_cancel_evt.set()
            self.update_cancel_btn.setEnabled(False)
            self.update_status.setText(t("settings.update_cancelling"))

    def _on_update_downloaded(self, result):
        self._update_worker = None
        self._update_cancel_evt = None
        kind = result[0] if isinstance(result, tuple) and result else "error"
        if kind != "ok":
            self._reset_update_ui()
            if kind == "cancelled":
                self.update_status.setText(t("settings.update_cancelled"))
            else:
                code = result[1] if len(result) > 1 else ""
                self.update_status.setText(self._update_error_text(code))
            return

        # 更新源等设置随进程重启才生效 → 先落盘再做替换。
        try:
            self._sync_ui_to_cfg()
            save_config(self.cfg)
        except Exception as _e:  # noqa: BLE001 - 写盘失败必须中止升级
            self._reset_update_ui()
            warn(self, t("settings.update"),
                 t("settings.update_save_failed", err=str(_e)))
            return
        self.update_status.setText(t("settings.update_restarting"))
        self.update_progress.setValue(100)
        from .core import update_install as upd_i, update_trust as upd
        try:
            upd_i.launch_upgrade_helper(result[1])
        except upd.TrustError as exc:
            try:
                upd_i.clear_pending_notes()
            except Exception:  # noqa: BLE001
                pass
            self._reset_update_ui()
            self.update_status.setText(self._update_error_text(exc.code))
            warn(self, t("settings.update"), self._update_error_text(exc.code))
            return
        QTimer.singleShot(300, QApplication.quit)

    def _on_update_worker_error(self, error_text):
        self._update_worker = None
        self._update_cancel_evt = None
        self._reset_update_ui()
        self.update_status.setText(
            t("settings.update_err_other", code=(error_text or "?")[:40]))

    def _open_legal(self, key: str):
        """Open privacy / TOS / disclaimer — show a simple text dialog.

        round-162：正文收敛到 ``src/terms.py``（与启动条款门禁共用一份，
        改条款只需改一处并 bump ``TERMS_VERSION``）。
        """
        from . import terms
        info(self, t(f"settings.{key}"), terms.legal_text(key))

    def _reset_tutorial(self):
        # round-103 修复「重置新手教程」点了无反应：教程开关自 round-45 起改为
        # 显式 flag 文件 onboarding_done.flag（见 onboarding.should_show_onboarding），
        # launch_count.txt 已不再参与判定——旧实现删 count 文件是空操作，且文件
        # 不存在时连提示都不弹。改为直接清 flag（函数内导入避免与 onboarding 循环依赖）。
        from .onboarding import reset_onboarding
        reset_onboarding()
        info(self, t("settings.reset_tutorial"),
            t("settings.reset_tutorial_done"))

    def _build_java_group(self) -> QWidget:
        """round-46：Java 设置独立分区（设置页左菜单「Java」）。

        从原「高级设置」里提取：Java 管理单独成区，不再埋在设置项里。
        卡片化美化：顶部自动/手动+路径 + 已知 Java 列表卡片。
        """
        # 顶层卡片容器（外边距+背景）
        wrap = QWidget()
        vl = QVBoxLayout(wrap)
        vl.setContentsMargins(24, 20, 24, 24)
        vl.setSpacing(14)

        # 卡片 1：Java 运行时选择（自动/手动模式 + 路径）
        card_sel = QGroupBox(t("settings.java"))
        sl = QVBoxLayout(card_sel)
        sl.setContentsMargins(16, 18, 16, 16)
        sl.setSpacing(10)

        self.java_auto = QCheckBox(t("settings.java_auto"))
        self.java_auto.setChecked(bool(self.cfg["java_auto"]))
        sl.addWidget(self.java_auto)

        self.java_force = QCheckBox(t("settings.java_force"))
        self.java_force.setChecked(bool(self.cfg.get("java_force_incompatible", False)))
        sl.addWidget(self.java_force)
        force_hint = QLabel(t("settings.java_force_hint"))
        force_hint.setWordWrap(True)
        force_hint.setProperty("cls", "sub")
        sl.addWidget(force_hint)
        # round-169：自动检测开启时 path 由 select_java 决定，强制开关没有作用
        # 对象 → 禁用并说明，避免两个互斥语义的选项同时"有效"。
        self.java_force_note = QLabel(t("settings.java_force_inert"))
        self.java_force_note.setWordWrap(True)
        self.java_force_note.setProperty("cls", "sub")
        self.java_force_note.setObjectName("java_force_note")
        sl.addWidget(self.java_force_note)
        self.java_auto.toggled.connect(self._sync_java_hints)
        self._sync_java_hints()

        row = QHBoxLayout()
        row.setSpacing(8)
        self.java_path = QLineEdit(self.cfg["java_path"])
        self.java_path.setPlaceholderText(t("settings.java_path"))
        browse = QPushButton(t("settings.browse"))
        browse.setProperty("cls", "secondary")
        browse.clicked.connect(self._browse_java)
        detect = QPushButton(t("settings.detect"))
        detect.setProperty("cls", "secondary")
        detect.clicked.connect(self._detect_java)
        row.addWidget(self.java_path, stretch=1)
        row.addWidget(browse)
        row.addWidget(detect)
        sl.addLayout(row)
        vl.addWidget(card_sel)

        # 卡片 2：已识别的 Java 列表
        card_list = QGroupBox(t("settings.java_quick_label"))
        ll = QVBoxLayout(card_list)
        ll.setContentsMargins(16, 18, 16, 16)
        ll.setSpacing(8)
        self.java_quick_list = QWidget()
        qlay = QVBoxLayout(self.java_quick_list)
        qlay.setContentsMargins(0, 0, 0, 0)
        qlay.setSpacing(4)
        ll.addWidget(self.java_quick_list)
        # round-251：scan 完成前先放空状态提示——否则打开设置页到扫描
        # 完成这 1-2 秒内是一大块空白，容易被误认为功能坏了。
        _hint = QLabel(t("settings.java_quick_empty"))
        _hint.setProperty("cls", "sub")
        qlay.addWidget(_hint)
        # round-46：scan_javas() 扫注册表可能 1-2 秒，
        # 改为 Worker 后台线程执行，完成后更新 UI。
        self._java_scan_worker = Worker(scan_javas)
        self._java_scan_worker.finished.connect(self._on_java_scan_done)
        self._java_scan_worker.start()
        vl.addWidget(card_list, stretch=1)

        # 底部：管理按钮（round-197：内嵌展开，不再弹窗）
        manage_row = QHBoxLayout()
        manage_btn = QPushButton(t("settings.java_manage"))
        manage_btn.setProperty("cls", "accent")
        manage_btn.setMinimumHeight(34)
        manage_btn.clicked.connect(self._open_java_manager)
        self._java_toggle_btn = manage_btn
        manage_row.addStretch(1)
        manage_row.addWidget(manage_btn)
        vl.addLayout(manage_row)

        # 内嵌 Java 管理面板的宿主（默认空，点了按钮才放面板进去）
        self._java_host = QWidget()
        self._java_host.setLayout(QVBoxLayout())
        self._java_host.layout().setContentsMargins(0, 0, 0, 0)
        vl.addWidget(self._java_host)
        self._java_panel = None

        return wrap

    def _browse_java(self):
        path = pick_files(
            self, t("settings.java_browse_title"), "", "Java (*.exe)"
        )
        if path:
            self.java_path.setText(path)
            self.java_auto.setChecked(False)
            self._refresh_java_quick_list()

    def _on_mirror_speedtest(self):
        """round-79b：测速选优——后台 HEAD 两源，完成自动勾选最快源。"""
        if getattr(self, "_mirror_testing", False):
            return
        self._mirror_testing = True
        self.mirror_test_btn.setEnabled(False)
        self.mirror_test_lbl.setText(t("settings.mirror_speedtesting"))
        from . import net_api
        self._mirror_worker = Worker(net_api.mirror_latencies)
        self._mirror_worker.finished.connect(self._finish_mirror_test)
        self._mirror_worker.start()

    def _finish_mirror_test(self, res: dict):
        """round-79b：测速完成——展示结果并勾选最快源。"""
        try:
            o = res.get("official")
            b = res.get("bmclapi")

            def _fmt(v):
                return f"{v:.0f}ms" if v is not None else "\u2014"

            best = None
            for key, ms in (("official", o), ("bmclapi", b)):
                if ms is not None and (best is None or ms < best[1]):
                    best = (key, ms)
            text = ("  ·  ").join([
                f"{t('settings.mirror_lbl_official')} {_fmt(o)}",
                f"{t('settings.mirror_lbl_bmclapi')} {_fmt(b)}",
            ])
            if best:
                for rb in self.mirror_btns.buttons():
                    if getattr(rb, "mirror_key", None) == best[0]:
                        rb.setChecked(True)
                        break
                text += f"   \u2192  {t('settings.mirror_recommend')}"
            self.mirror_test_lbl.setText(text)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self.mirror_test_btn.setEnabled(True)
            self._mirror_testing = False

    def _on_java_scan_done(self, entries: list):
        """Slot called on main thread when the background Java scan finishes."""
        self._refresh_java_quick_list_with(entries)

    def _refresh_java_quick_list(self):
        """Rebuild the "快速选择" Java list — called when user triggers a manual
        refresh (e.g. after browsing for a Java). Uses a Worker to avoid blocking.
        """
        self._java_scan_worker = Worker(scan_javas)
        self._java_scan_worker.finished.connect(self._on_java_scan_done)
        self._java_scan_worker.start()

    def _refresh_java_quick_list_with(self, entries: list):
        """Populate the Java quick list from pre-scanned entries (on main thread).

        Each row: Java major + version + path + "使用" button. One click
        sets the path + disables auto-select. Mirrors mainstream launchers' quick-pick UX.
        """
        # Tear down previous rows
        qlay = self.java_quick_list.layout()
        while qlay.count():
            item = qlay.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)
                w.deleteLater()
        if not entries:
            empty = QLabel(t("settings.java_quick_empty"))
            empty.setProperty("cls", "sub")
            qlay.addWidget(empty)
            return
        # Prefer major ≥ 8, then sort by major desc (newest first) then path
        entries.sort(key=lambda e: (-(e.get("major") or 0), e.get("path", "")))
        cur_norm = os.path.normcase(self.java_path.text().strip()) if self.java_path.text().strip() else ""
        for entry in entries:
            row = RoundedCard(radius=6)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 6, 10, 6)
            rl.setSpacing(10)
            major = entry.get("major", 0) or 0
            known = major > 0
            ver = entry.get("version") or (f"Java {major}" if known else t("javamgr.version_unknown"))
            major_badge = QLabel(f"Java {major}" if known else t("javamgr.version_unknown"))
            major_badge.setStyleSheet(
                f"QLabel {{ background:{with_alpha(COLORS['accent'] if known else COLORS['danger'], 0x22)};"
                f" color:{COLORS['accent'] if known else COLORS['danger']};"
                f" border-radius:4px; padding:1px 7px; font-size:11px; font-weight:600; }}"
            )
            rl.addWidget(major_badge)
            info = QVBoxLayout()
            info.setSpacing(0)
            v_lbl = QLabel(ver)
            v_lbl.setProperty("cls", "sub")
            v_lbl.setStyleSheet("font-size:12px;")
            p_lbl = QLabel(entry.get("path", ""))
            p_lbl.setProperty("cls", "sub")
            p_lbl.setStyleSheet("font-size:11px; opacity:0.7;")
            p_lbl.setWordWrap(True)
            p_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            info.addWidget(v_lbl)
            info.addWidget(p_lbl)
            # 未知版本的 Java：提示玩家不建议使用（可能是精简 JDK/破损/AI 生成）
            if not known:
                from .ui_kit import state_pix
                warn_box = QWidget()
                wl = QHBoxLayout(warn_box)
                wl.setContentsMargins(0, 0, 0, 0)
                wl.setSpacing(6)
                wi = QLabel()
                wi.setPixmap(state_pix("warn", COLORS["danger"], 14))
                wi.setFixedSize(15, 15)
                wt = QLabel(t("javamgr.not_recommended"))
                wt.setStyleSheet(
                    f"font-size:11px; color:{COLORS['danger']};")
                wt.setWordWrap(True)
                wl.addWidget(wi, 0, Qt.AlignTop)
                wl.addWidget(wt, 1)
                info.addWidget(warn_box)
            rl.addLayout(info, stretch=1)
            use_btn = QPushButton(t("javamgr.use_this"))
            use_btn.setMinimumHeight(28)
            path = entry.get("path", "")
            is_current = bool(cur_norm) and os.path.normcase(path) == cur_norm
            if is_current:
                use_btn.setEnabled(False)
                use_btn.setText(t("javamgr.in_use"))
            else:
                use_btn.clicked.connect(lambda _c=False, p=path: self._use_java_row(p))
            rl.addWidget(use_btn)
            qlay.addWidget(row)

    def _use_java_row(self, path: str):
        """Quick-pick: set the chosen path + disable auto-select + refresh."""
        self.java_path.setText(path)
        self.java_auto.setChecked(False)
        self._refresh_java_quick_list()

    # ── proxy helpers ──
    def _proxy_is(self, key: str) -> bool:
        v = self.cfg.get("download_proxy", "")
        if key == "none":
            return v == "none"
        if key == "system":
            return v == "" or v == "system"
        if key == "custom":
            return isinstance(v, str) and "://" in v
        return False

    def _on_proxy_toggle(self, *_):
        checked = self.proxy_btns.checkedButton()
        if checked is None:
            return
        key = checked.proxy_key
        if key == "custom":
            self.proxy_edit.setEnabled(True)
            if not self.proxy_edit.text().strip():
                self.proxy_edit.setFocus()
        else:
            self.proxy_edit.setEnabled(False)
            if key == "none":
                self.proxy_edit.clear()

    def _on_theme_toggle(self, rb):
        """Live-preview theme change when user clicks light/dark radio."""
        if rb is None or not hasattr(rb, "theme_mode_val"):
            return
        self._retheme(mode=rb.theme_mode_val)

    def _on_topmost_toggle(self, on: bool):
        """Live 窗口置顶开关（round-79b）：即时让主窗置顶/取消置顶。"""
        win = self._window
        if win is not None:
            try:
                win.apply_topmost(on)
            except Exception:  # noqa: BLE001 - 个别平台不支持时不打扰
                pass

    # round-107：毛玻璃 / 透底 / 流光 三个 live 开关随对应设置项一并移除——
    # 它们现在是可选模块，模块安装/卸载时由 modules.apply_effect_module 统一重应用。

    def _on_opacity_changed(self, val: int):
        """Live 应用全局透明度（round-49）。"""
        from .effects import set_window_opacity
        try:
            self.opacity_lbl.setText(f"{val}%")
            win = self._window
            if win is not None:
                set_window_opacity(win, val / 100.0)
        except Exception:  # noqa: BLE001
            pass

    # ── theme packs (direction C: player-customizable token overrides) ──
    def _reload_pack_combo(self):
        from .theme import list_theme_packs, get_active_theme_pack_id
        self._packs = list_theme_packs()
        self.pack_combo.blockSignals(True)
        self.pack_combo.clear()
        self.pack_combo.addItem(t("settings.theme_pack_none"), "")
        for p in self._packs:
            label = p.get("name") or p.get("id", "?")
            self.pack_combo.addItem(label, p.get("id", ""))
        active = get_active_theme_pack_id()
        idx = 0
        for i, p in enumerate(self._packs, start=1):
            if p.get("id") == active:
                idx = i
                break
        self.pack_combo.setCurrentIndex(idx)
        self.pack_combo.blockSignals(False)

    def _on_pack_changed(self, _idx: int):
        """Live-apply the selected theme pack (none = built-in theme)."""
        pack_id = self.pack_combo.currentData() or ""
        self._retheme(pack=pack_id)
        from .achievements import achievements as _ach
        _ach.unlock("first_theme")

    def _import_theme_pack(self):
        from .theme import import_theme_pack_file
        from .win_rounded import pick_files, warn
        path = pick_files(self, t("settings.theme_pack_import_title"), "", "主题包 (*.json)")
        if not path:
            return
        try:
            pack = import_theme_pack_file(path)
        except Exception as e:
            warn(self, t("settings.theme_pack_import_fail"), str(e))
            return
        # 传 dict：刚导入的包可能还没进 list_theme_packs() 的缓存，按 id 反查会落空
        self._retheme(pack=pack)
        self._reload_pack_combo()
        # select the imported pack
        for i, p in enumerate(self._packs, start=1):
            if p.get("id") == pack.get("id"):
                self.pack_combo.setCurrentIndex(i)
                break

    def _export_settings(self):
        """round-83 设置导出：收集当前 UI 值 → JSON（跳过敏感字段）保存。"""
        from .win_rounded import pick_folder, warn, info
        dlg_dir = pick_folder(self, t("settings.cfg_export_title"))
        if not dlg_dir:
            return
        try:
            self._sync_ui_to_cfg()
        except Exception:  # noqa: BLE001 - 收集失败仍可导出已持久化档
            pass
        target = dict(self.cfg)
        for k in _SENSITIVE_CFG_KEYS:
            target.pop(k, None)
        import time as _time
        dest = os.path.join(dlg_dir, f"ac-config-{_time.strftime('%Y%m%d-%H%M%S')}.json")
        try:
            with open(dest, "w", encoding="utf-8") as f:
                json.dump(target, f, ensure_ascii=False, indent=2)
        except OSError as e:
            warn(self, t("settings.cfg_export_fail"), str(e))
            return
        info(self, t("settings.cfg_export"), t("settings.cfg_export_done", path=dest))

    def _import_settings(self):
        """round-83 设置导入：读 JSON → 仅合并已知键 → 写回并重建设置页/外观。"""
        from .win_rounded import pick_files, warn, info
        path = pick_files(self, t("settings.cfg_import_title"), "", "配置文件 (*.json)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("bad config payload")
        except Exception as e:  # noqa: BLE001
            warn(self, t("settings.cfg_import_fail", err=str(e)),
                 t("settings.cfg_import_hint"))
            return
        # 只取已知键（防脏 json 塞入未知字段污染 cfg）；敏感键一律不还原。
        # round-226：还要挡类型污染 —— 外部 json 把 ram_mb 写成字符串会一路
        # 写进配置，int/str 混用会把启动链路搞坏。
        n = 0
        skipped = 0
        for k, default in _DEFAULTS.items():
            if k in _SENSITIVE_CFG_KEYS:
                continue
            if k not in data or data[k] is None:
                continue
            v = data[k]
            if isinstance(default, bool):
                ok = isinstance(v, bool)
            elif isinstance(default, int):
                ok = isinstance(v, int) and not isinstance(v, bool)
            elif isinstance(default, float):
                ok = isinstance(v, (int, float)) and not isinstance(v, bool)
            elif isinstance(default, str):
                ok = isinstance(v, str)
            elif isinstance(default, (list, tuple)):
                ok = isinstance(v, (list, tuple))
            else:
                ok = True
            if not ok:
                skipped += 1
                continue
            self.cfg[k] = v
            n += 1
        save_config(self.cfg)
        # 重建设置页（控件取新值）并即时套用外观
        try:
            self._rebuild()
            from .theme import set_theme_mode, set_accent_color, apply_qss, set_frosted
            set_frosted(self.cfg.get("frosted_theme", False))
            set_theme_mode(self.cfg.get("theme_mode", "light"))
            set_accent_color(self.cfg.get("accent_color", "#7C3AED"))
            apply_qss()
        except Exception as _e:  # noqa: BLE001 - 外观失败不阻断导入本身
            warn(self, t("settings.cfg_import"),
                 t("settings.cfg_import_appearance_failed", err=str(_e)))
            return
        msg = t("settings.cfg_import_done", n=n)
        if skipped:
            msg += "\n" + t("settings.cfg_import_type_skipped", n=skipped)
        info(self, t("settings.cfg_import"), msg)

    def _clear_cache(self):
        """清理下载/图标缓存（不删配置与实例数据）。round-42 / round-276 F-025。"""
        from .paths import get_data_dir
        from .worker import Worker
        from .win_rounded import warn
        if getattr(self, "_clearing_cache", False):
            return
        self._clearing_cache = True
        btn = getattr(self, "clear_cache_btn", None)
        if btn is not None:
            btn.setEnabled(False)
        w = Worker(_do_clear_cache, get_data_dir())

        def _done(freed: int):
            self._clearing_cache = False
            if btn is not None:
                btn.setEnabled(True)
            info(self, t("settings.clear_cache"),
                 t("settings.clear_cache_done", mb=freed / 1024 / 1024))

        def _err(msg: str):
            self._clearing_cache = False
            if btn is not None:
                btn.setEnabled(True)
            warn(self, t("settings.clear_cache"), msg)

        w.finished.connect(_done)
        w.error.connect(_err)
        self._cache_worker = w
        w.start()

    def _export_theme_pack(self):
        from .theme import find_theme_pack, export_theme_pack
        from .win_rounded import pick_folder, warn
        pack_id = self.pack_combo.currentData() or ""
        if not pack_id:
            return
        pack = find_theme_pack(pack_id)
        if not pack:
            return
        d = pick_folder(self, t("settings.theme_pack_export_title"))
        if not d:
            return
        import os
        dest = os.path.join(d, f"{pack['id']}.json")
        try:
            export_theme_pack(pack, dest)
        except OSError as e:
            warn(self, t("settings.theme_pack_export_fail"), str(e))

    def _detect_java(self):
        # The single-Java find_java() is replaced by the full manager, which
        # auto-scans the entire machine on open (system / portable / other
        # launchers / AC's own copies). So "detect" now reveals every Java.
        self._open_java_manager()

    def _open_java_manager(self):
        """展开/收起内嵌的 Java 管理面板（round-197）。

        原来这里是弹窗，而且**三个入口**都能打开它（实例页 / 设置页 / 崩溃分析
        里）—— 同一功能三个入口 + 都是窗口。现在：
        * 设置页：内嵌 JavaManagerPanel，就地展开；
        * 实例页 / 崩溃分析：改为跳到设置页的 Java 分区
          （主窗口本来就有 ``_select_settings_section``）。
        """
        panel = getattr(self, "_java_panel", None)
        if panel is not None:
            # 已展开 → 收起
            panel.setVisible(False)
            self._java_toggle_btn.setText(t("settings.java_manage"))
            return
        from .java_manager_dialog import JavaManagerPanel
        panel = JavaManagerPanel(self,
                                current_path=self.java_path.text().strip())
        panel.closed.connect(self._on_java_panel_closed)
        # 选中一个运行时 → 写回路径
        panel.selectedChanged.connect(self._on_java_selected)
        self._java_panel = panel
        host = getattr(self, "_java_host", None)
        if host is not None:
            lay = host.layout()
            if lay is None:
                lay = QVBoxLayout(host)
                lay.setContentsMargins(0, 0, 0, 0)
                lay.setSpacing(8)
            lay.addWidget(panel)
        panel.setVisible(True)
        self._java_toggle_btn.setText(t("common.close"))

    def _on_java_panel_closed(self) -> None:
        panel = getattr(self, "_java_panel", None)
        if panel is not None:
            panel.setVisible(False)
        btn = getattr(self, "_java_toggle_btn", None)
        if btn is not None:
            btn.setText(t("settings.java_manage"))

    def _on_java_selected(self, path: str) -> None:
        """Java 管理里选了运行时 → 写回路径框。"""
        if path:
            self.java_path.setText(path)
            self.java_auto.setChecked(False)

    def _download_authlib(self):
        self.authlib_dl.setEnabled(False)
        self.authlib_dl.setText(t("settings.authlib_downloading"))
        path = self.authlib.text().strip() or None
        # 必须存 self 引用！Worker 是 QThread，如果只用局部变量 w，
        # 函数返回后 Python GC 销毁 QThread（线程仍在跑）→ 闪退。
        # （否则设置页第三方皮肤站 jar 下载按钮点击后闪退）
        self._authlib_worker = Worker(authlib_dl.ensure_authlib, path)

        def _done(p):
            self.authlib_dl.setEnabled(True)
            self.authlib_dl.setText(t("settings.authlib_download"))
            if p:
                self.authlib.setText(p)
                info(self, t("settings.authlib_title"), t("settings.authlib_ok", p=p))
            else:
                warn(self, t("settings.authlib_title"), t("settings.authlib_fail"))

        self._authlib_worker.finished.connect(_done)
        self._authlib_worker.error.connect(lambda _e: _done(None))
        self._authlib_worker.start()

    def _browse_sound(self):
        path = pick_files(
            self, t("settings.sound_browse_title"),
            "", t("settings.sound_filter"),
        )
        if path:
            self.sound_file.setText(path)

    def _preview_sound(self):
        from .core.sound import SoundPlayer, ensure_default_exists
        f = self.sound_file.text().strip() or ensure_default_exists()
        # round-40 P3 泄漏修复：复用实例而不是每次新建 QMediaPlayer
        # （之前反复点预览累积未释放的 SoundPlayer）
        if getattr(self, "_preview_player", None) is None:
            self._preview_player = SoundPlayer(self)
        self._preview_player.play(f, self.sound_vol.value() / 100.0)

    def _reset_sound(self):
        self.sound_file.clear()
        info(self, t("settings.sound"), t("settings.sound_reset_ok"))

    def _open_diagnostics(self):
        from .diagnostics_dialog import DiagnosticsDialog
        DiagnosticsDialog(self).exec()

    def _open_crash_analyzer(self):
        """Open CrashAnalyzerDialog for the current instance (P0 #3)."""
        from .crash_dialog import CrashAnalyzerDialog
        from .instances import manager as inst_mgr
        inst = inst_mgr().current()
        CrashAnalyzerDialog(inst=inst, parent=self).exec()

    # ── save ───────────────────────────────────────────────────────────────
    # ── language live switch ──
    def _on_lang_toggle(self, checked: bool):
        if not checked or self._rebuilding:
            return
        rb = self.sender()
        if rb and hasattr(rb, "lang_code"):
            set_language(rb.lang_code)
            # round-273 F-032：Qt 自带标准控件翻译随界面语言动态切换。
            try:
                from PySide6.QtWidgets import QApplication
                from .i18n import apply_qt_translation
                apply_qt_translation(QApplication.instance(), rb.lang_code)
            except Exception:  # noqa: BLE001 - 翻译失败不阻断重译
                pass
            # round-271 F-007：语言是即时生效的明确动作，切换时只把 language
            # 键增量落盘（不写草稿其他键，避免旧快照覆盖未保存改动）。这样
            # is_dirty() 与磁盘一致、重启不回旧语言、放弃草稿也不会出现
            # 「中文配置 + 英文界面」分裂。
            self.cfg["language"] = rb.lang_code
            try:
                _disk = load_config()
                _disk["language"] = rb.lang_code
                save_config(_disk)
            except Exception:  # noqa: BLE001 - 落盘失败不阻断即时重译
                pass
            self._lang_switching = True
            try:
                self._rebuild()
                # round-44 E2：切语言即时同步主窗口 retranslate（否则
                # 「设置页英文 / 主页中文」割裂，需要手动重启才会统一）。
                # 主窗会调 settings_page.reload()；_lang_switching 让 reload
                # 也走 preserve_cfg，草稿不被磁盘快照覆盖。
                try:
                    win = self.parent()
                    while win is not None and not hasattr(win, "retranslate_ui"):
                        win = win.parent()
                    if win is not None and win is not self:
                        win.retranslate_ui()
                except Exception:
                    pass
            finally:
                self._lang_switching = False

    def _rebuild(self):
        """Tear down and rebuild the whole dialog so every string reflects
        the newly selected language. Current input is preserved via cfg."""
        self._rebuilding = True
        try:
            self._sync_ui_to_cfg()
            self._clear_layout(self.layout())
            # Same teardown-between-builds guard as ``reload()`` — wipe
            # self.<widget> refs so an in-flight signal doesn't deref a dead
            # wrapper while the new UI is being assembled.
            for _name in list(self.__dict__.keys()):
                obj = self.__dict__[_name]
                if isinstance(obj, QWidget):
                    self.__dict__[_name] = None
            self._build_ui(preserve_cfg=True)
        finally:
            self._rebuilding = False

    @staticmethod
    def _clear_layout(layout):
        if layout is None:
            return
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
            else:
                SettingsPage._clear_layout(item.layout())

    @staticmethod
    def _safe(fn, default):
        """Read a Qt widget's state without crashing if its underlying C++
        object has already been deleted (typical during ``reload()`` /
        ``retranslate_ui()`` rebuilds). Returns *default* when the access
        raises ``RuntimeError`` — usually
        ``libshiboken: Internal C++ object ... already deleted``."""
        try:
            return fn()
        except RuntimeError:
            return default
        except AttributeError:
            # round-119 分区懒加载：尚未构建的分区没有对应控件，回落 cfg。
            return default

    def _sync_ui_to_cfg(self, target=None):
        """Read all current control values back into ``target`` (default
        ``self.cfg``). Used for both saving and for dirty-checking (pass a
        copy so the original cfg stays intact for comparison).

        Every widget read is funneled through ``self._safe`` so a C++-deleted
        reference (which can occur during a teardown/rebuild race when the
        user opens the page while ``reload()`` / ``retranslate_ui()`` is in
        flight) cannot crash the whole save. The previous value in ``cfg``
        is kept as the fallback for any field whose control has gone away.
        """
        if target is None:
            target = self.cfg
        # round-104 内存：滑块为唯一数据源（预设按钮仅做快捷跳转，双向联动）
        target["ram_mb"] = self._safe(lambda: self.ram.value(), target["ram_mb"])
        # round-262：记住推荐场景选择，只影响下次点「推荐」时的档位
        target["ram_scene"] = self._safe(
            lambda: self.ram_scene_combo.currentData() or "auto",
            target.get("ram_scene", "auto"))
        # round-55 JVM 预设（三档下拉）替代 Aikars 单勾选；旧 key 同步写回保持兼容
        target["jvm_preset"] = self._safe(
            lambda: self.jvm_preset_combo.currentData() or "default",
            target.get("jvm_preset", "default"))
        target["jvm_aikars"] = target["jvm_preset"] == "aikar"
        # round-55 游戏附加参数 / 版本隔离 / 启动后、退出后命令
        target["game_args"] = self._safe(
            lambda: self.game_args_edit.text().strip(), target.get("game_args", ""))
        target["version_isolation"] = self._safe(
            lambda: self.version_iso_combo.currentData() or "default",
            target.get("version_isolation", "default"))
        target["post_launch_cmd"] = self._safe(
            lambda: self.post_cmd_edit.text().strip(), target.get("post_launch_cmd", ""))
        target["exit_cmd"] = self._safe(
            lambda: self.exit_cmd_edit.text().strip(), target.get("exit_cmd", ""))
        # round-170：启动前命令 / 包装命令
        target["pre_launch_cmd"] = self._safe(
            lambda: self.pre_cmd_edit.text().strip(),
            target.get("pre_launch_cmd", ""))
        target["wrapper_cmd"] = self._safe(
            lambda: self.wrapper_cmd_edit.text().strip(),
            target.get("wrapper_cmd", ""))
        # round-108 第三方服务：CF API Key（敏感键，只在本地 cfg，不导出）+ 免 key 通道开关
        target["curseforge_api_key"] = self._safe(
            lambda: self.cf_key_edit.text().strip(),
            target.get("curseforge_api_key", ""))
        target["curseforge_keyless"] = self._safe(
            lambda: self.cf_keyless_chk.isChecked(),
            bool(target.get("curseforge_keyless", True)))
        checked_mode = self._safe(lambda: self.mode_btns.checkedButton(), None)
        if checked_mode:
            target["window_mode"] = getattr(checked_mode, "mode_key", target["window_mode"])
        # round-182 亮度（gamma）覆盖
        target["gamma_override"] = self._safe(
            lambda: self.gamma_chk.isChecked(),
            bool(target.get("gamma_override", False)))
        target["gamma_value"] = self._safe(
            lambda: round(float(self.gamma_spin.value()), 2),
            float(target.get("gamma_value", 1.0)))
        # round-105 分辨率预设已删除：不再向游戏下发分辨率，由玩家在游戏内
        # 自由缩放窗口。旧配置里可能残留 res_w/res_h，这里一并清除。
        target.pop("res_w", None)
        target.pop("res_h", None)
        checked_lang = self._safe(lambda: self.lang_btns.checkedButton(), None)
        if checked_lang:
            target["language"] = getattr(checked_lang, "lang_code", target["language"])
        # round-87 全局字体（"" = 跟随系统默认）
        target["font_family"] = self._safe(
            lambda: self.font_combo.currentData() or "",
            target.get("font_family", ""))
        checked_wp = self._safe(lambda: self.wp_modes.checkedButton(), None)
        if checked_wp:
            target["wallpaper_mode"] = getattr(checked_wp, "wp_mode", target["wallpaper_mode"])
        target["wallpaper_opacity"] = self._safe(
            lambda: self.wp_opacity.value() / 100.0, target["wallpaper_opacity"])
        target["wallpaper_video_vol"] = self._safe(
            lambda: self.wp_vol.value() / 100.0, target["wallpaper_video_vol"])
        # 主页模板 / 导航布局切换已删除（round-32）——固定 ac_default + AC 侧边导航；
        # 但保留已存值（如 dev 配置中的 pcl2），避免 is_dirty 误判 / 保存时悄悄改回。
        target["home_style"] = "ac_default"
        target["nav_layout"] = target.get("nav_layout", "ac")
        checked_theme = self._safe(lambda: self.theme_btns.checkedButton(), None)
        if checked_theme:
            target["theme_mode"] = getattr(checked_theme, "theme_mode_val", target["theme_mode"])
        target["theme_pack"] = self._safe(
            lambda: self.pack_combo.currentData() or "", target["theme_pack"])
        # round-136 品牌自定义（外观页 + 启动页两个分区，各自懒加载 → 逐项回落）
        target["custom_logo_path"] = self._safe(
            lambda: self.brand_logo_path.text().strip(),
            target.get("custom_logo_path", ""))
        target["custom_title_text"] = self._safe(
            lambda: self.brand_title_text.text().strip(),
            target.get("custom_title_text", ""))
        target["splash_bg_image"] = self._safe(
            lambda: self.splash_bg_edit.text().strip(),
            target.get("splash_bg_image", ""))
        target["java_auto"] = self._safe(
            lambda: self.java_auto.isChecked(), bool(target["java_auto"]))
        target["java_path"] = self._safe(
            lambda: self.java_path.text(), target["java_path"])
        target["java_force_incompatible"] = self._safe(
            lambda: self.java_force.isChecked(),
            bool(target.get("java_force_incompatible", False)))
        target["jvm_args"] = self._safe(
            lambda: self.jvm.toPlainText(), target["jvm_args"])
        checked_mirror = self._safe(lambda: self.mirror_btns.checkedButton(), None)
        if checked_mirror:
            target["download_mirror"] = getattr(checked_mirror, "mirror_key", target["download_mirror"])
        checked_lobby = self._safe(lambda: self.lobby_tool_btns.checkedButton(), None)
        if checked_lobby:
            target["lobby_tool"] = getattr(checked_lobby, "lobby_key", target.get("lobby_tool", "ask"))
        checked_proxy = self._safe(lambda: self.proxy_btns.checkedButton(), None)
        if checked_proxy:
            key = getattr(checked_proxy, "proxy_key", "custom")
            # round-58：'system' 与默认值 '' 语义等价（见 _proxy_is / proxy_dict），
            # 写回时归一化为 ''，避免未改动时 is_dirty 误判弹出"未保存"对话框。
            target["download_proxy"] = self._safe(
                lambda: self.proxy_edit.text().strip() if key == "custom" else
                ("" if key == "system" else key),
                target["download_proxy"],
            )
        target["download_diag_log"] = self._safe(
            lambda: self.diag_log_chk.isChecked(), bool(target.get("download_diag_log", False)))
        target["authlib_path"] = self._safe(
            lambda: self.authlib.text().strip(), target["authlib_path"])
        target["launch_sound"] = self._safe(
            lambda: self.sound_on.isChecked(), bool(target["launch_sound"]))
        _rev = {
            t("settings.sound_trigger_game"): "game",
            t("settings.sound_trigger_app"): "app",
            t("settings.sound_trigger_both"): "both",
            t("settings.sound_trigger_off"): "off",
        }
        target["launch_sound_trigger"] = _rev.get(
            self._safe(lambda: self.sound_trig.currentText(), t("settings.sound_trigger_game")),
            "game",
        )
        target["launch_sound_file"] = self._safe(
            lambda: self.sound_file.text().strip(), target["launch_sound_file"])
        target["launch_sound_vol"] = self._safe(
            lambda: self.sound_vol.value() / 100.0, target["launch_sound_vol"])
        target["bgm_enabled"] = self._safe(
            lambda: self.bgm_on.isChecked(), bool(target["bgm_enabled"]))
        _mode_rev = {v: k for k, v in {
            "loop": t("settings.bgm_mode_loop"),
            "sequential": t("settings.bgm_mode_sequential"),
            "shuffle": t("settings.bgm_mode_shuffle"),
        }.items()}
        target["bgm_mode"] = _mode_rev.get(
            self._safe(lambda: self.bgm_mode.currentText(), t("settings.bgm_mode_loop")),
            "loop",
        )
        # 多文件列表（替代单文件字段）
        try:
            target["bgm_files"] = [
                self.bgm_list.item(i).text() for i in range(self.bgm_list.count())
            ]
        except RuntimeError:
            pass  # bgm_list torn down — keep previous cfg["bgm_files"]
        except AttributeError:
            pass  # section not built yet (lazy load) — keep cfg as-is
        if self.cfg.get("bgm_files"):
            target["bgm_file"] = target["bgm_files"][0]
        else:
            target["bgm_file"] = ""
        target["bgm_vol"] = self._safe(
            lambda: self.bgm_vol.value() / 100.0, target["bgm_vol"])
        target["sfx_enabled"] = self._safe(
            lambda: self.sfx_on.isChecked(), bool(target["sfx_enabled"]))
        if hasattr(self, "sfx_files"):
            for _key, _le in self.sfx_files.items():
                target[f"sfx_{_key}"] = self._safe(
                    lambda le=_le: le.text().strip(), self.cfg.get(f"sfx_{_key}", ""))
        target["sfx_vol"] = self._safe(
            lambda: self.sfx_vol.value() / 100.0, target["sfx_vol"])
        target["splash_enabled"] = self._safe(
            lambda: self.splash_on.isChecked(), bool(target["splash_enabled"]))
        if hasattr(self, '_selected_color') and self._selected_color:
            target["accent_color"] = self._selected_color
        # round-107 视觉效果（流光/页面动画/透底/毛玻璃）已移出设置页 →
        # 这些键归「可选模块」所有：已被某模块写入的键保持模块设定的值，其余一律
        # 回落到「关」，避免旧配置残留造成「效果仍开启」的误判且无处可关。
        from .modules import EFFECT_CONFIG_KEYS
        _owners = dict(target.get("_effect_owners") or {})
        for _k, _dflt in EFFECT_CONFIG_KEYS.items():
            if _k in _owners:
                target[_k] = self._safe(
                    lambda k=_k, d=_dflt: bool(self.cfg.get(k, d)), _dflt)
            else:
                target[_k] = _dflt
        target["window_opacity"] = self._safe(
            lambda: self.win_opacity.value() / 100.0, target["window_opacity"])
        # round-50 退出释放资源
        target["close_after_launch"] = self._safe(
            lambda: self.close_launch_chk.isChecked(), bool(target["close_after_launch"]))
        # round-83 系统托盘（关窗藏托盘）
        target["tray_minimize"] = self._safe(
            lambda: self.tray_chk.isChecked(), bool(target.get("tray_minimize", True)))
        # round-79b 窗口置顶
        target["topmost"] = self._safe(
            lambda: self.topmost_chk.isChecked(), bool(target.get("topmost", False)))
        # round-152 减少动效（无障碍开关，不参与 EFFECT_CONFIG_KEYS 回写）
        target["reduce_motion"] = self._safe(
            lambda: self.reduce_motion_chk.isChecked(),
            bool(target.get("reduce_motion", False)))
        # round-179 启动格式完整性查验
        target["verify_layout_integrity"] = self._safe(
            lambda: self.verify_layout_chk.isChecked(),
            bool(target.get("verify_layout_integrity", True)))
        # round-236b 交互反馈
        target["feedback_press_scale"] = self._safe(
            lambda: self.feedback_press_scale_chk.isChecked(),
            bool(target.get("feedback_press_scale", True)))
        target["feedback_ripple"] = self._safe(
            lambda: self.feedback_ripple_chk.isChecked(),
            bool(target.get("feedback_ripple", False)))
        target["feedback_hover_glow"] = self._safe(
            lambda: self.feedback_hover_glow_chk.isChecked(),
            bool(target.get("feedback_hover_glow", False)))
        target["feedback_focus_ring"] = self._safe(
            lambda: self.feedback_focus_ring_chk.isChecked(),
            bool(target.get("feedback_focus_ring", True)))
        # round-167 低配模式（基础分区懒加载 → 未构建时保留原值）
        target["slim_mode"] = self._safe(
            lambda: self.slim_chk.isChecked(),
            bool(target.get("slim_mode", False)))
        # round-68 Quilt 加载器显示开关
        target["show_quilt"] = self._safe(
            lambda: self.show_quilt_chk.isChecked(), bool(target.get("show_quilt", True)))
        # round-71 非 ASCII 路径警告开关
        target["warn_non_ascii_path"] = self._safe(
            lambda: self.warn_non_ascii_chk.isChecked(), bool(target.get("warn_non_ascii_path", True)))
        # round-69 进程优先级
        target["process_priority"] = self._safe(
            lambda: self.priority_combo.currentData() or "normal",
            target.get("process_priority", "normal"))
        # round-161 更新源（高级分区懒加载 → 未构建时保留原值，避免误判脏）
        if hasattr(self, "update_source_edit"):
            target["update_manifest_url"] = self._safe(
                lambda: self.update_source_edit.text().strip(),
                target.get("update_manifest_url", ""))

    # ── dirty detection + unsaved-changes prompt ──
    def is_dirty(self) -> bool:
        """True if the current UI differs from the config snapshot loaded at
        build time (i.e. the user has unsaved edits)."""
        import copy, json
        if not hasattr(self, "cfg"):
            return False
        snap = copy.deepcopy(self.cfg)
        try:
            self._sync_ui_to_cfg(snap)
        except Exception:
            # During a teardown/rebuild race, reads may fail — treat as not dirty
            # so we never block navigation spuriously.
            return False
        a = json.dumps(self.cfg, sort_keys=True, ensure_ascii=False)
        b = json.dumps(snap, sort_keys=True, ensure_ascii=False)
        return a != b

    def ask_save_dialog(self) -> str:
        """Prompt what to do about unsaved changes. Returns one of:
        ``"save"`` / ``"discard"`` / ``"cancel"``.

        round-271 F-016：改用主题确认框并把第一个（键盘默认）按钮给「取消」，
        避免回车/Enter 误保存；Esc 关闭同样返回 cancel（留在编辑）。
        """
        from .win_rounded import ask
        cancel = t("common.cancel")
        discard = t("common.discard")
        save = t("settings.save")
        ans = ask(self, t("settings.title"),
                  t("settings.unsaved_title"),
                  buttons=(cancel, discard, save),
                  detail=t("settings.unsaved_msg"))
        if ans == save:
            return "save"
        if ans == discard:
            return "discard"
        return "cancel"

    def discard_changes(self):
        """Revert live-applied theme/accent/wallpaper to the last saved config
        (the user chose not to keep their edits)."""
        from .theme import set_font_family
        disk = load_config()
        # round-87 放弃修改时字体也还原。字体必须先设——build_qss 要用新字体族
        # 重建，晚一步就是"字体没跟着回去"。
        set_font_family(disk.get("font_family", ""))
        # round-243：主题包也一起还原。以前只还原了明暗+强调色，用户换过包
        # 再点「不保存」包还赖在屏上，下次打开设置又显示成"没选包"。
        self._retheme(mode=disk.get("theme_mode", "light"),
                      accent=disk.get("accent_color", "#7C3AED"),
                      pack=disk.get("theme_pack", "") or "")
        self.cfg = disk
        try:
            win = self._window
            if win is not None:
                # round-259：置顶/透明度是 live 即时生效的（_on_topmost_toggle /
                # _on_opacity_changed），旧 discard 只还原主题类，导致点「不保存」
                # 后窗口仍置顶/半透明，与磁盘配置永久分化到下次重启。
                if hasattr(win, "apply_topmost"):
                    win.apply_topmost(bool(disk.get("topmost", False)))
                from .effects import set_window_opacity
                set_window_opacity(win, float(disk.get("window_opacity", 1.0)))
                if hasattr(win, "home"):
                    win.home._apply_wallpaper(disk,
                                              version_id=win._current_version_id())
        except Exception:
            pass
        # round-271 F-017：把控件也回写为磁盘值。此前只还原主题/置顶/壁纸等
        # live 效果，控件仍留着已放弃的勾选 → is_dirty() 恒 True，重进设置
        # 反复弹未保存框。self.cfg 刚被设为 disk，preserve_cfg=True 让 reload
        # 直接用它重建控件而不重复读盘。
        self.reload(preserve_cfg=True)

    # ── save ──
    # ia[settings]: 点「保存并关闭」 | 底部操作条 | 写配置并即时应用主题/音效/壁纸，然后回到首页
    def _save_and_close(self):
        self._save()
        self.close_requested.emit()

    def _save(self):
        self._sync_ui_to_cfg()
        # round-104 清理已移除的配置键（启动器内存 / 折叠状态），避免历史残留
        for _stale in ("launcher_ram_mb", "collapsed_groups"):
            self.cfg.pop(_stale, None)
        save_config(self.cfg)

        # Background music — start/stop to match the new setting
        try:
            from .core.sound import apply_bgm
            from . import slim
            # round-167 低配模式：音效/背景音乐按有效值压制
            apply_bgm(slim.effective(self.cfg))
        except Exception:  # noqa: BLE001 - audio must never block the save
            pass

        # ── Apply changes immediately ──
        # round-52 玻璃拟态：半透明卡片样式即时生效（配合系统 Acrylic）。
        from .theme import set_frosted as _set_frosted
        _set_frosted(self.cfg.get("frosted_theme", False))

        # Theme mode (light/dark) —— 先设模式，再设强调色/主题包，避免强
        # 调色被重置（round-49 已让 set_theme_mode 自动保留自定义 accent，
        # 顺序在此仅为可读性）。
        set_theme_mode(self.cfg.get("theme_mode", "light"))

        # Accent color（无主题包时生效；有主题包时由下方的包覆盖其 accent）
        set_accent_color(self.cfg.get("accent_color", "#7C3AED"))

        # round-87 全局字体：先于 apply_qss，让 build_qss 用新字体重建
        from .theme import set_font_family
        set_font_family(self.cfg.get("font_family", ""))

        # Theme pack（若已配置）：最后套用，保证包的修饰色/圆角在其它选项
        # 保存后仍生效，且包的 accent 优先于自定义 accent。
        _pack_id = self.cfg.get("theme_pack", "")
        if _pack_id:
            from .theme import find_theme_pack, apply_theme_pack
            apply_theme_pack(find_theme_pack(_pack_id))

        apply_qss()

        # round-49 全局透明度（透底）即时生效
        try:
            from .effects import (set_window_opacity, set_effects_enabled,
                                  set_reduce_motion)
            from .feedback import FeedbackConfig
            set_effects_enabled(self.cfg.get("effect_light_trail", False))
            # round-152 减少动效即时生效（无需重启）
            set_reduce_motion(self.cfg.get("reduce_motion", False))
            # round-236b 交互反馈即时生效
            FeedbackConfig.enable_press_scale = self.cfg.get("feedback_press_scale", True)
            FeedbackConfig.enable_ripple = self.cfg.get("feedback_ripple", False)
            FeedbackConfig.enable_hover_glow = self.cfg.get("feedback_hover_glow", False)
            FeedbackConfig.enable_focus_ring = self.cfg.get("feedback_focus_ring", True)
            set_window_opacity(self._window, self.cfg.get("window_opacity", 1.0))
        except Exception:  # noqa: BLE001
            pass

        # Wallpaper — refresh home page background
        try:
            win = self._window
            if win is not None and hasattr(win, 'home'):
                # Pass the freshly saved cfg: calling without it made the home
                # page reuse the copy it snapshotted at construction time, so a
                # newly picked wallpaper never took effect until a restart.
                win.home._apply_wallpaper(self.cfg,
                                          version_id=win._current_version_id())
                # 主页模板切换已删除（round-32）——固定 ac_default，无需 rebuild
                # NOTE: window_mode / resolution are GAME settings — applied at
                # launch time inside launch.py (resolutionWidth/Height +
                # options.txt `fullscreen`), NOT to the launcher window. Do not
                # resize/flag the launcher here: it conflicts with the frameless
                # helper and would break the custom title bar. The launcher's own
                # window size is persisted separately (see MainWindow geometry).
        except Exception:
            pass

        # round-167 低配模式：所有原始偏好应用完之后再统一压制
        # （壁纸/效果/缓存/音效），关闭低配时这里也会恢复玩家原设置。
        try:
            win = self._window
            if win is not None and hasattr(win, "_apply_slim_mode"):
                win._apply_slim_mode()
        except Exception:  # noqa: BLE001
            pass

        self.saved.emit()
