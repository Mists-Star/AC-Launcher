"""Instance data model + manager.

An *instance* is a self-contained game configuration: one game version, one
mod loader (or vanilla), and an isolated .minecraft directory. Each profile
keeps its own mods & saves just like a separate game folder.

round-78 storage: per-instance full files under data/instances/<id>.json +
a summary index data/instances.index.json (portable, live beside the exe).
Legacy single-file data/instances.json is auto-migrated on first load.
"""
from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Callable, Optional

from .paths import get_data_dir

LOADERS = [
    "vanilla", "fabric", "forge", "quilt", "neoforge", "liteloader",
    "legacyfabric", "cleanroom", "optifine",
]


class _CopyFailed(Exception):
    """Raised by import_external('copy') when the file copy fails.

    The caller (scan dialog) catches this and transparently falls back to a
    link/in-place takeover so the import still succeeds.
    """


@dataclass
class Instance:
    id: str
    name: str
    game_version: str
    loader: str = "vanilla"
    loader_version: str = ""
    # version_id: the versions/<id> folder name. Empty for AC-created instances
    # (where game_version IS the folder id). For imported instances this may
    # differ from game_version (e.g. folder "1.20.1-forge-47.2.0" vs base
    # "1.20.1") and is what minecraft-launcher-lib resolves versions by.
    version_id: str = ""
    # kind: how the instance was stored on disk when imported
    #   ("standard" | "mmc" | "curseforge" | "modrinth"); "" for AC-created.
    kind: str = ""
    # launcher: the source launcher this instance was taken over from
    #   ("PCL-CE" | "HMCL" | "Prism" | "MultiMC" | "CurseForge" | "Modrinth" |
    #    "BakaXL" | "TLauncher" | "Other" | "AC" for AC-created).
    # Drives the source badge on home cards (direction A: 控制中枢叙事).
    # 品牌码内部保留（用于识别目录布局）；对外展示走 launcher_label()——
    # 导入实例显示来源名，AC 自建实例不显示来源。
    launcher: str = "AC"
    # needs_convert: True when the imported game dir had no directly-launchable
    # version json (Integrations/CurseForge/Modrinth). Conversion happens at
    # launch via install_instance.
    needs_convert: bool = False
    created_at: str = ""
    # last_played: 最近一次启动的 epoch 秒（0 = 从未启动）。首页「继续哪个」
    # 与实例卡「最近 …」都读它；启动流程开始时写入并持久化。
    last_played: float = 0.0
    # java_path: per-instance Java executable. Empty ⇒ fall back to the global
    # launcher setting. Lets one instance force a specific JDK (e.g. older Forge
    # on Java 8, newer vanilla on Java 21) without changing the global default.
    java_path: str = ""
    # round-163：实例级「强制使用所选 Java」开关。True 时即使 java_path
    # 不满足该版本的 Java 要求，启动器也不再拦截/自动换 Java。
    # 全局开关见设置 java_force_incompatible；两者任一为真即强制。
    java_force: bool = False
    # round-42 实例级覆盖（对齐主流做法）：0/空 = 用全局设置
    ram_mb: int = 0       # 0 = 全局 ram_mb
    jvm_args: str = ""    # 空 = 全局 jvm_args
    # round-53 实例级渲染器（对齐主流版本设置 → 渲染器）：
    #   "auto" = 不动（默认）；"software" = 软件 OpenGL 兜底（老显卡/虚拟机）；
    #   "legacy" = 旧 LWGJL 驱动兼容（关共享上下文，防旧驱动崩）。
    # 仅对 LWJGL2 老版本（≤1.12.2 系）有意义，1.13+ 注入无害（参数被忽略）。
    renderer: str = "auto"
    # round-53 实例级实验性 GC（对齐主流「性能」高级设置）。默认开 G1GC。
    perf_g1gc: bool = True              # -XX:+UseG1GC 优化参数组
    perf_disable_explicit_gc: bool = False  # -XX:+DisableExplicitGC
    # round-55 启动高级设置（对齐主流「启动游戏/版本设置」）：空值 = 跟随全局
    game_args: str = ""          # 游戏附加参数（追加到游戏启动参数末尾，--server <ip> 直连）
    jvm_preset: str = ""         # "" = 跟随全局；"default"/"aikar"/"custom" 覆盖全局预设
    isolation: str = ""          # "" = 跟随全局；"isolated" = 版本隔离；"custom" = 自定义游戏目录
    game_dir_override: str = ""  # isolation == "custom" 时的自定义游戏目录（绝对路径）
    # round-187 实例级「自动进入服务器」：形如 "ip:端口"。启动时自动追加
    # --server/--port（PCL 同名能力）。留空 = 不自动进。
    auto_server: str = ""
    # round-188 内存管理（GC）模式："" 跟随全局 / zgc / zgc_gen / g1 / g1_tuned
    # / none（不指定）。对应 PCL 设置页「内存分配 → 内存管理」下拉。
    gc_mode: str = ""
    # round-188 启动前内存优化："" 跟随全局 / on / off。
    mem_optimize: str = ""
    # round-190 收藏夹：收藏的实例在列表/首页置顶（PCL「加入收藏夹」同款）
    favorite: bool = False
    # round-190 自定义图标：磁盘上的图片路径；空 = 用默认图标
    icon_path: str = ""
    post_launch_cmd: str = ""    # 游戏进程启动后执行的命令，空 = 跟随全局
    exit_cmd: str = ""           # 游戏进程退出后执行的命令，空 = 跟随全局
    # round-42 实例分组（对齐主流分组/筛选）：空 = 未分组
    group: str = ""
    # round-82 启动格式（磁盘布局，驱动版本 json / 游戏目录解析）：
    #   "" / "auto" = 自适应：启动/展示时实时检测（见 detect_format）；
    #   "ac" AC 自有布局（独立 .minecraft + libraries 走共享池联接）；
    #   "vanilla" 原版共享 .minecraft；"iso" 外来版本隔离（导入）；
    #   "multimc" 整合布局；"curseforge" CurseForge；"modrinth" Modrinth；
    #   "custom" 玩家手动强制（仍按标准布局解析，改装目录靠特征兜底自适应）
    format: str = ""
    # round-263：整合包导入时加载器安装失败的原因。此前只在导入线程里挂
    # 动态属性，asdict 不含它 → 不落盘，重启后提示消失、玩家以为一切正常。
    # 加进 dataclass 随实例持久化；消费端 getattr(..., "") 已兼容老存档。
    loader_install_error: str = ""
    # external=True means this instance links to an existing .minecraft on
    # disk (imported from another launcher) — removing it must NOT delete the
    # user's real game files, only the AC metadata entry.
    external: bool = False
    # path is derived, not stored
    _base: str = field(default="", repr=False, compare=False)

    @property
    def root(self) -> str:
        """Instance root directory (contains .minecraft).

        round-49 修复：**不得**改写 ``_base``。旧实现把 ``data/instances/<id>``
        写回 ``_base``，会让 AC 原生实例（``_base`` 空）第一次访问 ``mc_dir``
        得到 ``<id>/.minecraft``、之后却变成 ``<id>``（丢了 .minecraft），导致
        模组/游戏文件路径前后不一致（N5 模组预检即由此误判）。``_base`` 的
        语义是「mc_dir 本身」，只允许由注册/导入路径显式赋值；此处只读取。
        """
        if self._base:
            # _base 即 mc_dir：其父目录才是「含 .minecraft（或版本目录）的根」
            return os.path.dirname(self._base)
        return os.path.join(get_data_dir(), "instances", self.id)

    @property
    def mc_dir(self) -> str:
        """The .minecraft directory minecraft-launcher-lib expects.

        round-34 修复：_base 语义统一为「游戏目录本身」（mc_dir）——
        - 导入/链接实例：_base 直接存 mc_dir（隔离版本目录 或 .minecraft 目录）
        - AC 自有实例：_base 空 → data/instances/<id>/.minecraft（标准布局）
        之前标准布局导入存的是 dirname(mc_dir)（父目录），mc_dir property
        又误判 basename≠".minecraft" 走"隔离"分支，导致 mc_dir 变成父目录
        （如 %APPDATA%\\Roaming），游戏文件装错位置。
        """
        if self._base:
            return self._base
        return os.path.join(self.root, ".minecraft")

    @property
    def game_dir(self) -> str:
        """当前生效的游戏数据目录（感知版本隔离，round-57 统一入口）。

        round-228 P2-11：规则实现收敛到模块级 ``resolve_game_dir_for``，与
        ``launch.resolve_game_dir`` 共用同一份，杜绝两份实现各自漂移。
        存档/模组/资源包/光影/商店下载等 UI 与游戏实际读写路径统一由本属性
        派生，杜绝「UI 操作目录 ≠ 游戏读取目录」的脱节。
        """
        return resolve_game_dir_for(self)

    @property
    def mods_dir(self) -> str:
        """当前生效的模组目录（感知版本隔离，round-56 修）。

        对齐 ``launch.resolve_game_dir`` 的规则：实例级 ``isolation`` 为空时
        跟随全局 ``version_isolation``；isolated → ``versions/<版本>/mods``，
        custom → 自定义目录下的 ``mods``。否则默认 ``mc_dir/mods``。

        之前模组页/更新器/整合包导入固定写 ``mc_dir/mods``，而隔离模式下
        游戏实际读取 ``game_dir/mods`` —— 两边脱节，用户装的模组游戏里
        永远不生效。现在统一由 ``game_dir`` 属性给出「游戏真正会读的」目录。
        """
        return os.path.join(self.game_dir, "mods")

    def ensure_dirs(self) -> None:
        os.makedirs(self.mc_dir, exist_ok=True)
        os.makedirs(self.mods_dir, exist_ok=True)
        # round-48 共享 libraries 去重 / round-175 共享 assets 去重：只把 AC
        # 自建实例指到全局共享池（审查 P0-4）。外来导入实例自带资源布局，
        # 改造会污染全局池，且让 round-92 的补库写 jar 穿透联接。
        try:
            from .core.shared_libs import (ensure_shared_assets,
                                           ensure_shared_libraries,
                                           should_use_shared_pool)
            if should_use_shared_pool(self):
                ensure_shared_libraries(self.mc_dir)
                ensure_shared_assets(self.mc_dir)
        except Exception:  # noqa: BLE001 - 去重失败只是退回独立目录，不阻塞
            pass

    @staticmethod
    def _strip_shared_junctions(mc_dir: str) -> None:
        """删除实例目录里的 libraries/assets 联接，避免误删共享池。删除实例前调用。"""
        try:
            from .core.shared_libs import _remove_junction
            for name in ("libraries", "assets"):
                _remove_junction(os.path.join(mc_dir, name))
        except Exception:  # noqa: BLE001
            pass


