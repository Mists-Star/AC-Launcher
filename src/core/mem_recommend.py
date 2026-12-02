"""内存分配推荐器（round-262，方案 A+B）。

PCL2 的「内存分配」卡会自动按模组数给一个 Xmx 建议；AC 之前只有写死的
4096 MB 和一个孤零零的滑块，玩家不知道「我的整合包该给多少」。这里把
这件事做成**纯函数**，供设置页与实例编辑器共用。

设计边界（重要）：

* **只推荐，不强制**。本模块不写配置、不启动进程、不改 ``launch.py`` 的
  Xms/Xmx 生成逻辑。UI 把推荐值填进既有滑块/输入框，玩家仍可手动改。
* **核心显机器保守**。用户机器是 16 GB DDR5 + 760M 核显（共享内存），
  网上「16 GB 给 6~8 GB」的通用建议偏高。这里先扣核显预留 + 系统预留，
  再按 70% 预算给，档位上限封顶 7 GB（光影档）。
* **实时可用内存只做温和降级**，不做硬上限——浏览器开开关关不应让推荐值
  来回跳。

对外 API：

    recommend(total_mb, avail_mb, mod_count, scene, shaderpacks) -> MemoryPlan
    count_mods(inst) / has_shaderpacks(inst) / recommend_for_instance(inst, ...)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

SCENES = ("auto", "vanilla", "light", "pack", "shader")

# 各场景的「期望 Xmx」（MB）。最终推荐值会被物理内存预算压低。
_BASE_MB = {
    "vanilla": 3072,   # 3 GB：原版足够
    "light":   4096,   # 4 GB：几十个模组
    "pack":    6144,   # 6 GB：大整合
    "shader":  7168,   # 7 GB：光影 + 大整合（显存另算，Java 侧多留 1 GB）
}

_SYSTEM_RESERVE_MB = 2048   # 系统/启动器/浏览器常驻
_MIN_MB = 1024              # MC 1.6+ 硬性下限
_MAX_MB = 32768             # 设置页滑块同源上限
_ALIGN = 512
_BUDGET_RATIO = 0.70
_AVAIL_HEADROOM_MB = 1024   # 可用内存至少比 Xmx 多留这么多


@dataclass
class MemoryPlan:
    """一次推荐的结果。``reason_keys`` 由 UI 层逐条交给 i18n 翻译。"""

    mb: int
    scene: str
    mod_count: int
    reason_keys: tuple[str, ...] = field(default_factory=tuple)
    capped: bool = False        # 是否被物理内存预算压低
    low_avail: bool = False     # 是否因实时可用内存不足再降级

    @property
    def gb_label(self) -> str:
        """「1.5 GB」/「4 GB」这类展示值，避免 1024/2048 的小数噪音。"""
        gb = self.mb / 1024.0
        return ("%g GB" % gb) if gb == int(gb) else ("%.1f GB" % gb)


def describe(plan: MemoryPlan, tr) -> str:
    """把 ``reason_keys`` 交给 UI 层的翻译函数拼成一句人话。

    core 不依赖 i18n：传入的 ``tr(key)`` 通常是 ``src.i18n.t``。
    """
    return " ".join(str(tr(k)) for k in plan.reason_keys)


def infer_scene(mod_count: int, shaderpacks: bool = False) -> str:
    """按模组数/光影推断场景；``auto`` 档用。"""
    if shaderpacks:
        return "shader"
    n = max(0, int(mod_count or 0))
    if n == 0:
        return "vanilla"
    if n <= 40:
        return "light"
    return "pack"


def _gpu_reserve_mb(total_mb: int) -> int:
    """核显共享内存预留：内存越大，共享区通常也分得越多。"""
    if total_mb >= 16384:
        return 2048
    if total_mb >= 8192:
        return 1024
    return 512


def recommend(total_mb: int, avail_mb: int = 0, mod_count: int = 0,
              scene: str = "auto", shaderpacks: bool = False) -> MemoryPlan:
    """算出推荐 Xmx。纯函数，不读系统状态（除传入值外），便于单测。

    ``total_mb`` 探测失败（<=0）时按 8 GB 保守估算，而不是假装知道真实容量。
    ``avail_mb`` 为 0 表示不启用实时降级（设置页走这条，推荐值更稳定）。
    """
    actual = infer_scene(mod_count, shaderpacks) if scene in ("auto", "", None) \
        else str(scene)
    if actual not in _BASE_MB:
        actual = "vanilla"
    base = _BASE_MB[actual]

    total = max(0, int(total_mb or 0))
    if total <= 0:
        total = 8192
    budget = int((total - _gpu_reserve_mb(total) - _SYSTEM_RESERVE_MB)
                 * _BUDGET_RATIO)
    budget = max(_MIN_MB, budget)

    mb = max(_MIN_MB, min(base, budget, _MAX_MB))
    mb = (mb // _ALIGN) * _ALIGN
    capped = mb < base

    low_avail = False
    if avail_mb and int(avail_mb) > 0:
        # 温和降级：可用内存不足以给推荐值留 headroom 时，512 MB 一档往下让，
        # 但保底 2048 MB（再低不如不玩）。
        while mb > 2048 and int(avail_mb) < mb + _AVAIL_HEADROOM_MB:
            mb -= _ALIGN
            low_avail = True

    keys = ["mem.reason_" + actual]
    if capped:
        keys.append("mem.reason_capped")
    if low_avail:
        keys.append("mem.reason_low_avail")
    return MemoryPlan(mb=mb, scene=actual, mod_count=max(0, int(mod_count or 0)),
                      reason_keys=tuple(keys), capped=capped,
                      low_avail=low_avail)


def count_mods(inst) -> int:
    """数 mods 目录下的 jar 数量（不读 manifest，快，UI 线程可直调）。"""
    mods_dir = getattr(inst, "mods_dir", None) or os.path.join(
        getattr(inst, "mc_dir", "") or "", "mods")
    try:
        return sum(1 for n in os.listdir(mods_dir)
                   if n.lower().endswith(".jar"))
    except OSError:
        return 0


def has_shaderpacks(inst) -> bool:
    """实例里是否装了光影包（shaderpacks 目录有 zip/jar 即算）。"""
    seen = set()
    for key in ("game_dir", "mc_dir"):
        base = getattr(inst, key, "") or ""
        if not base or base in seen:
            continue
        seen.add(base)
        d = os.path.join(base, "shaderpacks")
        try:
            if any(n.lower().endswith((".zip", ".jar")) for n in os.listdir(d)):
                return True
        except OSError:
            pass
    return False


def recommend_for_instance(inst, total_mb: int = 0, avail_mb: int = 0,
                           scene: str = "auto") -> MemoryPlan:
    """实例级便捷入口：自动数模组 + 探光影 + 调 :func:`recommend`。"""
    return recommend(total_mb=total_mb, avail_mb=avail_mb,
                     mod_count=count_mods(inst), scene=scene,
                     shaderpacks=has_shaderpacks(inst))
