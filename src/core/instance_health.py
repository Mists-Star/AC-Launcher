"""Instance health check（实例体检）— static, Qt-free instance diagnostics.

Composes ``core.mod_check`` conflict findings with performance-mod, JVM/memory,
Java-runtime and launch-argument checks. Findings reuse the same dataclass shape
as ``mod_check`` (i18n-key based ``title/reason/suggestion``) plus an optional
``fix`` descriptor.

Applying a fix **only mutates the ``Instance`` fields** — no I/O, no network,
no writes to the user's game directory. Missing performance mods are reported
but never auto-installed (the launcher stays offline for this feature).

The module imports no Qt so it can be exercised headless in regression tests.
``settings=None`` means "no global config available": checks that would fall
back to global values then use instance fields only.
"""
from __future__ import annotations

import json
import os
import shlex

from . import mod_check
from .mod_check import Finding

SEV_INFO = mod_check.SEV_INFO
SEV_WARNING = mod_check.SEV_WARNING
SEV_CRITICAL = mod_check.SEV_CRITICAL

# 修复描述符的安全等级。本模块只产出 "safe"（纯本地写实例字段）。
FIX_SAFE = "safe"

# 与 crash_analysis.scan_mod_manifests 的上限一致：模组过多时跳过深扫，
# 避免 UI 线程被上百个 jar 的元数据读取拖死。
_MAX_SCAN_JARS = 60

# 加载器家族归类（对齐 mod_check 的 _FABRIC_FAMILY/_FORGE_FAMILY 语义）
_FABRIC_LOADERS = {"fabric", "legacyfabric", "quilt"}
_FORGE_LOADERS = {"forge", "neoforge", "cleanroom"}

# 公认的性能模组推荐集（按加载器家族）。每组是一个「多选一」候选元组：
# 任一命中即视为已满足。只收录社区一致推荐、低风险、收益明确的模组——
# 光影（iris）、indium、c2me 等属场景化/实验性，推荐它们会造成噪音与误伤，
# 故不列入「缺失」建议（但仍参与冲突检测）。
_PERF_EXPECT_FABRIC = [
    ("sodium", "embeddium"),
    ("lithium",),
    ("ferritecore",),
    ("modernfix",),
    ("entityculling",),
]
_PERF_EXPECT_FORGE = [
    ("embeddium", "rubidium"),
    ("ferritecore",),
    ("modernfix",),
    ("entityculling",),
]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _mods_dir(inst) -> str:
    return getattr(inst, "mods_dir", None) or os.path.join(
        getattr(inst, "mc_dir", ""), "mods")


def _jar_names(inst) -> list[str]:
    d = _mods_dir(inst)
    try:
        return sorted(n for n in os.listdir(d)
                      if n.lower().endswith(".jar") and not n.startswith("."))
    except OSError:
        return []


def _loader_family(inst) -> str:
    loader = (getattr(inst, "loader", "") or "").lower()
    if loader in _FABRIC_LOADERS:
        return "fabric"
    if loader in _FORGE_LOADERS:
        return "forge"
    if loader == "optifine":
        return "optifine"
    return "vanilla"


def _installed_ids(inst) -> set[str]:
    """实例 mods 目录里所有 jar 声明的 mod id（小写）。解析失败的 jar 忽略。"""
    from ..crash_analysis import scan_mod_manifests
    ids: set[str] = set()
    for m in scan_mod_manifests(inst):
        mid = (m.get("mod_id") or m.get("id") or "").strip().lower()
        if mid:
            ids.add(mid)
    return ids


def _eff_ram(inst, settings) -> int:
    v = int(getattr(inst, "ram_mb", 0) or 0)
    if v > 0:
        return v
    return int((settings or {}).get("ram_mb", 4096) or 4096)


def _eff_preset(inst, settings) -> str:
    v = (getattr(inst, "jvm_preset", "") or "").strip()
    if v:
        return v
    return ((settings or {}).get("jvm_preset") or "default")


def _fix(action: str, label: str, params: dict | None = None,
         label_kwargs: dict | None = None) -> dict:
    d = {"action": action, "params": params or {}, "safety": FIX_SAFE,
         "label": label}
    if label_kwargs:
        d["label_kwargs"] = label_kwargs
    return d