# ── round-228 P2-11：游戏目录解析的**唯一实现** ──────────────────────────
def is_external_layout(inst) -> bool:
    """外来客户端布局：游戏数据就在 ``mc_dir`` 根上，不该被全局版本隔离改写。

    覆盖三类来源：原地接管（``external``）、按其它启动器布局导入
    （``kind`` / ``launcher``）。AC 自建实例返回 False，仍跟随全局设置。
    """
    if getattr(inst, "external", False):
        return True
    if (getattr(inst, "kind", "") or "").strip():
        return True
    launcher = (getattr(inst, "launcher", "") or "").strip()
    return bool(launcher) and launcher != "AC"


def resolve_game_dir_for(inst, settings: dict | None = None) -> str:
    """版本隔离 / 自定义游戏目录解析（全仓唯一实现）。

    round-228 P2-11：以前 ``launch.resolve_game_dir`` 与 ``Instance.game_dir``
    各写一份逐行相同的规则，任一侧改动都会让「UI 写入目录」与「游戏读取
    目录」脱节（round-227 P1-4）。现在两边都委托到这里：

      * ``Instance.game_dir`` 不传 settings → 自己读配置；
      * ``launch.resolve_game_dir(inst, settings)`` 传调用方持有的配置快照。

    round-228 P1-4：外来布局且实例未显式声明隔离时，一律用 ``mc_dir``，
    **不跟随全局 ``version_isolation``** —— 否则从 PCL2 / HMCL / Prism 导入
    的 .minecraft 里，存档、模组、options.txt 都会被重定向到不存在的
    ``<mc>/versions/<id>/``（玩家看到「世界全没了」）。
    """
    iso = (getattr(inst, "isolation", "") or "").strip()
    if not iso:
        if is_external_layout(inst):
            return inst.mc_dir
        if settings is None:
            try:
                from .settings_dialog import load_config
                settings = load_config()
            except Exception:  # noqa: BLE001 - 配置读取失败仅回退默认
                settings = {}
        iso = (settings.get("version_isolation") or "default")
    if iso == "isolated":
        sub = inst.version_id or inst.game_version
        # round-78 其他启动器版本隔离（导入）：mc_dir 本身就是该版本
        # 的隔离目录，真实 json 在 mc_dir/<sub>.json。再套 versions/<sub> 会让
        # options.txt/存档等写到不存在的嵌套目录。
        try:
            if os.path.isfile(os.path.join(inst.mc_dir, f"{sub}.json")):
                return inst.mc_dir
        except OSError:
            pass
        return os.path.join(inst.mc_dir, "versions", sub)
    if iso == "custom":
        custom = (getattr(inst, "game_dir_override", "") or "").strip()
        if custom:
            if not os.path.isabs(custom):
                return os.path.join(inst.mc_dir, os.path.normpath(custom))
            return os.path.normpath(custom)
    return inst.mc_dir


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


# 来源启动器 → 中性展示名（品牌码内部保留，界面默认不出现第三方品牌，
# 作为 launcher_label(show_original=False) 的兜底）。
LAUNCHER_LABELS = {
    "PCL-CE": "导入",
    "HMCL": "导入",
    "Prism": "导入",
    "MultiMC": "导入",
    "PolyMC": "导入",
    "CurseForge": "导入",
    "Modrinth": "导入",
    "BakaXL": "导入",
    "TLauncher": "导入",
    "Official": "官方",
    "Other": "导入",
}

# 来源启动器 → 原始展示名（round-86：用户允许「从其他启动器导入的实例
# 显示来源」，launcher_label(show_original=True) 时使用）。
LAUNCHER_NAMES = {
    "PCL-CE": "PCL2",
    "HMCL": "HMCL",
    "Prism": "Prism Launcher",
    "MultiMC": "MultiMC",
    "PolyMC": "PolyMC",
    "CurseForge": "CurseForge",
    "Modrinth": "Modrinth App",
    "BakaXL": "BakaXL",
    "TLauncher": "TLauncher",
    "Official": "官方",
    "Other": "其他",
}


def launcher_label(launcher: str, show_original: bool = False) -> str:
    """把内部来源启动器品牌码映射为界面展示名。

    - show_original=True（导入实例）：已知来源返回其原始启动器名
      （如 import from PCL-CE → "PCL2"）；未知码照实显示；AC 返回 ""（无来源）。
    - show_original=False（默认，中性化兜底）：统一为「导入」/「官方」。
    """
    code = launcher or "AC"
    if show_original:
        return LAUNCHER_NAMES.get(code, "" if code == "AC" else code)
    return LAUNCHER_LABELS.get(code, "AC" if code == "AC" else "导入")