def _install_fix(label: str) -> dict:
    """网络类修复描述符（round-163）：对话框识别 mode=="install" 后走后台补装。

    它**不能**由 apply_fix 执行——apply_fix 只改实例字段，绝不联网。
    """
    return {"action": "install_loader", "mode": "install",
            "safety": FIX_SAFE, "label": label}


# --------------------------------------------------------------------------- #
# layer 0: install integrity（round-163）
# --------------------------------------------------------------------------- #
def _version_json(mc: str, vid: str) -> str:
    """实例可启动版本 json 的两个合法位置（与 launch_instance 判据一致）。"""
    if not mc or not vid:
        return ""
    for cand in (os.path.join(mc, "versions", vid, f"{vid}.json"),
                 os.path.join(mc, f"{vid}.json")):
        if os.path.isfile(cand):
            return cand
    return ""


def _check_install(inst) -> list[Finding]:
    """安装完整性：版本 json / 加载器版本目录是否真的存在。

    体检此前只有 mods/perf/jvm/java/args，两个「只有原版 json」的实例在
    体检里完全看不出问题，用户点「修复」自然无反馈。本层与启动的
    「已安装」判据共用 core.install.find_installed_loader，缺失即 CRITICAL
    （启动一定触发重装/失败），并提供一键补装按钮。
    """
    findings: list[Finding] = []
    mc = (getattr(inst, "mc_dir", "") or "")
    if not mc or not os.path.isdir(mc):
        return findings
    loader = (getattr(inst, "loader", "") or "").strip().lower()
    version_id = (getattr(inst, "version_id", "") or "").strip()
    game_version = (getattr(inst, "game_version", "") or "").strip()

    def _missing(loader_side: bool, vid: str, extra: dict | None = None) -> Finding:
        if loader_side:
            return Finding(
                kind="loader_missing", severity=SEV_CRITICAL,
                title="health.kind.loader_missing",
                reason="health.reason.loader_missing",
                suggestion="health.fix.loader_missing",
                meta={"loader": loader or "vanilla", "version": vid},
                fix=_install_fix("health.fixlabel.loader_missing"))
        return Finding(
            kind="client_missing", severity=SEV_CRITICAL,
            title="health.kind.client_missing",
            reason="health.reason.client_missing",
            suggestion="health.fix.client_missing",
            meta={"version": vid, **(extra or {})},
            fix=_install_fix("health.fixlabel.client_missing"))

    loader_side = bool(loader and loader != "vanilla")
    if version_id:
        vj = _version_json(mc, version_id)
        if not vj:
            return [_missing(loader_side, version_id)]
    elif loader_side:
        from .install import find_installed_loader
        vid = find_installed_loader(mc, loader, game_version)
        if not vid:
            return [_missing(True, game_version)]
        vj = _version_json(mc, vid)
    else:
        vj = _version_json(mc, game_version)
        if not vj:
            return [_missing(False, game_version)]

    # 父版本（inheritsFrom）也必须存在，否则 mll 解析/启动仍会失败。
    parent = ""
    try:
        with open(vj, "r", encoding="utf-8") as f:
            parent = str(json.load(f).get("inheritsFrom") or "").strip()
    except (OSError, ValueError):
        parent = ""
    if parent and parent != version_id and not _version_json(mc, parent):
        findings.append(Finding(
            kind="base_missing", severity=SEV_WARNING,
            title="health.kind.base_missing",
            reason="health.reason.base_missing",
            suggestion="health.fix.client_missing",
            meta={"base": parent},
            fix=_install_fix("health.fixlabel.client_missing")))
    return findings