def _copied_with_progress(
    src: str, dst: str, on_progress: "Callable[[int, int, str], bool]"
) -> bool:
    """Copy ``src`` into ``dst`` (like ``shutil.copytree(..., dirs_exist_ok=True)``)
    but call ``on_progress(copied, total, current_file)`` after each file. The
    callback returns ``False`` to abort (raises OSError so the caller can
    surface the abort as a _CopyFailed fallback).

    Two-pass approach: walk first to count, then copy. Cheap for the sizes
    we're dealing with (a few GB at most) and keeps the API simple.
    """
    files: list[tuple[str, str]] = []
    src_len = len(src.rstrip(os.sep)) + 1
    for dirpath, _dirnames, filenames in os.walk(src):
        for fn in filenames:
            ap = os.path.join(dirpath, fn)
            files.append((ap, ap[src_len:]))
    total = len(files)
    on_progress(0, total, "")
    copied = 0
    for abs_src, rel in files:
        rel_dir = os.path.dirname(rel)
        out_dir = os.path.join(dst, rel_dir) if rel_dir else dst
        os.makedirs(out_dir, exist_ok=True)
        shutil.copy2(abs_src, os.path.join(out_dir, os.path.basename(rel)))
        copied += 1
        if on_progress(copied, total, rel) is False:
            raise OSError("Copy aborted by caller")
    on_progress(total, total, "")
    return True


# round-82 启动格式（磁盘布局分类）。
# "auto" = 自适应（启动/展示时实时探测，目录变化自动跟上）；
# 其余为玩家可手动指定的具体格式。UI 徽章颜色/label 见 pages_instances。
#
# round-135 补全：
# - 新增 "ac"：AC 自己的实例布局（独立 .minecraft + libraries 指向共享池联接），
#   与「原版共享 .minecraft」是两回事——此前 AC 自建实例被误标成 vanilla。
# - "iso" = 外来版本隔离：mc_dir 本身就是 versions/<id> 目录，真实版本 json
#   扁平躺在 <mc_dir>/<version>.json。
INSTANCE_FORMATS = (
    "auto", "ac", "vanilla", "iso", "multimc", "curseforge", "modrinth",
    "pcl", "custom",
)
# round-183：补 "pcl" —— 玩家嘴里「PCL 那种实例」此前只能落到 vanilla / iso
# 近似表达，选不出来也标不出来。PCL2 的磁盘特征很明确：游戏目录下有
# ``PCL/`` 工作目录（Setup.ini / Cache），版本仍是标准的 ``versions/<id>/``。

# kind（导入时按权威文件判定的布局）→ 启动格式。
# 特征探测全 miss 时的兜底：目录被改名/移动/元数据文件缺失时仍能认出来源。
_KIND_TO_FORMAT = {
    "standard": "vanilla",
    "mmc": "multimc",
    "curseforge": "curseforge",
    "modrinth": "modrinth",
}


def _marker_enabled() -> bool:
    """「查验启动格式完整性」开关（round-179）。

    关闭时完全不读写标识、不做查漏补缺，退回纯实时探测；但 **AC
    自动查验仍生效**（那是防止外来实例被按 AC 规矩补全的核心，不能关）。
    """
    try:
        from .settings_dialog import load_config
        return bool(load_config().get("verify_layout_integrity", True))
    except Exception:  # noqa: BLE001 - 配置不可用按默认开启
        return True


def _ac_layout_looks_valid(inst) -> bool:
    """round-179：AC 自有布局不再「_base 空就无条件认 ac」，先做自动查验。

    过去 ``detect_format()`` 第一优先级直接 ``return "ac"``，跳过所有特征
    探测；一旦 AC 实例目录里被放进别的启动器的实例（复制/覆盖/误导入），
    ``layout_of()`` 给出的根目录就是错的，启动、补全、重建、体检会一起
    按 AC 规矩乱补。这里只检查**明确的外来特征**，其余一律仍认 AC 自建
    （新建实例的 mc_dir 里只有 mods/ 等空目录，不能误判成 vanilla）。
    """
    mc = (getattr(inst, "mc_dir", "") or "").strip()
    if not mc or not os.path.isdir(mc):
        return True  # 还没建目录 → ensure_dirs 会建标准布局
    for name in ("mmc-pack.json", "minecraftinstance.json", "profile.json",
                 "modrinth.json", "modrinth.index.json", "instance.cfg",
                 ".minecraft/mmc-pack.json"):
        if os.path.isfile(os.path.join(mc, name)):
            return False
    # ☠ 不要拿「<mc>/<ver>.json 扁平存在」当外来特征：AC 自有布局里也可能
    # 有同名文件（round-164 明确保护「AC 扁平 json 不切根」）。外来版本
    # 隔离由 _is_ac_owned=False（external / _base 非空）区分，不在这里判。
    return True


def _resolve_layout(inst, version: str = "") -> dict:
    """round-179 唯一解析入口：**找标识 → 命中按映射查验 → 没标识看特征 → 写标识**。

    返回比 ``layout_of`` 多几个内部字段（from_marker / confidence / verify /
    paths），对外仍由 ``layout_of`` 裁剪成原来 5 个键，四个消费点零改动。
    """
    from .core import instance_marker as im

    mc = (getattr(inst, "mc_dir", "") or "").strip()
    ver = (version or (getattr(inst, "version_id", "") or "")
           or (getattr(inst, "game_version", "") or ""))
    enabled = _marker_enabled()

    # ── 1. 先找识别码：命中且指纹有效 → 直接用记录的路径映射 ─────────
    if enabled:
        marker = im.read(inst)
        if marker:
            ap = marker["abs_paths"]
            return {
                "format": marker["fmt"], "version": ver,
                "flat": bool(marker.get("flat")),
                "install_dir": ap["install_dir"],
                "versions_root": ap["versions_root"],
                "paths": ap, "from_marker": True, "confidence": "high",
                "verify": im.verify(ap),
            }

    # ── 2. 没有识别码（或标识已失效）→ 看一遍磁盘特征 ────────────────
    if _is_ac_owned(inst) and _ac_layout_looks_valid(inst):
        fmt, confidence = "ac", "high"
    else:
        chosen = (getattr(inst, "format", "") or "").strip() or "auto"
        if chosen != "auto" and chosen in INSTANCE_FORMATS:
            fmt, confidence = chosen, "high"
        else:
            fmt = _probe_format(inst)
            # 特征全 miss 兜底成 vanilla：这种「猜」不能写成标识，
            # 否则以后会一直按一张可能错的表补全（需避免）。
            confidence = "high" if fmt != "vanilla" else "low"

    # flat / root 推导（沿用 round-164 口径，未改语义）
    flat, root = False, mc
    if mc:
        flat_json = os.path.join(mc, f"{ver}.json") if ver else ""
        if fmt == "iso" or (flat_json and not _is_ac_owned(inst)
                            and os.path.isfile(flat_json)):
            flat = True
            root = os.path.dirname(os.path.dirname(os.path.normpath(mc)))

    game_dir = ""
    try:
        game_dir = getattr(inst, "game_dir", "") or ""
    except Exception:  # noqa: BLE001
        game_dir = ""
    game_dir = game_dir or mc
    paths = {
        "install_dir": root,
        "versions_root": root,
        "mods_dir": os.path.join(game_dir, "mods"),
        "saves_dir": os.path.join(game_dir, "saves"),
        "assets_dir": os.path.join(root, "assets"),
        "libraries_dir": os.path.join(root, "libraries"),
    }

    # ── 3. 高置信度才把探测结果写成识别码，下次直接命中 ────────────────
    if enabled and confidence == "high":
        im.write(inst, fmt, paths, "high", flat=flat)

    return {
        "format": fmt, "version": ver, "flat": flat,
        "install_dir": root, "versions_root": root,
        "paths": paths, "from_marker": False, "confidence": confidence,
        "verify": im.verify(paths) if enabled else None,
    }


def detect_format(inst) -> str:
    """判定实例的启动格式（round-82 → round-179）。

    判定优先级：
    1. **先找 AC 专属标识**（``<mc_dir>/.ac-layout.json``），命中且指纹有效
       就直接采用，不再重复探测；
    2. 无标识 → AC 自有布局也要**自动查验**目录特征，不再无条件认 ``ac``；
    3. 玩家手选值 → 直接用；
    4. 自适应 → ``_probe_format`` 磁盘特征 → kind 兜底；
    5. 探测置信度高时把结果（格式 + 逐项路径映射）写回标识。

    「不查验完整性」开关关闭时跳过 1/5，仍走 2~4。
    """
    return _resolve_layout(inst)["format"]


def _is_ac_owned(inst) -> bool:
    """True ⇒ 实例使用 AC 自有布局（_base 为空，目录在 data/instances/<id>/）。

    AC 自建实例与「复制导入」都是这种形状：独立的 .minecraft + libraries
    指向共享池联接——与原版共享 .minecraft 是两回事，不能混标。
    """
    if getattr(inst, "external", False):
        return False
    return not (getattr(inst, "_base", "") or "").strip()


def _probe_format(inst) -> str:
    """磁盘特征探测：不修改实例，纯只读判断。"""
    mc = getattr(inst, "mc_dir", "") or ""
    kind = (getattr(inst, "kind", "") or "").strip()
    if not mc or not os.path.isdir(mc):
        return _KIND_TO_FORMAT.get(kind, "vanilla")
    parent = os.path.dirname(os.path.normpath(mc))
    mine = os.path.join(mc, ".minecraft")
    # 1) MMC 布局：mmc-pack.json 实例根 / .minecraft / 上级实例目录
    for cand in (os.path.join(mc, "mmc-pack.json"),
                 os.path.join(mine, "mmc-pack.json"),
                 os.path.join(parent, "mmc-pack.json")):
        if os.path.isfile(cand):
            return "multimc"
    # 1b) PCL2：游戏目录下有它自己的工作目录 ``PCL/``（Setup.ini / Cache /
    #     Latest.ini）。round-183 新增，用于「启动格式」里选得出、标得出。
    #     PCL2 的版本仍是标准 versions/<id>/，所以这条必须排在 iso 判断之前
    #     会误伤的只有「mc_dir 本身就是 versions/<id>」那种导入形态——那种
    #     目录里不会有 PCL/。
    pcl_dir = os.path.join(mc, "PCL")
    if os.path.isdir(pcl_dir) and any(
            os.path.isfile(os.path.join(pcl_dir, n))
            for n in ("Setup.ini", "Latest.ini", "PCL.ini")):
        return "pcl"
    # 2) 外来版本隔离（其他启动器隔离导入）：mc_dir 就是 versions/<id> 目录
    #    本身，真实 json 扁平躺在 <mc>/<version>.json（而非 versions/<v>/<v>.json）
    version = (getattr(inst, "version_id", "") or getattr(inst, "game_version", ""))
    if version and os.path.isfile(os.path.join(mc, f"{version}.json")):
        return "iso"
    # 3) CurseForge：minecraftinstance.json（实例根 / .minecraft / 上级）
    for cand in (os.path.join(mc, "minecraftinstance.json"),
                 os.path.join(mine, "minecraftinstance.json"),
                 os.path.join(parent, "minecraftinstance.json")):
        if os.path.isfile(cand):
            return "curseforge"
    # 4) Modrinth App：profile.json（当前版）/ modrinth.json（整合包）/
    #    modrinth.index.json / instance.cfg（旧版）
    for cand in ("profile.json", "modrinth.json", "modrinth.index.json",
                 "instance.cfg"):
        if os.path.isfile(os.path.join(mc, cand)):
            return "modrinth"
    # 5) 原版标准布局兜底（shared .minecraft / versions 在根下）；
    #    特征全 miss 时按导入时判定的 kind 兜底，避免把其它启动器的实例
    #    误标成原版（目录改名/移动/元数据文件缺失时仍能认出来源）。
    return _KIND_TO_FORMAT.get(kind, "vanilla")


# AC 自有布局绝不可能属于这些外来格式：读到这样的组合说明是旧导入标签
# 残留（round-164）。只纠正「结构上确定」的 AC 实例，外来实例保留手选。
_ADAPT_STALE_FORMATS = ("vanilla", "iso", "multimc", "curseforge", "modrinth",
                        "pcl", "custom")


def adapt_format(inst) -> bool:
    """把 AC 自有布局上残留的外来格式标签纠正为 ``ac``（round-164）。

    ``_base`` 为空且非 external ⇒ 游戏目录固定落在
    ``data/instances/<id>/.minecraft``，不可能是 CurseForge / MultiMC /
    版本隔离。旧导入写入的标签会让格式徽章、设置下拉和「按格式补全」长期
    走错分支，所以在读到实例时一次性纠正（内存中生效，下次保存落盘）。
    """
    fmt = (getattr(inst, "format", "") or "").strip()
    if fmt in _ADAPT_STALE_FORMATS and _is_ac_owned(inst):
        inst.format = "ac"
        return True
    return False


def layout_of(inst, version: str = "") -> dict:
    """检测后的统一布局（round-164 口径 / round-179 接入标识）。

    启动（``launch.versions_root``）、补全（``core.install.install_instance``）、
    重建（``core.instance_rebuild``）与体检必须共用同一口径，否则「识别为
    隔离布局，却把文件补进嵌套 versions/」会永远补不完。

    返回原有 5 键（``format`` / ``version`` / ``flat`` / ``install_dir`` /
    ``versions_root``），另加两个**可选**键供体检显示：
      * ``from_marker`` — 本次是否命中了 AC 专属标识（省掉重复探测）
      * ``marker_missing`` — 标识映射里当前缺失的目录键（查漏补缺结果）

    round-179 起优先采用标识里的路径映射；标识失效 / 缺失 / 置信度低时
    自动降级到实时特征探测，绝不拿旧表硬补。
    """
    r = _resolve_layout(inst, version)
    out = {
        "format": r["format"], "version": r["version"], "flat": r["flat"],
        "install_dir": r["install_dir"],
        "versions_root": r["versions_root"],
        "from_marker": r["from_marker"],
    }
    verified = r.get("verify")
    if verified:
        out["marker_missing"] = list(verified.get("missing") or [])
    return out


def sorted_instances(items):
    """展示顺序：**收藏优先**，然后按分组、名称（round-190）。

    只在「给人看」的地方用（实例列表 / 首页网格）；``manager.list()`` 本身
    保持插入序，免得有调用方依赖顺序。
    """
    return sorted(items or (),
                  key=lambda i: (not bool(getattr(i, "favorite", False)),
                                 (getattr(i, "group", "") or "~").lower(),
                                 (getattr(i, "name", "") or "").lower()))