# --------------------------------------------------------------------------- #
# layer 1: performance mods (report-only)
# --------------------------------------------------------------------------- #
def _check_perf_mods(inst, settings) -> list[Finding]:
    findings: list[Finding] = []
    family = _loader_family(inst)
    if family == "vanilla":
        return findings      # 原版实例没有「该装的性能模组」概念

    names = _jar_names(inst)
    if not names:
        return findings      # 零模组：不报，避免给纯原版玩家刷提示
    if len(names) > _MAX_SCAN_JARS:
        # round-261：旧代码静默 return，UI 仍显示"检查了 N 个模组"，让人
        # 误以为渲染冲突/性能项也查过了。这里显式产出一条 info 说明边界。
        findings.append(Finding(
            kind="scan_skipped", severity=SEV_INFO,
            title="health.kind.scan_skipped",
            reason="health.reason.scan_skipped",
            suggestion="health.fix.scan_skipped",
            filenames=[],
            meta={"count": len(names), "max": _MAX_SCAN_JARS}))
        return findings

    ids = _installed_ids(inst)
    if not ids:
        return findings      # 元数据全解析失败：宁可不报，也不误报

    # ---- 冲突：同装两个渲染优化模组 ----
    if "sodium" in ids and "embeddium" in ids:
        findings.append(Finding(
            kind="renderer_dup", severity=SEV_WARNING,
            title="health.kind.renderer_dup",
            reason="health.reason.renderer_dup",
            suggestion="health.fix.renderer_dup",
            filenames=[], meta={"a": "Sodium", "b": "Embeddium"}))

    # ---- 冲突：OptiFine 与 Sodium/Iris 同装 ----
    if family == "optifine" or "optifine" in ids or "optifabric" in ids:
        clash = sorted(ids & {"sodium", "embeddium", "iris", "oculus", "rubidium"})
        if clash:
            findings.append(Finding(
                kind="optifine_conflict", severity=SEV_WARNING,
                title="health.kind.optifine_conflict",
                reason="health.reason.optifine_conflict",
                suggestion="health.fix.optifine_conflict",
                filenames=[],
                meta={"mods": ", ".join(clash),
                      "loader": "OptiFine"}))

    # ---- 缺失：推荐集里一个都没装的组 ----
    # OptiFine 实例走 OptiFine 自己的路线，不给它推荐 Sodium 系。
    if family in ("fabric", "forge"):
        expect = _PERF_EXPECT_FABRIC if family == "fabric" else _PERF_EXPECT_FORGE
        missing: list[str] = []
        for group in expect:
            if not (ids & set(group)):
                missing.append(group[0])
        if missing:
            findings.append(Finding(
                kind="perf_mod_missing", severity=SEV_INFO,
                title="health.kind.perf_mod_missing",
                reason="health.reason.perf_mod_missing",
                suggestion="health.fix.perf_mod_missing",
                filenames=[],
                meta={"mods": ", ".join(missing),
                      "loader": family.capitalize()}))
    return findings