class InstancesManager:
    # 存储结构：
    #   data/instances/<id>.json          每实例全量（真理源，独占文件，原子写）
    #   data/instances.index.json         摘要索引（渲染字段，启动秒开；lazy 全量）
    #   data/instances_trash/<id>.json    回收站实例元数据（原子写）
    #   data/instances_trash/index.json   回收站索引（删除时间、原路径等）
    #   data/instances_trash/dirs/<id>/   回收站实例目录（round-260 批次3 #10：
    #                                    原来只搬元数据却真删目录，恢复=幽灵实例）
    # 旧版单文件首次启动一次性迁移后改名 .legacy.bak。
    def __init__(self):
        self._dir = os.path.join(get_data_dir(), "instances")
        self._index_path = os.path.join(get_data_dir(), "instances.index.json")
        self._legacy_path = os.path.join(get_data_dir(), "instances.json")
        self._trash_dir = os.path.join(get_data_dir(), "instances_trash")
        self._trash_index_path = os.path.join(self._trash_dir, "index.json")
        self._instances: dict[str, Instance] = {}
        self._current: Optional[str] = None
        # §三十六 D#2：当前实例切换的观察者（非 Qt 回调，见 set_current）
        self._current_changed_cbs: list = []
        # 已从 <id>.json 补齐全量字段的实例（其余仅摘要字段在内存）
        self._full_ids: set[str] = set()
        self._load()

    # ---- persistence ----
    def refresh(self) -> None:
        """Reload the on-disk instance list. Useful when the user copies a
        new instance folder in from outside AC and wants the launcher to
        pick it up without restarting."""
        self._load()

    # ------------------------------------------------------------- 读取
    def _load(self) -> None:
        """实例化内存状态（round-78）。

        优先读摘要索引（快）；index 缺失/损坏 → glob 全量重建；
        旧单文件 → 迁移。索引与文件 diff 时以 <id>.json（真理源）为准：
        - 文件在、摘要缺 → 补全
        - 摘要条目文件已丢 → 剔出（避免"幽灵实例"）
        """
        self._instances = {}
        self._full_ids = set()
        self._current = None

        # 1) 旧格式迁移：新目录还没有任何文件 + 旧单文件存在
        if not self._has_new_files() and os.path.exists(self._legacy_path):
            self._migrate_legacy()
            return

        # 2) 摘要索引路径
        index = self._read_index()
        if index:
            for iid, raw in index.get("instances", {}).items():
                if not iid or self._instances.get(iid):
                    continue
                inst = self._from_dict(raw, iid=iid)
                if inst.id:
                    self._instances[inst.id] = inst
            self._current = index.get("current")
            if os.path.isdir(self._dir):
                for fn in sorted(os.listdir(self._dir)):
                    if not fn.endswith(".json"):
                        continue
                    iid = fn[:-5]
                    if iid in self._instances:
                        # 文件在但摘要缺全量字段：保持摘要（渲染够用）
                        continue
                    full = self._read_full(iid)
                    if full is not None:
                        self._instances[iid] = full
                        self._full_ids.add(iid)
                # 反噬：摘要条目文件已丢 → 剔除
                for iid in list(self._instances):
                    if iid not in self._full_ids and not os.path.exists(
                            os.path.join(self._dir, f"{iid}.json")):
                        del self._instances[iid]
            if self._current and self._current not in self._instances:
                self._current = next(iter(self._instances), None)
            return

        # 3) 全量重建（index 缺失/损坏）：glob 目录
        if os.path.isdir(self._dir):
            for fn in sorted(os.listdir(self._dir)):
                if not fn.endswith(".json"):
                    continue
                iid = fn[:-5]
                full = self._read_full(iid)
                if full is not None:
                    self._instances[iid] = full
                    self._full_ids.add(iid)
        self._write_index()

    def _has_new_files(self) -> bool:
        if not os.path.isdir(self._dir):
            return False
        try:
            return any(fn.endswith(".json") for fn in os.listdir(self._dir))
        except OSError:
            return False

    def _migrate_legacy(self) -> None:
        """旧版单文件 → 每实例 <id>.json；完成后改名备份。"""
        try:
            with open(self._legacy_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError, TypeError, ValueError):
            return
        os.makedirs(self._dir, exist_ok=True)
        for raw in data.get("instances", []):
            if not (isinstance(raw, dict) and raw.get("id") and raw.get("name")
                    and raw.get("game_version")):
                continue
            try:
                self._write_inst_file(raw)  # raw 即全量 dict（含 _base）
            except OSError:
                continue
        self._current = data.get("current")
        self._load()
        try:
            os.replace(self._legacy_path, self._legacy_path + ".legacy.bak")
        except OSError:
            pass

    def _read_index(self) -> dict | None:
        try:
            with open(self._index_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("instances"), dict):
                return data
        except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError, ValueError):
            pass
        return None

    def _read_full(self, iid: str) -> Instance | None:
        p = os.path.join(self._dir, f"{iid}.json")
        try:
            with open(p, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError, TypeError, ValueError):
            return None
        if not (isinstance(raw, dict) and raw.get("id") and raw.get("name")
                and raw.get("game_version")):
            return None
        return self._from_dict(raw, iid=iid)

    # -------- 回收站 ----------
    def _ensure_trash_dir(self) -> None:
        os.makedirs(self._trash_dir, exist_ok=True)

    def _read_trash_index(self) -> dict:
        try:
            with open(self._trash_index_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("items"), dict):
                return data
        except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError, ValueError):
            pass
        return {"schema": 1, "items": {}}

    def _write_trash_index(self, data: dict) -> None:
        self._ensure_trash_dir()
        tmp = self._trash_index_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._trash_index_path)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass

    def list_trash(self) -> list[dict]:
        """返回回收站中的实例摘要列表。"""
        idx = self._read_trash_index()
        return list(idx.get("items", {}).values())

    def _trash_dir_for(self, instance_id: str) -> str:
        return os.path.join(self._trash_dir, "dirs", instance_id)

    @staticmethod
    def _move_dir(src: str, dst: str) -> None:
        """同盘 os.replace 移动目录；跨盘 fallback 复制后删源。

        round-260 批次3 #10：回收站必须连**目录**一起搬，不能只搬元数据。
        同盘用 os.replace 原子移动（秒级、零拷贝）；EXDEV 跨盘才 copytree。
        失败一律抛给调用方（由调用方决定回滚），不静默吞。
        """
        if not os.path.isdir(src):
            return
        parent = os.path.dirname(dst)
        if parent:
            os.makedirs(parent, exist_ok=True)
        try:
            os.replace(src, dst)
        except OSError:
            # EXDEV 或目标卷不支持 rename → 复制后删源
            if os.path.isdir(dst):
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(src, dst)
            shutil.rmtree(src)

    def restore_from_trash(self, instance_id: str) -> bool:
        """将实例从回收站恢复到实例列表（元数据 + 目录一起搬回）。"""
        idx = self._read_trash_index()
        item = idx.get("items", {}).get(instance_id)
        if item is None:
            return False
        raw = item.get("data")
        if not raw:
            idx["items"].pop(instance_id, None)
            self._write_trash_index(idx)
            return False
        # round-260 批次3 #10：目录先从 trash 搬回原位；目标已存在（用户
        # 手建同名目录）时不覆盖，直接判失败、条目保留在回收站。
        trashed = self._trash_dir_for(instance_id)
        target = item.get("original_root") or raw.get("_original_root") or ""
        if os.path.isdir(trashed) and target:
            if os.path.exists(target):
                return False
            try:
                self._move_dir(trashed, target)
            except Exception:  # noqa: BLE001 - 搬不动就保留回收站条目
                return False
        # 写回实例文件 + 索引
        self._write_inst_file(raw)
        inst = self._from_dict(raw, iid=instance_id)
        if inst.id:
            self._instances[inst.id] = inst
        idx["items"].pop(instance_id, None)
        self._write_trash_index(idx)
        self._persist()
        return True

    def delete_from_trash(self, instance_id: str) -> bool:
        """从回收站永久删除实例（元数据 + 目录真删）。"""
        idx = self._read_trash_index()
        if instance_id not in idx.get("items", {}):
            return False
        idx["items"].pop(instance_id, None)
        self._write_trash_index(idx)
        # 删除回收站中的实例文件
        trash_file = os.path.join(self._trash_dir, f"{instance_id}.json")
        try:
            if os.path.exists(trash_file):
                os.remove(trash_file)
        except OSError:
            pass
        # round-260 批次3 #10：永久删除要连目录一起清
        shutil.rmtree(self._trash_dir_for(instance_id), ignore_errors=True)
        return True

    def clear_trash(self) -> int:
        """清空回收站，返回已删除条目数。"""
        idx = self._read_trash_index()
        count = len(idx.get("items", {}))
        idx["items"] = {}
        self._write_trash_index(idx)
        # 删除所有回收站实例文件与目录
        if os.path.isdir(self._trash_dir):
            for fn in os.listdir(self._trash_dir):
                p = os.path.join(self._trash_dir, fn)
                try:
                    if fn.endswith(".json") and os.path.isfile(p):
                        os.remove(p)
                    elif fn == "dirs" and os.path.isdir(p):
                        shutil.rmtree(p, ignore_errors=True)
                except OSError:
                    pass
        return count

    def _move_to_trash(self, instance_id: str, inst: Instance) -> None:
        """将实例移至回收站（元数据 + 可选磁盘目录标记）。"""
        self._ensure_trash_dir()
        # 保存实例全量数据到回收站
        raw = self._to_dict(inst)
        raw["_trashed_at"] = time.time()
        raw["_original_root"] = getattr(inst, "root", "")
        trash_file = os.path.join(self._trash_dir, f"{instance_id}.json")
        try:
            with open(trash_file + ".tmp", "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=2)
            os.replace(trash_file + ".tmp", trash_file)
        except Exception:
            try:
                if os.path.exists(trash_file + ".tmp"):
                    os.remove(trash_file + ".tmp")
            except OSError:
                pass
        # 更新回收站索引
        idx = self._read_trash_index()
        idx["items"][instance_id] = {
            "id": instance_id,
            "name": inst.name,
            "game_version": inst.game_version,
            "loader": inst.loader,
            "deleted_at": raw["_trashed_at"],
            # round-260 批次3 #10：恢复目录要搬回这里，索引里也存一份，
            # 免得 raw 缺 _original_root 时恢复变幽灵实例。
            "original_root": raw.get("_original_root", ""),
            "data": raw,
        }
        self._write_trash_index(idx)

    def _ensure_full(self, iid: str) -> Optional[Instance]:
        """按需读 <id>.json 补齐全量字段并缓存（round-78 lazy 读取）。

        摘要对象的高级字段默认"跟随全局"，此方法在有真实需求（启动/
        备份/设置）前触发，费用为一次小文件读。全量文件丢失时退回摘要。
        """
        inst = self._instances.get(iid)
        if inst is None or iid in self._full_ids:
            return inst
        full = self._read_full(iid)
        if full is not None:
            self._instances[iid] = full
            self._full_ids.add(iid)
            return full
        return inst

    @staticmethod
    def _from_dict(raw: dict, iid: str = "") -> Instance:
        """dict → Instance（round-34/40 加固保留：脏数据缺 id/name/
        game_version 一律跳过；未知键忽略）。

        摘要文件缺的字段落在默认值上（=「跟随全局」语义），由
        _ensure_full 补齐为真值。
        """
        try:
            last_played = float(raw.get("last_played", 0) or 0)
        except (TypeError, ValueError):
            last_played = 0.0
        inst = Instance(
            id=raw.get("id") or iid,
            name=raw.get("name", ""),
            game_version=raw.get("game_version", ""),
            loader=raw.get("loader", "vanilla"),
            loader_version=raw.get("loader_version", ""),
            version_id=raw.get("version_id", ""),
            kind=raw.get("kind", ""),
            needs_convert=raw.get("needs_convert", False),
            created_at=raw.get("created_at", ""),
            last_played=last_played,
            java_path=raw.get("java_path", ""),
            java_force=bool(raw.get("java_force", False)),
            ram_mb=raw.get("ram_mb", 0) or 0,
            jvm_args=raw.get("jvm_args", "") or "",
            renderer=raw.get("renderer", "auto") or "auto",
            perf_g1gc=bool(raw.get("perf_g1gc", True)),
            perf_disable_explicit_gc=bool(raw.get("perf_disable_explicit_gc", False)),
            game_args=raw.get("game_args", "") or "",
            jvm_preset=raw.get("jvm_preset", "") or "",
            isolation=raw.get("isolation", "") or "",
            game_dir_override=raw.get("game_dir_override", "") or "",
            auto_server=raw.get("auto_server", "") or "",
            gc_mode=raw.get("gc_mode", "") or "",
            mem_optimize=raw.get("mem_optimize", "") or "",
            favorite=bool(raw.get("favorite", False)),
            icon_path=raw.get("icon_path", "") or "",
            post_launch_cmd=raw.get("post_launch_cmd", "") or "",
            exit_cmd=raw.get("exit_cmd", "") or "",
            group=raw.get("group", "") or "",
            # round-82 启动格式：空 / auto = 自适应（实时探测），见 detect_format
            format=raw.get("format", "") or "",
            external=raw.get("external", False),
            _base=raw.get("_base", ""),
            launcher=raw.get("launcher", "AC"),
        )
        # round-164：读到即纠正结构上确定错标的外来格式（AC 自有布局）。
        adapt_format(inst)
        return inst

    @staticmethod
    def _to_dict(inst: Instance) -> dict:
        """Instance → 持久化 dict（含 _base）。"""
        return {**asdict(inst), "_base": inst._base}

    # 摘要索引只存「UI 渲染 + 路径派生」字段，启动/右键/详情用 get() 触发
    # _ensure_full 读全量——索引保持小体积，列表秒开。
    _SUMMARY_KEYS = (
        "id", "name", "game_version", "loader", "loader_version",
        "version_id", "kind", "launcher", "needs_convert", "group",
        "format",  # round-82 启动格式：摘要即存，懒加载实例也能渲染徽章
        "external", "created_at", "last_played", "_base",
    )

    def _summary(self, inst: Instance) -> dict:
        d = self._to_dict(inst)
        return {k: d[k] for k in self._SUMMARY_KEYS if k in d}

    # ------------------------------------------------------------- 写入
    def _write_inst_file(self, raw: dict) -> None:
        """原子写单个实例文件（独占文件：一个实例写坏不影响其他实例）。"""
        os.makedirs(self._dir, exist_ok=True)
        tmp = os.path.join(self._dir, f".{raw.get('id')}.json.tmp")
        final = os.path.join(self._dir, f"{raw.get('id')}.json")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=2)
            os.replace(tmp, final)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise

    def _write_index(self) -> None:
        """原子写摘要索引（小：只含渲染字段）。"""
        os.makedirs(self._dir, exist_ok=True)
        data = {
            "schema": 2,
            "current": self._current,
            "instances": {
                iid: self._summary(inst)
                for iid, inst in self._instances.items()
            },
        }
        tmp = self._index_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._index_path)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise

    def _persist(self, inst: Instance | None = None, *, dropped: str = "") -> None:
        """统一持久化入口：写（inst）或删（dropped）单实例文件 + 重写索引。"""
        if inst is not None:
            self._write_inst_file(self._to_dict(inst))
        elif dropped:
            p = os.path.join(self._dir, f"{dropped}.json")
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        self._write_index()

    def _save(self, inst: Instance | None = None) -> None:
        """兼容旧调用点（mgr._save()）：无参时按内存状态全量落盘。

        round-78 拆分存储后旧 `_save()` 语义「整库全量写」仍被部分外部调用
        （modpack_import、pages_instances 等）依赖，它们改完字段不传实例。
        这里无参 = 把所有实例全量文件重写一遍 + 重建索引，等价旧行为；
        传了实例则走单文件原子写，两者都保证磁盘全量文件与内存一致。
        """
        if inst is not None:
            if inst.id in self._instances:
                self._instances[inst.id] = inst
            self._persist(inst)
            return
        for iid, one in self._instances.items():
            self._write_inst_file(self._to_dict(one))
        self._write_index()

    # ---- api ----
    def list(self) -> list[Instance]:
        return list(self._instances.values())

    def get(self, instance_id: str) -> Optional[Instance]:
        return self._ensure_full(instance_id)

    def add(
        self,
        name: str,
        game_version: str,
        loader: str = "vanilla",
        loader_version: str = "",
        java_path: str = "",
        format: str = "",
        base: str = "",
        isolation: str = "",
    ) -> Instance:
        """新建实例。

        round-165：``base`` 非空 = 玩家在新建/下载向导里自选了已有游戏目录
        （``format`` 为 vanilla / iso / custom），实例按 external 记入——
        下载/补全写入该目录，删除实例时绝不动玩家真实文件。``base`` 为空
        仍是 AC 自有布局（format 归一为空 = 自适应 → 结构判定为 ac）。

        round-228 P1-4：``isolation`` 让「别人给的布局」显式声明为 default，
        不再跟随全局版本隔离；``base`` 非空时自动按 default 处理。
        """
        base = (base or "").strip()
        # 外来布局（玩家自选的已有游戏目录）：存档/模组本来就在 <base> 根上，
        # 被全局「版本隔离」重定向到 <base>/versions/<id> 就会「凭空消失」。
        iso = (isolation or "").strip()
        if not iso and base:
            iso = "default"
        inst = Instance(
            id=_new_id(),
            name=name,
            game_version=game_version,
            loader=loader if loader in LOADERS else "vanilla",
            loader_version=loader_version,
            java_path=java_path or "",
            # round-179：过去 `if base else ""` 会把 AC 自有布局下向导里
            # 选的格式直接丢掉 —— 「自定义启动格式没作用」的根因。现在
            # 无条件保留；ac / auto 由 detect_format 的自动查验兜底。
            format=(format or "").strip(),
            isolation=iso,
            external=bool(base),
            _base=base,
        )
        inst.ensure_dirs()
        self._instances[inst.id] = inst
        if self._current is None:
            self._current = inst.id
        self._persist(inst)
        return inst

    @staticmethod
    def _copy_name(src_name: str) -> str:
        """克隆默认名：走 i18n（英文界面显示 "(Copy)"）。round-45。"""
        try:
            from .i18n import t as _t
            return _t("instances.copy_suffix", default="（副本）") \
                if False else _t("instances.copy_name",
                                 default="{name}（副本）").format(name=src_name)
        except Exception:
            return f"{src_name} (Copy)"

    def save(self, inst: Instance) -> None:
        """Persist an existing instance after in-place modification
        (e.g. apply_mrpack_to_instance 更新了 version_id/loader)。round-38。"""
        if inst.id in self._instances:
            self._instances[inst.id] = inst
            self._persist(inst)

    def duplicate(self, inst_id: str, new_name: str = "") -> Instance | None:
        """克隆实例（round-42，对齐主流 Ctrl+D）：复制游戏目录 + 元数据。

        - 目录复制用 copytree（大实例较慢，调用方放 Worker 或提示）
        - 新实例：新 id、名称默认 "原名称 (副本)"、继承 java/ram/jvm/group
        - 源实例是 external（链接到他人目录）时只复制元数据不复制目录？
          不行——克隆必须有独立目录，仍复制（防止误改原目录）。
        Returns 新实例；失败抛异常（调用方提示）。
        """
        src = self._instances.get(inst_id)
        if src is None:
            return None
        import shutil
        new_id = _new_id()
        new_root = os.path.join(get_data_dir(), "instances", new_id)
        # 复制游戏目录（mc_dir → 新实例的 mc_dir）。AC 自有实例的 libraries
        # 与 assets 都是共享池联接（round-48 / round-175），跟随复制会把整个池
        # 塞进副本；外来实例是真实目录，必须完整复制，否则副本缺库/缺资源。
        from .core.shared_libs import should_use_shared_pool
        _ignore = (shutil.ignore_patterns("libraries", "assets")
                   if should_use_shared_pool(src) else None)
        dst_mc = os.path.join(new_root, ".minecraft")
        # round-226 P1-2：源的 mc_dir 可能本身就是 versions/<id> 隔离目录
        # （外来实例，版本 json 扁平躺在里面）。直接拍平到 <new>/.minecraft
        # 会得到一个既非标准布局、也非隔离布局的四不像：mll 按
        # <root>/versions/<id>/<id>.json 找 json 必然 VersionNotFound。
        # 与 import_external(mode="copy") 的 round-98 修法保持一致。
        vid = (src.version_id or "").strip()
        isolated_src = bool(vid) and os.path.isfile(
            os.path.join(src.mc_dir, f"{vid}.json"))
        copy_target = (os.path.join(dst_mc, "versions", vid)
                       if isolated_src else dst_mc)
        os.makedirs(copy_target, exist_ok=True)
        shutil.copytree(src.mc_dir, copy_target, dirs_exist_ok=True,
                        ignore=_ignore)
        inst = Instance(
            id=new_id,
            name=(new_name.strip() or self._copy_name(src.name)),
            game_version=src.game_version,
            loader=src.loader,
            loader_version=src.loader_version,
            version_id=src.version_id,
            kind=src.kind,
            needs_convert=src.needs_convert,
            created_at=src.created_at,
            java_path=src.java_path,
            java_force=src.java_force,
            ram_mb=src.ram_mb,
            jvm_args=src.jvm_args,
            renderer=src.renderer,
            perf_g1gc=src.perf_g1gc,
            perf_disable_explicit_gc=src.perf_disable_explicit_gc,
            game_args=src.game_args,
            jvm_preset=src.jvm_preset,
            # round-56 修重：复制实例必须得到独立数据目录。若沿用源的
            # isolation/game_dir_override，副本与源共享同一版本的存
            # 档/模组/自定义目录，两个实例共写一份数据（复制意图落空）。
            # 副本回退全局隔离（一般用户=共享、数据本来就一笔），明确隔离
            # 需求的用户在副本设置里重开——与「复制」的独立性语义一致。
            # 副本仍要有独立数据目录；但隔离布局必须保留，否则存
            # 档/模组会落回共享根（round-98 同款口径）。
            isolation="isolated" if isolated_src else "",
            game_dir_override="",
            # round-226 P2-4：六个实例级设置以前复制后悄悄回退。
            # `format` 刻意不复制 —— 副本已改成 AC 自有布局，沿用
            # 源 iso/pcl 格式会让 layout_of 判成扁平布局，反而启动失败。
            auto_server=src.auto_server,
            gc_mode=src.gc_mode,
            mem_optimize=src.mem_optimize,
            favorite=src.favorite,
            icon_path=src.icon_path,
            post_launch_cmd=src.post_launch_cmd,
            exit_cmd=src.exit_cmd,
            group=src.group,
            external=False,
            launcher="AC",
        )
        inst.ensure_dirs()
        self._instances[inst.id] = inst
        self._persist(inst)
        return inst

    def import_external(
        self,
        *,
        mc_dir: str,
        name: str,
        game_version: str,
        loader: str = "vanilla",
        loader_version: str = "",
        version_id: str = "",
        kind: str = "standard",
        needs_convert: bool = False,
        mode: str = "link",
        java_path: str = "",
        launcher: str = "",
        on_progress: "Callable[[int, int, str], bool] | None" = None,
    ) -> Instance:
        """Import an instance discovered inside another launcher.

        ``mode`` chooses how the game files are handled:
          · "link" — point AC at the original game folder *in place*. No copy is
            made and the instance is marked ``external=True`` (so removing it
            later only drops AC's metadata, never the user's real files). If the
            instance ``needs_convert``, the first launch will write version files
            into the *other* launcher's directory — exactly the "直接操控启动器
            资源" choice the user explicitly opted into.
          · "copy" — duplicate the whole game folder into AC's data dir so the
            two launchers are fully independent (``external=False``). Conversion
            (if needed) is handled at launch time by ``install_instance``, which
            downloads the base version + mod loader into the copy. On any copy
            error we raise ``_CopyFailed`` so the caller can fall back to "link".

        ``on_progress`` (copy mode only) receives ``(copied, total, current_file)``
        after each file copy. Return ``False`` from the callback to abort.

        ``kind`` / ``needs_convert`` are stored on the instance for diagnostics
        and future batch-repair; they do not change launch behaviour here.
        """
        mc_dir = os.path.normpath(mc_dir)
        loader = loader if loader in LOADERS else "vanilla"

        if mode == "copy":
            # round-98：复制「版本隔离」实例必须保留 versions/<id>/ 层级。
            # 扫描出的隔离实例（PCL2 等开启版本隔离）其 mc_dir 就是
            # versions/<id> 目录本身，目录内既有 <id>.json（启动所需）又有
            # saves/mods（游戏数据）。旧实现把它拍平到 <new>/.minecraft/*，
            # 产物既不是标准 .minecraft 也不是版本目录：_probe_format 因
            # <mc>/<id>.json 存在判为 "iso" → versions_root 指到实例目录的
            # 上级 → mll 按 <root>/versions/<id>/<id>.json 解析必然
            # VersionNotFound（玩家看到「版本不存在 / 文件不见了」，而磁盘上
            # 文件其实都在）。保留层级后 mll 直接食用玩家真实 json，且标记
            # 版本隔离让存档/模组仍落在该版本目录。
            isolated_src = bool(version_id) and os.path.isfile(
                os.path.join(mc_dir, f"{version_id}.json"))
            inst = Instance(
                id=_new_id(),
                name=name,
                game_version=game_version,
                loader=loader,
                loader_version=loader_version,
                version_id=version_id,
                kind=kind,
                needs_convert=needs_convert,
                java_path=java_path or "",
                # round-228 P1-4：整合包 / 外来 .minecraft 自带布局，overrides
                # 和存档都落在根上。不显式声明 default 就会跟随全局版本隔离，
                # 被重定向到 <mc>/versions/<id> —— 玩家看到「导入成功但模组呢」。
                # isolated_src 例外：复制时确实按 versions/<id>/ 重建了层级。
                isolation="isolated" if isolated_src else "default",
                external=False,
                launcher=launcher or "Other",
            )
            inst.ensure_dirs()  # creates data/instances/<id>/.minecraft
            dst_mc = (os.path.join(inst.mc_dir, "versions", version_id)
                      if isolated_src else inst.mc_dir)
            os.makedirs(dst_mc, exist_ok=True)
            try:
                if on_progress is not None:
                    _copied_with_progress(mc_dir, dst_mc, on_progress)
                else:
                    # 外来实例不再建共享池联接（见 should_use_shared_pool），
                    # 自带的 libraries/assets 必须完整复制；带进度回调那条路径
                    # 本来就是全量复制，这里统一，避免两条导入路径产物不一致。
                    shutil.copytree(mc_dir, dst_mc, dirs_exist_ok=True)
            except (OSError, shutil.Error) as e:  # fall back to in-place link
                shutil.rmtree(inst.root, ignore_errors=True)
                raise _CopyFailed(str(e)) from e
        else:  # link / in-place takeover
            # round-34 修复：_base 统一存「游戏目录本身」（mc_dir）——
            # 隔离实例（版本目录即游戏目录）存 mc_dir；标准布局存 .minecraft
            # 目录本身。之前标准布局存 dirname(mc_dir)（父目录）导致
            # mc_dir property 误判为隔离目录返回父目录（P1-2）。
            inst = Instance(
                id=_new_id(),
                name=name,
                game_version=game_version,
                loader=loader,
                loader_version=loader_version,
                version_id=version_id,
                kind=kind,
                needs_convert=needs_convert,
                java_path=java_path or "",
                # round-228 P1-4：原地接管的是别人的 .minecraft，游戏数据就在
                # mc_dir 根上；全局「版本隔离」不该改写它的读取位置。
                isolation="default",
                external=True,
                _base=mc_dir,
                launcher=launcher or "Other",
            )
            inst.ensure_dirs()  # no-op if the dirs already exist

        self._instances[inst.id] = inst
        if self._current is None:
            self._current = inst.id
        self._persist(inst)
        return inst

    def remove(self, instance_id: str) -> list[str]:
        """将实例移至回收站（元数据 + 目录）。返回**搬不动**的磁盘路径列表。

        round-260 批次3 #10：旧实现只搬元数据却 rmtree 真删目录，恢复出来
        全是幽灵实例。现在目录用 os.replace 原子移进 ``trash/dirs/<id>/``，
        恢复时原样搬回；跨盘才 fallback 复制 + 删源。外部实例仍只移除元数据，
        绝不碰别人的游戏目录。
        """
        failed: list[str] = []
        inst = self._instances.pop(instance_id, None)
        if inst is not None:
            root = inst.root
            # 先移至回收站（保留元数据以便恢复）
            self._move_to_trash(instance_id, inst)
            # 非外部实例：把整个目录搬进回收站，而不是真删
            if not inst.external:
                inst._strip_shared_junctions(inst.mc_dir)
                if os.path.isdir(root):
                    try:
                        self._move_dir(root, self._trash_dir_for(instance_id))
                    except Exception:  # noqa: BLE001 - 搬不动报告残留路径
                        failed.append(root)
        if self._current == instance_id:
            self._current = next(iter(self._instances), None)
        self._persist(dropped=instance_id)
        return failed

    def purge(self, instance_id: str) -> None:
        """彻底删除实例：元数据 + 目录 + 回收站条目（round-260 批次3 #11/#12）。

        只给**导入失败 / 关窗取消**这类「实例从未真正交付给用户」的场景用：
        半成品不该留在回收站占位。正常删除请走 :meth:`remove`。
        """
        inst = self._instances.pop(instance_id, None)
        if inst is not None and not inst.external:
            try:
                inst._strip_shared_junctions(inst.mc_dir)
            except Exception:  # noqa: BLE001
                pass
            shutil.rmtree(inst.root, ignore_errors=True)
        shutil.rmtree(self._trash_dir_for(instance_id), ignore_errors=True)
        try:
            if os.path.exists(os.path.join(self._trash_dir,
                                           f"{instance_id}.json")):
                os.remove(os.path.join(self._trash_dir, f"{instance_id}.json"))
            idx = self._read_trash_index()
            if instance_id in idx.get("items", {}):
                idx["items"].pop(instance_id, None)
                self._write_trash_index(idx)
        except OSError:
            pass
        if self._current == instance_id:
            self._current = next(iter(self._instances), None)
        self._persist(dropped=instance_id)

    @property
    def current_id(self) -> Optional[str]:
        return self._current

    def current(self) -> Optional[Instance]:
        return self._instances.get(self._current) if self._current else None

    def set_current(self, instance_id: str) -> None:
        if instance_id in self._instances:
            changed = instance_id != self._current
            self._current = instance_id
            self._persist()  # 只重写索引（current 变）
            # §三十六 D#2：首页/商店等处会**直接**调 manager.set_current()，
            # 绕过实例页的 current_changed 信号 → 其它页面仍指向旧实例。
            # manager 不依赖 Qt（CLI/测试也用），这里用轻量回调统一通知；
            # 主窗构造时注册一次，覆盖所有调用路径。
            if changed:
                for cb in list(self._current_changed_cbs):
                    try:
                        cb(instance_id)
                    except Exception:  # noqa: BLE001 - 观察者失败不影响切实例
                        pass

    def on_current_changed(self, cb) -> None:
        """注册「当前实例已切换」回调（非 Qt，供 UI 层接信号）。"""
        if callable(cb) and cb not in self._current_changed_cbs:
            self._current_changed_cbs.append(cb)


# module-level singleton (one manager per process)
_manager = InstancesManager()


def manager() -> InstancesManager:
    return _manager