# --------------------------------------------------------------------------- #
# layer 2: JVM / memory
# --------------------------------------------------------------------------- #
def _check_jvm(inst, settings) -> list[Finding]:
    findings: list[Finding] = []
    ram = _eff_ram(inst, settings)
    preset = _eff_preset(inst, settings)
    extra = (getattr(inst, "jvm_args", "") or "")

    # 默认预设 + 内存充裕 → 建议整组切 Aikar（一次覆盖 GC / Pretouch /
    # DisableExplicitGC，避免再单发重复卡片）。
    aikar_off = (preset == "default" and ram >= 8192)
    if aikar_off:
        findings.append(Finding(
            kind="aikar_off", severity=SEV_INFO,
            title="health.kind.aikar_off",
            reason="health.reason.aikar_off",
            suggestion="health.fix.aikar_off",
            meta={"mb": ram},
            fix=_fix("set_preset_aikar", "health.fixlabel.set_preset_aikar")))

    # 自定义预设（玩家自己填的参数）→ 逐项检查缺失的常用开关
    if preset == "custom":
        if ram >= 8192 and "-XX:+AlwaysPreTouch" not in extra:
            findings.append(Finding(
                kind="pretouch_missing", severity=SEV_INFO,
                title="health.kind.pretouch_missing",
                reason="health.reason.pretouch_missing",
                suggestion="health.fix.pretouch_missing",
                fix=_fix("append_pretouch", "health.fixlabel.append_pretouch")))

    # G1GC 优化参数组（预设为 aikar/auto 时已内含，跳过）
    if (not getattr(inst, "perf_g1gc", True)) and preset not in ("aikar", "auto"):
        findings.append(Finding(
            kind="g1gc_off", severity=SEV_WARNING,
            title="health.kind.g1gc_off",
            reason="health.reason.g1gc_off",
            suggestion="health.fix.g1gc_off",
            fix=_fix("enable_g1gc", "health.fixlabel.enable_g1gc")))

    # 禁止显式 GC（aikar/auto 已内含 DisableExplicitGC，或已建议切 aikar 时跳过）
    if (not getattr(inst, "perf_disable_explicit_gc", False)) \
            and preset not in ("aikar", "auto") and not aikar_off \
            and "-XX:+DisableExplicitGC" not in extra:
        findings.append(Finding(
            kind="disable_explicit_gc_off", severity=SEV_INFO,
            title="health.kind.disable_explicit_gc_off",
            reason="health.reason.disable_explicit_gc_off",
            suggestion="health.fix.disable_explicit_gc_off",
            fix=_fix("enable_degc", "health.fixlabel.enable_degc")))

    # 内存分配区间
    if ram < 2048:
        findings.append(Finding(
            kind="ram_small", severity=SEV_WARNING,
            title="health.kind.ram_small",
            reason="health.reason.ram_small",
            suggestion="health.fix.ram_small",
            meta={"mb": ram},
            fix=_fix("set_ram", "health.fixlabel.set_ram",
                     {"mb": 4096}, {"mb": 4096})))
    elif ram > 16384:
        findings.append(Finding(
            kind="ram_large", severity=SEV_INFO,
            title="health.kind.ram_large",
            reason="health.reason.ram_large",
            suggestion="health.fix.ram_large",
            meta={"mb": ram},
            fix=_fix("set_ram", "health.fixlabel.set_ram",
                     {"mb": 8192}, {"mb": 8192})))
    return findings


# --------------------------------------------------------------------------- #
# layer 3: Java runtime
# --------------------------------------------------------------------------- #
def _java_major_for(javas: list[dict], path: str) -> int:
    """在扫描结果里按路径找该 java 的 major；找不到返回 0（未知，不判定）。"""
    target = os.path.normcase(os.path.normpath(path))
    for j in javas:
        p = (j.get("path") or "")
        if p and os.path.normcase(os.path.normpath(p)) == target:
            return int(j.get("major") or 0)
    return 0


def _check_java(inst, settings) -> list[Finding]:
    """Java 三档语义（对齐 Lumilio 的 Error / Warning / Info 拆分）。

    * Error   —— 缺可用 Java，或实例/全局指定的 Java 不兼容且没有替代：
                启动一定失败，必须用户处理。
    * Warning —— 指定的 Java 不兼容，但扫描到可自动切换的兼容版本：
                启动器能在启动前换掉（会先确认），不拦路。
    * Info    —— 当前 Java 能跑但不是推荐版本，且已装精确匹配版本：
                只建议切换，不改变任何行为。
    """
    from .java import (required_java_major_for, select_java, scan_javas,
                       find_version_json, is_java_compatible)

    findings: list[Finding] = []
    gv = (getattr(inst, "game_version", "") or "").strip()
    if not gv:
        return findings
    # Loader-aware: Cleanroom is 1.12.2 on Java 21.
    # round-146：有版本 json 时以其 javaVersion 为准（快照/新编号版本）。
    _vjson = find_version_json(getattr(inst, "mc_dir", "") or "",
                               getattr(inst, "version_id", "") or gv)
    need = required_java_major_for(gv, getattr(inst, "loader", "") or "",
                                   version_json=_vjson)

    settings = settings or {}
    inst_path = (getattr(inst, "java_path", "") or "").strip()
    # 生效的 Java：实例指定优先；否则跟随全局——自动模式=扫描选，手动模式=全局路径
    eff_path = inst_path
    if not eff_path and not settings.get("java_auto", True):
        eff_path = (settings.get("java_path") or "").strip()
    # round-163：实例/全局任一「强制」开关为真时，不兼容 Java 不再报错，
    # 改为 Info（玩家已明确接受风险）。
    force = bool(getattr(inst, "java_force", False)) \
        or bool(settings.get("java_force_incompatible", False))

    if eff_path:
        javas = scan_javas()
        major = _java_major_for(javas, eff_path)
        if not major:
            # round-261：编辑器会把路径名推断的版本显示成「约 Java N」，
            # 体检不应沉默到让人以为是已验证；但也不把它当事实报错，只给 Info。
            from .java import java_major_with_source
            guessed, source = java_major_with_source(eff_path)
            if source == "path" and need and not force:
                findings.append(Finding(
                    kind="java_unverified", severity=SEV_INFO,
                    title="health.kind.java_unverified",
                    reason="health.reason.java_unverified",
                    suggestion="health.fix.java_unverified",
                    meta={"need": need, "major": guessed, "path": eff_path}))
        # 只有能从扫描结果确认版本、且确实不兼容时才报（路径不在扫描表里
        # 说明是玩家手填的 JDK，不运行无法得知版本 → 不误报）。
        if major and not is_java_compatible(need, major):
            if force:
                findings.append(Finding(
                    kind="java_forced", severity=SEV_INFO,
                    title="health.kind.java_forced",
                    reason="health.reason.java_forced",
                    suggestion="health.fix.java_forced",
                    meta={"need": need, "have": major}))
            else:
                fixed = select_java(gv, java_auto=True, need_override=need)
                same = bool(fixed) and os.path.normcase(os.path.normpath(fixed)) \
                    == os.path.normcase(os.path.normpath(eff_path))
                if fixed and not same:
                    # 有替代 → Warning：启动前会提示「本次改用 Java N」。
                    f = Finding(
                        kind="java_mismatch", severity=SEV_WARNING,
                        title="health.kind.java_mismatch",
                        reason="health.reason.java_mismatch",
                        suggestion="health.fix.java_mismatch",
                        meta={"need": need, "have": major},
                        fix=_fix("set_java_path", "health.fixlabel.set_java_path",
                                 {"path": fixed}, {"advised": need}))
                else:
                    # 没有替代 → Error：启动一定失败，只能先装 Java。
                    f = Finding(
                        kind="java_mismatch", severity=SEV_CRITICAL,
                        title="health.kind.java_mismatch",
                        reason="health.reason.java_mismatch",
                        suggestion="health.fix.java_mismatch_install",
                        meta={"need": need, "have": major})
                # round-163：无论有没有替代，都给出「仍然使用并强制」的第二修复。
                f.extra_fixes = [
                    _fix("set_java_force", "health.fixlabel.set_java_force",
                          {"path": eff_path}),
                ]
                findings.append(f)
        elif major and major != need:
            # 能跑但不是推荐版本：只有装了精确匹配版本才给 Info。
            fixed = select_java(gv, java_auto=True, need_override=need)
            if fixed and _java_major_for(javas, fixed) == need \
                    and os.path.normcase(os.path.normpath(fixed)) \
                    != os.path.normcase(os.path.normpath(eff_path)):
                findings.append(Finding(
                    kind="java_advice", severity=SEV_INFO,
                    title="health.kind.java_advice",
                    reason="health.reason.java_advice",
                    suggestion="health.fix.java_advice",
                    meta={"need": need, "have": major},
                    fix=_fix("set_java_path", "health.fixlabel.java_advice",
                             {"path": fixed}, {"advised": need})))
    else:
        # 跟随自动：连一个兼容 JDK 都找不到才报（无法自动修 → 只提示装 Java）
        if select_java(gv, java_auto=True, need_override=need) is None:
            findings.append(Finding(
                kind="java_missing", severity=SEV_CRITICAL,
                title="health.kind.java_missing",
                reason="health.reason.java_missing",
                suggestion="health.fix.java_missing",
                meta={"need": need}))
    return findings


# --------------------------------------------------------------------------- #
# layer 4: launch arguments
# --------------------------------------------------------------------------- #
def _check_launch_args(inst) -> list[Finding]:
    findings: list[Finding] = []

    ga = (getattr(inst, "game_args", "") or "").strip()
    if ga:
        from ..launch import parse_game_args
        server, port, extra = parse_game_args(ga)
        if server or port:
            findings.append(Finding(
                kind="residual_server_arg", severity=SEV_WARNING,
                title="health.kind.residual_server_arg",
                reason="health.reason.residual_server_arg",
                suggestion="health.fix.residual_server_arg",
                meta={"server": server or "?", "port": port or "-"},
                # 保留非 server 部分，只剥离残留直连参数
                fix=_fix("clear_game_args", "health.fixlabel.clear_game_args",
                         {"keep": " ".join(extra)})))

    ja = (getattr(inst, "jvm_args", "") or "").strip()
    if ja:
        try:
            shlex.split(ja)
        except ValueError:
            findings.append(Finding(
                kind="malformed_jvm_args", severity=SEV_WARNING,
                title="health.kind.malformed_jvm_args",
                reason="health.reason.malformed_jvm_args",
                suggestion="health.fix.malformed_jvm_args"))
    return findings


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def filter_ignored(inst, findings: list) -> tuple[list, int]:
    """统一应用「忽略误报」清单，返回 (剩余 findings, 忽略条数)。

    round-261：此前只有 ``scan_health`` 走这里，首页 ``quick_check`` 绕过了，
    于是"忽略一处生效处处生效"在部分实例上是假的。任何体检入口的结果在
    对外暴露前都应过这一道。
    """
    inst_id = str(getattr(inst, "id", "") or "")
    if not inst_id or not findings:
        return list(findings or []), 0
    try:
        from . import health_ignore
        kept = [f for f in findings
                if not health_ignore.is_ignored(inst_id, f)]
        return kept, len(findings) - len(kept)
    except Exception:  # noqa: BLE001 - 忽略表坏了也要正常显示体检
        return list(findings), 0


def scan_health(inst, settings: dict | None = None) -> dict:
    """对实例做一次完整体检，返回分区结果 + 计数 + 可修复数。

    Returns {"findings": [Finding, ...], "groups": [{"key", "findings"}],
             "critical": n, "warning": n, "info": n, "scanned": n,
             "fixable": n}
    """
    def _safe(fn, *a):
        try:
            return fn(*a)
        except Exception:  # noqa: BLE001 - 单项检查失败绝不影响整体体检
            return []

    conflict = _safe(mod_check.scan_conflicts, inst)
    conflict_findings = list(conflict.get("findings") or []) if conflict else []

    sections = [
        ("install", _safe(_check_install, inst)),
        ("mods", conflict_findings),
        ("perf", _safe(_check_perf_mods, inst, settings)),
        ("jvm", _safe(_check_jvm, inst, settings)),
        ("java", _safe(_check_java, inst, settings)),
        ("args", _safe(_check_launch_args, inst)),
    ]
    groups = [{"key": k, "findings": fs} for k, fs in sections if fs]
    findings = [f for _k, fs in sections for f in fs]

    # round-248 / 261：过滤玩家主动忽略的误报。所有体检入口（弹窗/页内/
    # 首页摘要）都走同一道过滤；计数按过滤后的算，避免"报 3 项却只显示 2 张卡"。
    findings, ignored = filter_ignored(inst, findings)
    if ignored:
        kept_ids = {id(f) for f in findings}
        groups = [{"key": g["key"],
                   "findings": [f for f in g["findings"] if id(f) in kept_ids]}
                  for g in groups]
        groups = [g for g in groups if g["findings"]]

    n_crit = sum(1 for f in findings if f.severity == SEV_CRITICAL)
    n_warn = sum(1 for f in findings if f.severity == SEV_WARNING)
    n_info = len(findings) - n_crit - n_warn
    # round-261：install 类 fix 由 HealthDialog 走网络安装，apply_fix/_fix_all
    # 执行不了。旧口径把它们也算进「一键修复」，点批量修却提示无可修项。
    _local_fixes = [f.fix for f in findings
                    if isinstance(f.fix, dict)
                    and f.fix.get("safety") == FIX_SAFE
                    and f.fix.get("mode") != "install"]
    fixable = len(_local_fixes)
    installable = sum(1 for f in findings
                      if isinstance(f.fix, dict)
                      and f.fix.get("mode") == "install")
    return {
        "findings": findings,
        "groups": groups,
        "critical": n_crit,
        "warning": n_warn,
        "info": n_info,
        "scanned": (conflict or {}).get("scanned", 0),
        "fixable": fixable,
        "installable": installable,
        "ignored": ignored,
    }


def quick_check(inst, settings: dict | None = None) -> list[Finding]:
    """首页聚合用的廉价体检：安装完整性 / Java / JVM 内存 / 启动参数。

    刻意跳过模组层（读上百个 jar 的元数据会拖住 UI 线程）；完整报告仍走
    ``scan_health``（诊断对话框）。单项失败不影响其余项。
    """
    out: list[Finding] = []
    for fn in (_check_install, _check_java, _check_jvm, _check_launch_args):
        try:
            out.extend(fn(inst, settings) if fn in (_check_java, _check_jvm)
                       else fn(inst))
        except Exception:  # noqa: BLE001 - 单项检查失败绝不影响整体
            continue
    # round-261：快检是首页摘要的数据源，也必须尊重忽略清单，否则玩家
    # 在体检页忽略后，首页仍反复提示同一条误报。
    out, _ = filter_ignored(inst, out)
    return out


def apply_fix(inst, fix: dict) -> bool:
    """按修复描述符改写实例字段。返回是否真的发生了变更（幂等：无变化=False）。"""
    if not isinstance(fix, dict):
        return False
    action = fix.get("action")
    params = fix.get("params") or {}

    if action == "enable_g1gc":
        if not getattr(inst, "perf_g1gc", True):
            inst.perf_g1gc = True
            return True
        return False
    if action == "enable_degc":
        if not getattr(inst, "perf_disable_explicit_gc", False):
            inst.perf_disable_explicit_gc = True
            return True
        return False
    if action == "set_preset_aikar":
        if (getattr(inst, "jvm_preset", "") or "") != "aikar":
            inst.jvm_preset = "aikar"
            return True
        return False
    if action == "set_preset_auto":
        if (getattr(inst, "jvm_preset", "") or "") != "auto":
            inst.jvm_preset = "auto"
            return True
        return False
    if action == "set_ram":
        try:
            mb = int(params.get("mb") or 0)
        except (TypeError, ValueError):
            mb = 0
        if mb > 0 and int(getattr(inst, "ram_mb", 0) or 0) != mb:
            inst.ram_mb = mb
            return True
        return False
    if action == "append_pretouch":
        flag = "-XX:+AlwaysPreTouch"
        args = (getattr(inst, "jvm_args", "") or "").strip()
        if flag in args:
            return False
        inst.jvm_args = (args + " " + flag).strip() if args else flag
        return True
    if action == "set_renderer":
        v = params.get("value") or "auto"
        if (getattr(inst, "renderer", "") or "auto") != v:
            inst.renderer = v
            return True
        return False
    if action == "clear_game_args":
        keep = (params.get("keep") or "").strip()
        if (getattr(inst, "game_args", "") or "").strip() != keep:
            inst.game_args = keep
            return True
        return False
    if action == "set_java_path":
        p = (params.get("path") or "").strip()
        if p and (getattr(inst, "java_path", "") or "") != p:
            inst.java_path = p
            return True
        return False
    if action == "clear_java_path":
        if getattr(inst, "java_path", ""):
            inst.java_path = ""
            return True
        return False
    # round-163：强制使用不兼容 Java（实例级开关）。
    if action == "set_java_force":
        p = (params.get("path") or "").strip()
        changed = False
        if p and (getattr(inst, "java_path", "") or "") != p:
            inst.java_path = p
            changed = True
        if not getattr(inst, "java_force", False):
            inst.java_force = True
            changed = True
        return changed
    if action == "clear_java_force":
        if getattr(inst, "java_force", False):
            inst.java_force = False
            return True
        return False
    # 网络补装由 HealthDialog 识别 mode=="install" 后执行；本函数绝不联网。
    if action == "install_loader":
        return False
    return False


def apply_all_safe(inst, findings: list) -> int:
    """批量应用所有安全修复。返回实际生效的条数。"""
    n = 0
    for f in findings or []:
        fx = getattr(f, "fix", None)
        if fx and fx.get("safety", FIX_SAFE) == FIX_SAFE:
            if apply_fix(inst, fx):
                n += 1
    return n
