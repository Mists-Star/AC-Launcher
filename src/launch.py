"""Launch orchestration: build options, assemble the command, spawn Minecraft.

Re-exports ``find_java`` for Settings backward-compat. The heavy lifting
(install + loader) lives in ``core.install``; here we only compose the launch
options, ask minecraft-launcher-lib for the command line, and spawn the process
with the Java console hidden on Windows. Game output is streamed to a log file
so the future crash-analyzer can read it.
"""
from __future__ import annotations

import os
import sys
import subprocess
import threading

from .core.java import find_java, select_java, required_java_major
from .core.install import install_instance
from .core.mirror import InstallCancelled, abort_requested
from .paths import get_data_dir
from .brand import APP_NAME
from .core.authlib import ensure_authlib
from .accounts import launch_identity

__all__ = ["find_java", "build_options", "get_command", "launch_process", "launch_instance",
           "run_hook_cmd", "run_pre_launch_cmd", "apply_wrapper", "resolve_game_dir",
           "parse_game_args"]

# round-55 JVM 参数预设「Aikar 优化」组（对齐主流预设里社区推荐的 Aikar 调优，
# 多数整合包作者亦沿用此组）。带引号的参数交给 JVM 前由 shlex 保持完整。
def _resolve_heap_conflict(generated: list[str], custom: list[str]) -> list[str]:
    """玩家自定义堆参数优先：剔除生成的 -Xmx/-Xms 中被覆盖的那一项。

    §十六老账：原来无条件把生成的 ``-Xmx{ram}M -Xms{ram/2}M`` 放前面、玩家
    ``-Xmx2G`` 放后面——JVM 取最后的 -Xmx，但 -Xms 仍是 ram/2，ram=8192 时
    得到 ``-Xms4096M -Xmx2G``，直接拒绝启动且 UI 无提示。

    只处理 ``-Xmx<size>`` / ``-Xms<size>`` 两种前缀形式（大小写不敏感）；
    玩家没写的那一项保留生成值。若玩家写的是 ``-XX:MaxHeapSize`` 等其它形式，
    不做推断——那是玩家显式接管，交给 JVM 自己判断。
    """
    has_xmx = any(a[:4].lower() == "-xmx" and len(a) > 4 for a in custom)
    has_xms = any(a[:4].lower() == "-xms" and len(a) > 4 for a in custom)
    if not has_xmx and not has_xms:
        return generated + custom
    # 玩家覆盖 Xmx 时，生成的 Xms 是按**旧 Xmx** 算的（ram/2），留着照样
    # Xms > Xmx → 冲突。必须一起剔除，让 JVM 自己按新堆算初始堆。
    # 只写 Xms 则保留生成的 Xmx（分配量仍是我们在管），只剔除旧 Xms。
    drop_xms = has_xms or has_xmx
    kept = [a for a in generated
            if not ((has_xmx and a[:4].lower() == "-xmx")
                    or (drop_xms and a[:4].lower() == "-xms"))]
    return kept + custom


_AIKAR_FLAGS = [
    "-XX:+UseG1GC",
    "-XX:+UnlockExperimentalVMOptions",
    "-XX:MaxGCPauseMillis=40",
    "-XX:G1NewSizePercent=20",
    "-XX:G1ReservePercent=20",
    "-XX:MaxTenuringThreshold=1",
    "-XX:G1MixedGCLiveThresholdPercent=50",
    "-XX:+ParallelRefProcEnabled",
    "-XX:+DisableExplicitGC",
    "-XX:+AlwaysPreTouch",
]

# round-210 P0：显式选 GC 时，预设组（Aikar / auto）与玩家手填参数里可能仍带
# 互斥 flag。JVM 同时收到 UseG1GC + UseZGC 或 G1* 专用参数会直接拒启动（秒退），
# 而旧代码只在 perf_g1gc 组上做了「显式 GC 跳过」，Aikar 组没跳过。
_G1_ONLY_PREFIXES = ("-XX:G1", "-XX:MaxGCPauseMillis=")
_G1_ONLY_EXACT = frozenset({"-XX:+UseG1GC", "-XX:-UseG1GC"})
_ZGC_ONLY_EXACT = frozenset({
    "-XX:+UseZGC", "-XX:-UseZGC", "-XX:+ZGenerational", "-XX:-ZGenerational",
})


def normalize_gc_flags(args: list[str], gc_mode: str) -> list[str]:
    """剔除与显式 GC 模式互斥的 JVM 参数，返回新列表（纯函数，便于断言）。

    - ``zgc`` / ``zgc_gen``：去掉 G1GC 与所有 G1 专用参数（含预设组注入的）。
    - ``g1`` / ``g1_tuned``：去掉玩家手填的 ZGC 参数。
    - 其它（含 ``""`` / ``follow`` / ``none``）：原样返回。
    """
    mode = (gc_mode or "").strip().lower()
    if mode in ("zgc", "zgc_gen"):
        def _drop(a: str) -> bool:
            return (a in _G1_ONLY_EXACT
                    or a.startswith(_G1_ONLY_PREFIXES))
        return [a for a in args if not _drop(a)]
    if mode in ("g1", "g1_tuned"):
        return [a for a in args if a not in _ZGC_ONLY_EXACT
                and not a.startswith("-XX:Z")]
    return list(args)


def effective_java_auto(settings: dict, inst) -> bool:
    """是否走自动 Java 探测（round-226 P1-1 的单一口径）。

    实例固定了 java_path 时，即使全局「自动检测」开着也必须让位 ——
    ``select_java(java_auto=True)`` 会整段跳过 user_path 分支，玩家的
    实例级设置会被静默忽略（UI 却显示「已固定 Java X」）。
    """
    inst_java = (getattr(inst, "java_path", "") or "").strip()
    return bool(settings.get("java_auto", True)) and not inst_java


def split_args(text: str) -> list[str]:
    """按 shell 语义分词，但**保留 Windows 反斜杠**。

    shlex.split(posix=True) 把反斜杠当转义符吃掉：
    ``-Djava.library.path=C:\\Program Files\\natives`` 会变成
    ``['-Djava.library.path=C:Program', 'Filesnatives']``，JVM 直接报
    ``Unrecognized option``（round-226 P1-4 实测）。做法：先把反斜杠换成
    一个不可能出现在参数里的私有字符，交给 shlex 处理引号，再换回来 ——
    这样 ``-Dfoo="a b"`` 的引号语义完全不变，路径里的反斜杠也原样保留。
    含空格且未加引号的路径仍按标准 shell 语义拆开（用户需自己加引号）。
    """
    import shlex
    guard = "\uE000"
    src = (text or "").replace("\\", guard)
    try:
        toks = shlex.split(src)
    except ValueError:
        toks = src.split()  # 引号不闭合时降级
    return [t.replace(guard, "\\") for t in toks]


def parse_game_args(text: str) -> tuple[str | None, str | None, list[str]]:
    """把「游戏附加参数」字符串拆成 (server, port, extra)。

    ``--server <ip>`` / ``--server=<ip>`` 与 ``--port <p>`` / ``--port=<p>``
    抽出交给 minecraft-launcher-lib 的 options（它会正确追加 ``--server/--port``
    两段式启动参数），其余令牌原样返回，由调用方追加到游戏命令末尾（MC 接受
    尾随参数，与主流的「游戏附加参数」行为一致）。
    """
    toks = split_args(text)
    server: str | None = None
    port: str | None = None
    extra: list[str] = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        if tok.startswith("--server="):
            server = tok.split("=", 1)[1]
            i += 1
            continue
        if tok == "--server" and i + 1 < len(toks):
            server = toks[i + 1]
            i += 2
            continue
        if tok.startswith("--port="):
            port = tok.split("=", 1)[1]
            i += 1
            continue
        if tok == "--port" and i + 1 < len(toks):
            port = toks[i + 1]
            i += 2
            continue
        extra.append(tok)
        i += 1
    return server, port, extra


def resolve_game_dir(inst, settings: dict) -> str:
    """版本隔离 / 自定义游戏目录解析 —— **薄封装**。

    round-228 P2-11：唯一实现在 ``instances.resolve_game_dir_for``。以前这里
    和 ``Instance.game_dir`` 各写一份逐行相同的规则，一侧改了另一侧没跟上
    就会让「UI 写入目录」与「游戏读取目录」脱节（round-227 P1-4）。
    本函数保留签名，是为了不破坏启动链 / 磁盘检查 / 退出命令三处调用方。
    """
    from .instances import resolve_game_dir_for
    return resolve_game_dir_for(inst, settings)


def apply_wrapper(cmd: list[str], wrapper: str) -> list[str]:
    """round-170：把完整 Java 命令交给「包装命令」（对齐主流 wrapper）。

    ``wrapper`` 里可写 ``{java}`` 指定 Java 命令的插入位置；不写则作为前缀。
    整串交给系统 shell，支持引号/环境变量/管道等写法。失败不在这里兜底——
    包装错误由启动失败对话框呈现。
    """
    wrapper = (wrapper or "").strip()
    if not wrapper:
        return cmd
    if sys.platform == "win32":
        java_part = subprocess.list2cmdline(list(cmd))
        line = (wrapper.replace("{java}", java_part) if "{java}" in wrapper
                else f"{wrapper} {java_part}")
        return ["cmd", "/c", line]
    import shlex
    java_part = " ".join(shlex.quote(x) for x in cmd)
    line = (wrapper.replace("{java}", java_part) if "{java}" in wrapper
            else f"{wrapper} {java_part}")
    return ["/bin/sh", "-c", line]


def run_pre_launch_cmd(cmd: str, cwd: str = "", timeout: int = 60) -> tuple[bool, str]:
    """round-170：执行「启动前命令」，**等待完成**（可用来准备文件）。

    返回 ``(成功, 说明)``。超时或非零退出都算失败，由调用方决定是否中止启动；
    输出只保留末尾 400 字符用于错误提示。平台差异：Windows 走 cmd /c，
    其余走 /bin/sh -c，与「启动后 / 退出后命令」同一套写法。
    """
    cmd = (cmd or "").strip()
    if not cmd:
        return True, ""
    try:
        p = subprocess.run(
            cmd,
            cwd=cwd or None,
            shell=True,
            capture_output=True,
            # 启动前命令可能输出中文（中文 Windows 控制台为 GBK）；
            # 不带 errors='replace' 会让子进程解码线程抛 UnicodeDecodeError。
            text=True,
            errors="replace",
            timeout=max(1, int(timeout)),
            creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0)
                           if sys.platform == "win32" else 0),
        )
    except subprocess.TimeoutExpired:
        return False, t_timeout(timeout)
    except Exception as e:  # noqa: BLE001 - 启动前命令失败要可见
        return False, str(e)
    tail = ((p.stdout or "") + (p.stderr or "")).strip()[-400:]
    if p.returncode != 0:
        return False, f"exit {p.returncode}" + (f" · {tail}" if tail else "")
    return True, ""


def t_timeout(seconds: int) -> str:
    """启动前命令超时的提示文案（i18n 惰性解析，便于切换语言）。"""
    from .i18n import t
    return t("launch.pre_cmd_timeout", seconds=seconds)


def run_hook_cmd(cmd: str, cwd: str = "") -> None:
    """执行一条玩家自定义的「启动后/退出后命令」，不阻塞游戏进程。

    整串交给系统 shell（Windows 用 cmd /c 以支持 &&、路径带空格等写法；
    与主流的启动后命令语义一致）。失败静默——钩子绝不影响游戏。
    """
    cmd = (cmd or "").strip()
    if not cmd:
        return
    try:
        subprocess.Popen(
            cmd,
            cwd=cwd or None,
            shell=sys.platform == "win32",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
        )
    except Exception:  # noqa: BLE001 - 钩子失败不影响启动器
        pass


def build_options(
    username: str,
    uuid: str,
    token: str,
    *,
    mc_dir: str,
    java: str,
    ram_mb: int = 4096,
    jvm_args: str = "",
    res=None,
    launcher_name: str = APP_NAME,
    launcher_version: str = "0.1",
    authlib_injector: str | None = None,
    yggdrasil_server: str | None = None,
    renderer: str = "auto",
    perf_g1gc: bool = True,
    perf_disable_explicit_gc: bool = False,
    # round-55 启动高级设置（对齐主流启动游戏/版本设置）：
    game_dir: str | None = None,   # 运行时游戏目录（版本隔离/自定义目录以 mll 的
                                   # gameDirectory 下发）；None = 默认 mc_dir
    jvm_preset: str = "default",   # default/aikar/custom 三档（custom 只看 jvm_args）
    # round-188 内存管理（GC）模式：""/follow 跟随全局、zgc、zgc_gen、g1、
    # g1_tuned、none（不指定）。显式指定时不再注入 G1GC 参数组，避免冲突。
    gc_mode: str = "",
    server: str | None = None,     # --server 直连服务器 IP
    port: str | None = None,       # --port 直连端口
) -> dict:
    """Build the MinecraftOptions dict for command.get_minecraft_command."""
    # round-39 P2-1 加固：ram_mb 非法/过小 → 兜底 2048；确保 Xms ≤ Xmx
    try:
        ram_mb = max(int(ram_mb or 0), 1024)
    except (TypeError, ValueError):
        ram_mb = 2048
    xms = min(max(ram_mb // 2, 512), ram_mb)
    opts: dict = {
        "username": username,
        "uuid": uuid,
        "token": token,
        "executablePath": java,
        "gameDirectory": game_dir or mc_dir,
        "launcherName": launcher_name,
        "launcherVersion": launcher_version,
        "jvmArguments": [f"-Xmx{ram_mb}M", f"-Xms{xms}M"],
        # round-226 P1-14：mll 默认 False，1.12~1.18 的 log4j2 配置
        # （含 Log4Shell 缓解）就不会注入，崩溃堆栈也变薄。mll 只在
        # 版本 json 带 logging 块时才追加参数，老版本自动跳过。
        "enableLoggingConfig": True,
    }
    # round-55 JVM 参数预设（对齐主流「JVM 参数」预设下拉）：
    #   default = 不注入额外调优；aikar = 注入社区推荐 Aikar 组（默认即此组）；
    #   auto  = 智能推荐（round-80）：按内存自动选组——富裕给完整 Aikar，
    #           小内存给轻量 G1GC 组（避免 AlwaysPreTouch 等预占内存挤压堆）；
    #   custom = 只用玩家在 jvm_args 里手填的。实例级 jvm_args 始终叠加在预设之上。
    if jvm_preset == "aikar":
        opts["jvmArguments"] += list(_AIKAR_FLAGS)
    elif jvm_preset == "auto":
        if ram_mb >= 8192:
            opts["jvmArguments"] += list(_AIKAR_FLAGS)
        else:
            opts["jvmArguments"] += [
                "-XX:+UseG1GC",
                "-XX:MaxGCPauseMillis=40",
                "-XX:+UseStringDeduplication",
                "-XX:+DisableExplicitGC",
            ]
    if jvm_args and jvm_args.strip():
        # round-34 加固引号语义；round-226 换 split_args 保留 Windows 路径反斜杠。
        custom = split_args(jvm_args)
        # §十六 Xms/Xmx 冲突：玩家在自定义 JVM 参数里写 -Xmx2G 时，若还留着
        # 按 ram_mb 生成的 -Xms4096M，JVM 直接拒绝启动（Xms > Xmx）。玩家
        # 显式写的堆参数优先，我们生成的那一段按对应项剔除。
        opts["jvmArguments"] = _resolve_heap_conflict(opts["jvmArguments"], custom)
    # round-53 实例级渲染器（对齐主流「版本设置→渲染器」）：
    #   software = 软件 OpenGL 兜底（老显卡 / 虚拟机黑屏 / 缺驱动）；
    #   legacy   = 旧驱动兼容（关共享上下文，LWJGL2 版本防切换卡死）。
    # 两项都是纯 JVM 属性，1.13+ 注入也被忽略，安全。
    if renderer == "software":
        opts["jvmArguments"].append("-Dorg.lwjgl.opengl.Display.allowSoftwareOpenGL=true")
    elif renderer == "legacy":
        opts["jvmArguments"].append("-Dorg.lwjgl.opengl.Display.enableSharedContext=false")
    # round-188 内存管理（GC）下拉（对齐 PCL「内存分配 → 内存管理」）：
    #   zgc      = -XX:+UseZGC（低延迟，吞吐略低）
    #   zgc_gen  = -XX:+UseZGC -XX:+ZGenerational（Java 21+ 分代 ZGC）
    #   g1       = 标准 G1GC
    #   g1_tuned = 调优 G1GC（G1NewSizePercent/G1ReservePercent/短暂停）
    #   none     = 不指定 GC（自己写 jvm_args）
    # 显式选了 GC 时**必须**跳过下面的 G1GC 参数组：ZGC 与 G1GC 互斥，
    # 同时下发 JVM 直接起不来。
    _gc = (gc_mode or "").strip().lower()
    if _gc == "zgc":
        opts["jvmArguments"] += ["-XX:+UseZGC"]
    elif _gc == "zgc_gen":
        opts["jvmArguments"] += ["-XX:+UseZGC", "-XX:+ZGenerational"]
    elif _gc == "g1":
        opts["jvmArguments"] += ["-XX:+UseG1GC"]
    elif _gc == "g1_tuned":
        opts["jvmArguments"] += [
            "-XX:+UseG1GC",
            "-XX:G1NewSizePercent=20",
            "-XX:G1ReservePercent=20",
            "-XX:MaxGCPauseMillis=40",
        ]
    _gc_explicit = _gc in ("zgc", "zgc_gen", "g1", "g1_tuned", "none")
    # round-53 实例级实验性 GC（对齐主流「性能」高级设置）：
    # 默认开 G1GC 参数组（多数整合包作者推荐），关显式 GC 可减少突发停顿。
    # round-56 修重：preset=aikar 时该组 G1GC 参数已在 _AIKAR_FLAGS 注入，
    # 再注入会整组重复（JVM 后者覆盖前者、不崩，但命令冗余且易误导调参）。
    # 此时仅补 Aikar 组缺失的 UseStringDeduplication，语义等价不丢功能。
    if perf_g1gc and not _gc_explicit \
            and jvm_preset not in ("aikar", "auto"):
        opts["jvmArguments"] += [
            "-XX:+UseG1GC",
            "-XX:+UnlockExperimentalVMOptions",
            "-XX:+UseStringDeduplication",
            "-XX:G1NewSizePercent=20",
            "-XX:G1ReservePercent=20",
            "-XX:MaxGCPauseMillis=40",
        ]
    elif perf_g1gc and not _gc_explicit and jvm_preset == "aikar":
        opts["jvmArguments"].append("-XX:+UseStringDeduplication")
    # round-56 修重：_AIKAR_FLAGS 已含 -XX:+DisableExplicitGC，aikar 预设下跳过。
    if perf_disable_explicit_gc and jvm_preset not in ("aikar", "auto"):
        opts["jvmArguments"].append("-XX:+DisableExplicitGC")
    # External / third-party (Yggdrasil) login: route auth through the
    # authlib-injector javaagent so Minecraft talks to the custom server.
    if authlib_injector and yggdrasil_server:
        # round-263 代码级差异第2批：改传官方要求的 API 根 URL。
        # authlib-injector 官方部署形式（README）：
        #   -javaagent:{jar}={验证服务器 URL (API 地址)}
        # 它会从该 URL 自动探测 authserver/sessionserver。旧实现自造一个 JSON
        # 配置文件（authServer/sessionServer/servicesServer）并传本地路径；
        # 这些字段名并非 authlib-injector 识别的配置格式（它用 YAML 的 apiRoot
        # 或直接吃 API 根 URL），外置登录因此无法按官方路径解析。而且固定
        # 配置文件被多账号共享覆盖。直接传 API 根 URL，两个问题一并消除。
        opts["jvmArguments"].append(
            f"-javaagent:{authlib_injector}={yggdrasil_server.rstrip('/')}")
    if res:
        # round-39 P2-1 加固：res 元组缺项/非法 → 跳过自定义分辨率（不传 None）
        try:
            w, h = int(res[0]), int(res[1])
            if w > 0 and h > 0:
                opts["customResolution"] = True
                opts["resolutionWidth"] = str(w)
                opts["resolutionHeight"] = str(h)
        except (TypeError, ValueError, IndexError):
            pass
    # round-55 服务器直连：minecraft-launcher-lib 会在命令尾部追加
    # ``--server <ip> [--port <p>]``，让游戏启动后直接进指定服务器。
    if server:
        opts["server"] = server
        if port:
            opts["port"] = str(port)
    # 最后统一清理：无论来自预设、性能开关还是玩家手填，只要显式选了 GC，
    # 互斥参数一律剔除（顺序放在所有 append 之后，避免漏掉某一路注入）。
    opts["jvmArguments"] = normalize_gc_flags(opts["jvmArguments"], gc_mode)
    return opts


def versions_root(inst, version: str = "") -> str:
    """mll 解析版本 json 用的 .minecraft 根目录（round-78 对齐主流解析器）。

    round-82 起按启动格式（inst.format / detect_format）分流：
    - iso（外来版本隔离）→ mc_dir 本身就是隔离目录，真实 json 扁平躺在
      mc_dir/<version>.json，mll 固定按 ``<root>/versions/<id>/<id>.json`` 解析，
      把解析根指到 mc_dir 的上级两层（原 .minecraft），让 mll 直接食用玩家真实
      json——重建、伪造一律不发生（即「按他的格式启动」）。
    - 其余布局（AC 自有 / 原版共享 / 其它整合布局的 .minecraft）
      根即 mc_dir；`<mc>/<version>.json` 特征兜底自适应，改装/奇怪目录也尽量
      按外来隔离式扁平布局解析（round-78）。
      注：AC 自有布局与原版共享 .minecraft 的**解析根相同**（都是 mc_dir），
      区别在数据是否共享，不在版本 json 定位——故 round-135 的 "ac" 档
      不改变这里的分流结果。
    """
    mc = getattr(inst, "mc_dir", "")
    if not mc:
        return ""
    version = version or getattr(inst, "version_id", "") or getattr(inst, "game_version", "")
    try:
        # round-164：布局判定统一收拢到 instances.layout_of——启动、补全、
        # 体检共用同一口径，避免「识别为隔离布局却把版本文件补进嵌套目录」。
        from .instances import layout_of
        return layout_of(inst, version).get("versions_root") or mc
    except Exception:  # noqa: BLE001 - 检测失败退回特征兜底
        pass
    if version and os.path.isfile(os.path.join(mc, f"{version}.json")):
        return os.path.dirname(os.path.dirname(os.path.normpath(mc)))
    return mc


def _read_options_file(fpath: str) -> dict[str, str]:
    """读 options.txt / options_fullscreen.txt（`key:value` 逐行）。"""
    data: dict[str, str] = {}
    if not os.path.exists(fpath):
        return data
    try:
        with open(fpath, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                if ":" in line:
                    k, _, v = line.partition(":")
                    data[k] = v
    except OSError:
        return {}
    return data


def _write_options_file(fpath: str, data: dict[str, str]) -> None:
    try:
        with open(fpath, "w", encoding="utf-8") as f:
            for k, v in data.items():
                f.write(f"{k}:{v}\n")
    except OSError:
        pass


def _apply_game_window_mode(mc_dir: str, window_mode: str) -> None:
    """Make the launched Minecraft honor the chosen window mode.

    ``minecraft-launcher-lib`` exposes no fullscreen option, so we write the
    game's own ``options.txt`` ``fullscreen`` flag. For MC 1.20+ the
    fullscreen state is also stored in ``options_fullscreen.txt``.
    Vanilla MC has no native borderless fullscreen (needs OptiFine/Sodium),
    so ``borderless`` falls back to ordinary fullscreen.
    """
    if not mc_dir or not os.path.isdir(mc_dir):
        return
    full = window_mode in ("fullscreen", "borderless")
    for fname in ("options.txt", "options_fullscreen.txt"):
        fpath = os.path.join(mc_dir, fname)
        data = _read_options_file(fpath)
        data["fullscreen"] = "true" if full else "false"
        _write_options_file(fpath, data)


# 亮度覆盖的合法区间：0 = 全黑，1 = 默认，>1 = 提亮（1.12.2 的经典全亮写法）。
GAMMA_MIN = 0.0
GAMMA_MAX = 10.0


def _apply_game_gamma(mc_dir: str, settings: dict) -> None:
    """把设置里的「亮度（gamma）覆盖」写进 ``options.txt``。

    与窗口模式不同，这里只写 ``options.txt``（fullscreen 那份没有 gamma 键）。
    只**启动前写入**、退出后**不还原** —— 需求就是「改了就一直生效」；如果在
    退出时再写一遍，反而会把玩家在游戏里手调的值抹掉。

    注意：老版本（1.12.2 及更早）会把 options.txt 里的 gamma 直接当光源亮度
    系数用，>1 就是常见的「全亮」；1.19+ 的选项系统把 gamma 夹在 0–1，
    此时写再大也可能被游戏自己限制（提示里已说明，需光影/资源包才能全亮）。
    """
    if not mc_dir or not os.path.isdir(mc_dir):
        return
    if not isinstance(settings, dict) or not settings.get("gamma_override", False):
        return
    try:
        val = float(settings.get("gamma_value", 1.0))
    except (TypeError, ValueError):
        return
    val = max(GAMMA_MIN, min(GAMMA_MAX, val))
    fpath = os.path.join(mc_dir, "options.txt")
    data = _read_options_file(fpath)
    data["gamma"] = f"{val:g}"
    _write_options_file(fpath, data)



def _apply_user_type(cmd: list[str], user_type: str) -> list[str]:
    """按账号类型修正 mll 硬编码的 ``--userType msa``。

    minecraft-launcher-lib 8.0 的 ``command.replace_arguments`` 把
    ``${user_type}`` 无条件替换成 ``msa``（command.py:60）。正版账号正确，
    但离线/外置账号应是 ``legacy``：userType 决定 1.19+ 聊天签名能力，离线
    账号冒充 msa 会在签名服务器上被拒。只在 ``--userType`` 的下一个 token
    上精确替换，不碰命令行里其他 ``msa`` 字样（如路径/类名）。
    """
    if not user_type:
        return cmd
    out = list(cmd)
    for i, tok in enumerate(out[:-1]):
        if tok == "--userType":
            out[i + 1] = user_type
            break
    return out


def get_command(version: str, mc_dir: str, options: dict) -> list[str]:
    """Return the java command line for a version via minecraft-launcher-lib."""
    import minecraft_launcher_lib

    cmd = minecraft_launcher_lib.command.get_minecraft_command(
        version, mc_dir, options)
    # round-263：mll 恒写 msa，按账号类型修正离线/外置身份。
    return _apply_user_type(cmd, options.get("ac_user_type", ""))


def _version_has_natives(version: str, mc_dir: str) -> bool:
    """只读判断一个版本（含继承）是否声明了原生库（natives）。

    Java.library.path 目录只在确有 natives 依赖时才需要解压；原版 1.12.2-
    用 minecraftArguments 的版本同样带 natives。返回 False 时启动方不用建
    natives 目录、也无需注入 --nativesDirectory。
    """
    import json as _json
    try:
        with open(os.path.join(mc_dir, "versions", version, f"{version}.json"),
                  "r", encoding="utf-8") as _f:
            data = _json.load(_f)
    except OSError:
        return False
    if data.get("inheritsFrom"):
        # 继承父版本：父版本的 natives 也不能漏（粗略：只要继承就按有 natives 处理）
        return True
    return any(isinstance(lib, dict) and bool(lib.get("natives")) for lib in data.get("libraries", []))


def _classpath_entries(cmd: list[str]) -> list[str]:
    """抽出 -cp 之后的所有 classpath 条目。"""
    for i, a in enumerate(cmd):
        if a == "-cp" and i + 1 < len(cmd):
            return [e for e in cmd[i + 1].split(os.pathsep) if e]
    return []


def _missing_classpath(cmd: list[str]) -> list[str]:
    """返回 classpath 中磁盘上不存在的条目。"""
    return [e for e in _classpath_entries(cmd) if not os.path.isfile(e)]


def _needs_repair(missing: list[str]) -> bool:
    """仅缺 natives 分类器 dll jar 的缺失可在启动前安全忽略。

    这类 jar 的唯一作用是用压缩包携带 .dll，运行时 dll 已被 _prepare_natives
    解压到 java.library.path，JVM 并不从 classpath 加载它。除此之外的任何缺失
    （lwjgl-platform 基础包、游戏主库等）都会让 JVM 一起动就崩 → 必须修复。
    """
    if not missing:
        return False
    import re as _re
    purely_natives = [
        p for p in missing
        if _re.search(r"-natives-[A-Za-z0-9_.-]+\.jar$", os.path.basename(p))
    ]
    return len(purely_natives) < len(missing)


def _library_expectations(vjson_path: str) -> dict[str, tuple[str, int]]:
    """从版本 json 收集 ``libraries/<rel> -> (sha1, size)``，供补库校验。

    round-226 P1-9：以前补库只判 ``len(content)>1000``，BMCLAPI 返回
    200 的 HTML 错误页会被当 jar 写进 classpath 并永久占位。
    """
    out: dict[str, tuple[str, int]] = {}
    try:
        import json as _json
        with open(vjson_path, "r", encoding="utf-8") as f:
            data = _json.load(f)
    except Exception:  # noqa: BLE001 - 拿不到 json 就退回 magic 校验
        return out
    for lib in (data.get("libraries") or []):
        if not isinstance(lib, dict):
            continue
        dl = lib.get("downloads") or {}
        arts = [dl.get("artifact")]
        cls = dl.get("classifiers") or {}
        if isinstance(cls, dict):
            arts.extend(cls.values())
        for art in arts:
            if not isinstance(art, dict) or not art.get("path"):
                continue
            try:
                size = int(art.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            out[str(art["path"]).replace("\\", "/")] = (
                str(art.get("sha1") or ""), size)
    return out


def _prepare_natives(version: str, mc_dir: str, *, on_repair: callable | None = None) -> str | None:
    """启动前把原生库解压到 java.library.path 指向的目录（对齐主流做法）。

    关键：minecraft-launcher-lib 的 :func:`command.get_minecraft_command` 只拼
    classpath、**从不解压 natives**——LWJGL/OpenAL 的 dll 缺省会触发
    ``NativeLibraryNotFound``，游戏进程立即以 exit 1 崩溃（正是「启动即秒退」的主因）。
    这里在每次启动前显式 ``extract_natives`` 到 ``versions/<version>/natives``，
    并把该目录通过 ``options["nativesDirectory"]`` 回传给命令构造，保证
    ``-Djava.library.path`` 与真实解压位置一致。

    返回 natives 目录；无 natives 依赖或解压失败返回 None（调用方回退 mll 默认）。
    """
    import minecraft_launcher_lib.natives as _nat

    if not _version_has_natives(version, mc_dir):
        return None
    natives_dir = os.path.join(mc_dir, "versions", version, "natives")
    try:
        os.makedirs(natives_dir, exist_ok=True)
        # extract_natives 幂等：覆盖同名 dll，仅当某些 jar 缺失时才抛错
        _nat.extract_natives(version, mc_dir, natives_dir)
        return natives_dir
    except Exception:  # noqa: BLE001 - 缺 natives jar/损坏 → 走补全
        if on_repair is not None:
            try:
                on_repair()
            except Exception:  # noqa: BLE001
                pass
        try:
            os.makedirs(natives_dir, exist_ok=True)
            _nat.extract_natives(version, mc_dir, natives_dir)
            return natives_dir
        except Exception:  # noqa: BLE001 - 补全仍失败 → 回退，启动让 crash 分析兜底
            return None


def _emit_step(callback, key: str) -> None:
    """向进度回调报告启动阶段（对齐主流的「启动检查步骤」）。

    mll 的 CallbackDict 只认 setStatus/setProgress/setMax；这里额外读
    可选的 ``setStep`` 键（ProgressWorker 已注入），让对话框能逐行点亮
    「检查环境 → 安装版本 → 补齐库 → 预检 → 启动」。失败静默，不拦启动。

    round-240 可观测性：同时把「阶段 + 距上一阶段的耗时」追加到
    ``<data>/launch_timing.log``。玩家反馈「点启动后等待时间长」但启动器
    没有任何耗时日志，无法定位瓶颈。此日志纯诊断、失败静默、不影响启动。
    """
    import time as _time
    try:
        now = _time.monotonic()
        prev_t = getattr(_emit_step, "_last_t", None)
        prev_k = getattr(_emit_step, "_last_k", "")
        # 上一次启动的 "start" 到这次的 "check" 可能隔几分钟，不算进本次。
        if key == "check":
            prev_t, prev_k = None, ""
        delta_ms = int((now - prev_t) * 1000) if prev_t is not None else 0
        _emit_step._last_t, _emit_step._last_k = now, key
        from .paths import get_data_dir
        p = os.path.join(get_data_dir(), "launch_timing.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write("%s  step=%-10s  +%d ms  (prev=%s)\n" %
                    (_time.strftime("%H:%M:%S"), key, delta_ms, prev_k or "-"))
    except Exception:  # noqa: BLE001 - 诊断日志绝不能影响启动
        pass
    if callback and hasattr(callback, "get"):
        try:
            f = callback.get("setStep")
            if callable(f):
                f(key)
        except Exception:  # noqa: BLE001
            pass


def _priority_bits(priority: str) -> int:
    """Map a config priority value to Windows process-creation flag bits.

    Uses the native CreateProcess flags directly (no psutil dependency):
    CREATE_HIGH_PRIORITY_CLASS (0x80) / CREATE_REALTIME_PRIORITY_CLASS
    (0x100). Values are OR-safe with CREATE_NO_WINDOW. Non-Windows and
    unknown values return 0 (normal priority).
    """
    if sys.platform != "win32":
        return 0
    return {
        "high": 0x00000080,
        "realtime": 0x00000100,
    }.get(priority, 0)


def launch_process(cmd: list[str], mc_dir: str, log_path: str | None = None,
                   priority: str = "normal"):
    """Spawn Minecraft. Hides the Java console on Windows (CREATE_NO_WINDOW).

    When ``log_path`` is given, stdout+stderr go to that file (no pipe buffer).
    Otherwise a daemon thread drains the pipes so Minecraft never blocks.
    ``priority`` ("normal"/"high"/"realtime", round-69) is applied through the
    Windows creation flags at spawn time. Returns (proc, log_file_or_None).
    """
    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        creationflags |= _priority_bits(priority)

    logf = None
    if log_path:
        try:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            logf = open(log_path, "w", encoding="utf-8", errors="replace")
        except OSError:
            logf = None

    if logf is not None:
        proc = subprocess.Popen(
            cmd, cwd=mc_dir, stdout=logf, stderr=subprocess.STDOUT, creationflags=creationflags
        )
        return proc, logf

    proc = subprocess.Popen(
        cmd,
        cwd=mc_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
        # round-268：mod 日志在中文系统可能混编 GBK；不加 errors='replace'
        # 会让解码抛异常、_drain 线程退出不再消费管道，64KB 写满后游戏卡死。
        text=True,
        errors="replace",
    )

    def _drain(stream) -> None:
        try:
            for _ in stream:
                pass
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_drain, args=(proc.stdout,), daemon=True).start()
    return proc, None


def _find_installed_loader(mc_dir: str, loader: str, game_version: str) -> str | None:
    """薄转发：实现在 core.install（体检完整性层共用同一真理源）。"""
    from .core.install import find_installed_loader
    return find_installed_loader(mc_dir, loader, game_version)


def _java_detected_text() -> str:
    """round-163：列出已检测到的 Java（最多 5 条）供报错信息使用。

    ``scan_javas(deep=True)`` 有 5 分钟缓存，重复调用不会反复全盘扫描。
    """
    try:
        from .core.java import scan_javas
        items = []
        for _j in scan_javas(deep=True):
            _m = int(_j.get("major") or 0)
            if _m <= 0:
                continue
            items.append(f"Java {_m} · {os.path.basename(os.path.dirname(_j.get('path') or ''))}")
            if len(items) >= 5:
                break
        return "\n".join(items) or "—"
    except Exception:  # noqa: BLE001 - 扫描失败不影响报错本身
        return "—"


def launch_instance(
    inst,
    account: dict,
    settings: dict,
    *,
    callback=None,
    log_dir: str | None = None,
    # round-83 服务器收藏一键直连：非空时覆盖 game_args / 全局里的 --server/--port，
    # 用于「收藏服务器 → 用当前实例直连启动」而不用手改实例的附加参数。
    server_override: str | None = None,
    port_override: str | None = None,
    # round-153 启动前 Java 确认：非空 = 玩家已同意「本次改用 Java N」，
    # 直接使用该路径，不再走 select_java 的静默切换。
    java_override: str = "",
    # round-163 强制使用不兼容 Java：True 时不再因手动 Java 不兼容而拦截/
    # 自动切换，改由调用方（启动前确认框的三选一）显式授权。
    force_java: bool = False,
    # round-267 存档层「直接进入世界」：调用方给一次性的额外游戏参数
    # （如 --quickPlaySingleplayer <目录名>），只作用于本次启动、不写回实例，
    # 也不进 game_args —— 否则「进入过一次世界」会变成永久自动进世界。
    extra_game_args: list[str] | None = None,
):
    """Install (if needed) + assemble command + spawn. Returns (proc, log_path).

    ``force_java=True``：玩家已明确要求「本次就用这个不兼容的 Java」，
    兼容性检查只提示不拦截（不再自动切换，也不抛 err.java_compat_missing）。

    Returns ``(proc, log_path, degraded)``；``degraded`` 非空表示补库未补齐
    但仍宽容启动了，UI 不能把这种「缺库秒退高风险」记成一次干净的成功。
    """
    degraded = ""
    # round-41 玩家视角加固：实例目录被玩家删了 / 移动后点启动——
    # 给友好中文错误而不是裸 FileNotFoundError（玩家看不懂原始异常）。
    if not os.path.isdir(inst.mc_dir):
        from .i18n import t as _t
        raise RuntimeError(
            _t("err.launch_missing_dir", default="实例目录不存在（{path}）——可能已被移动或删除。请删除该实例后重新扫描导入。", path=inst.mc_dir)
        )
    # round-52 启动阶段上报：检查启动环境（给启动进度对话框点第 1 步）。
    _emit_step(callback, "check")
    # round-48 共享 libraries 去重 / round-175 共享 assets 去重：只作用于
    # AC 自建实例（审查 P0-4）。旧判定只有 `not external`，会把「复制导入」
    # 的外来完整客户端也套上池——既违反 round-92「绝不改外来布局」，又让
    # 下方补库写 jar 穿透联接污染全局池。失败只退回独立目录，不影响启动。
    try:
        from .core.shared_libs import (ensure_shared_assets,
                                       ensure_shared_libraries,
                                       should_use_shared_pool)
        if should_use_shared_pool(inst):
            ensure_shared_libraries(inst.mc_dir)
            ensure_shared_assets(inst.mc_dir)
    except Exception:  # noqa: BLE001
        pass
    # Per-instance Java (instance.java_path) wins over the global setting; the
    # global setting wins over auto-detect. This lets one instance pin a JDK
    # without disturbing the launcher-wide default.
    inst_java = (getattr(inst, "java_path", "") or "").strip()
    user_java_global = (settings.get("java_path") or "").strip()
    user_java = inst_java or user_java_global
    # 版本已完整安装时跳过 install/repair，零下载直接启动（round-34 修复）：
    # ⚠️ 之前对 AC 创建的加载器实例（version_id 空）检查基础版 json——
    # 装了 Fabric/Forge 后 `versions/<mcver>/<mcver>.json` 必然存在，导致
    # 二次启动跳过安装并用 game_version（原版）启动，加载器静默失效。
    # 正确判据：加载器实例必须匹配 <loader> 相关的 version json
    # （fabric-loader-0.15.11-1.20.1 / 1.20.1-forge-47.2.0 等）。
    import os as _os
    # round-245 P0：矛盾元数据自愈（version_id 与 loader/game_version 对不上
    # 时，启动永远 "Version not found"，补全也装错版本）。先清掉陈旧 id，
    # 让下面的判定/install 走当前正确的 loader + game_version。
    from .core.instance_meta import heal_version_id
    heal_version_id(inst)
    _loader = (getattr(inst, "loader", "") or "").strip().lower()
    _skip = False
    installed = inst.version_id or inst.game_version
    if inst.version_id:
        # 基线版本隔离布局：导入实例为隔离目录时 mc_dir 直接就是 versions/<id> 目录，真实 json 躺在
        # mc_dir/<id>.json —— 两种布局任一命中都算「已安装」，直接按玩家的
        # 真实 json 启动；绝不往用户实例里塞假补全。
        _skip = _os.path.isfile(_os.path.join(
            inst.mc_dir, "versions", inst.version_id, f"{inst.version_id}.json")) \
            or _os.path.isfile(_os.path.join(
            inst.mc_dir, f"{inst.version_id}.json"))
    elif _loader and _loader != "vanilla":
        # AC 创建加载器实例：按加载器版本 json 判定已安装（NeoForge 1.21+ /
        # Cleanroom 的 id 不含 MC 版本，需按 inheritsFrom 匹配，见 helper）。
        installed = _find_installed_loader(inst.mc_dir, _loader, inst.game_version)
        _skip = installed is not None
        installed = installed or inst.game_version
    else:
        # 原版实例
        _skip = _os.path.isfile(_os.path.join(
            inst.mc_dir, "versions", inst.game_version, f"{inst.game_version}.json"))
    _gate_key = ""
    if not _skip:
        # round-52 阶段上报：安装/修复游戏版本（点第 2 步）。
        _emit_step(callback, "install")
        # round-203：同一实例的安装（手动「补全文件」/ 另一个启动）正在跑时，
        # 先等它结束再补。两条 install 并行写同一批 .part 会重复下载、互相
        # 覆盖，表现为「总有好几个下载一起占带宽」。
        try:
            from .core.dl_gate import claim, inst_key, wait_free
            from .core.mirror import InstallCancelled, active_context
            _gate_key = inst_key(getattr(inst, "mc_dir", "") or "")
            if not claim(_gate_key):
                from .i18n import t as _t
                _st = (callback.get("setStatus")
                       if callback and hasattr(callback, "get") else None)
                if _st:
                    _st(_t("status.wait_download"))
                _ctx = active_context()

                def _aborted(_c=_ctx):
                    return _c is not None and _c.aborted

                if not wait_free(_gate_key, timeout=180, should_abort=_aborted):
                    if _aborted():
                        raise InstallCancelled("install cancelled by user")
                    # 等不到（前一个下载卡住）：不退化成「启动没反应」，
                    # 放弃闸门继续走 install（幂等，最坏是多下一次）。
                    from .core.dl_gate import release
                    release(_gate_key)
                    _gate_key = ""
        except InstallCancelled:
            raise
        except Exception:  # noqa: BLE001 - 闸门异常不阻断启动
            _gate_key = ""
        try:
            installed = install_instance(
                inst,
                java_auto=settings.get("java_auto", True),
                java_path=user_java,
                mirror=settings.get("download_mirror", "official"),
                proxy=settings.get("download_proxy", ""),
                callback=callback,
            )
        finally:
            if _gate_key:
                try:
                    from .core.dl_gate import release
                    release(_gate_key)
                except Exception:  # noqa: BLE001
                    pass
    # Prefer the scanned versions/<id> folder name (version_id) when present —
    # it is what minecraft-launcher-lib resolves versions by, and differs from
    # the base game_version for imported instances (e.g. "1.20.1-forge-47.2.0").
    # For AC-created instances version_id is empty, so we fall back to the
    # version install_instance actually installed.
    version = inst.version_id or installed
    # round-78：mll 解析版本 json 的根目录——外国启动器版本隔离实例指向原
    # .minecraft（mc_dir 上级两级），其余布局就是 mc_dir 本身。
    vroot = versions_root(inst, version)
    # select_java takes java_auto / user_path as KEYWORD-only args — passing the
    # bool positionally raised TypeError and broke every launch.
    # round-226 P1-1：口径收在 effective_java_auto()，与
    # core.java.java_plan 一致（实例固定 Java 时自动检测必须让位）。
    java_auto = effective_java_auto(settings, inst)
    # Cleanroom is a 1.12.2 fork whose 0.7.x builds run on Java 25 — the version
    # table alone would select Java 8 and the client would fail to load classes.
    from .core.java import find_version_json, required_java_major_for
    # round-146：优先用版本 json 的真实 javaVersion；快照（25w14craftmine）
    # 只有 json 里才写对要求，纯 ID 推断会误判成「需要 Java 25」。
    _vjson = find_version_json(getattr(inst, "mc_dir", ""),
                               version or getattr(inst, "game_version", ""))
    _need = required_java_major_for(inst.game_version, inst.loader, version_json=_vjson)
    # round-228 P1-10：路径检查必须在 select_java **之前**。固定 Java 路径失效时
    # select_java 只会返回 None，下面的「未找到兼容 Java」会先命中，于是
    # err.java_path_invalid 这条正确文案永远走不到，玩家被支去装 Java 也没用。
    if not java_override and not java_auto and user_java and not os.path.isfile(user_java):
        from .i18n import t as _t
        raise RuntimeError(
            _t("err.java_path_invalid", default="指定的 Java 路径不存在：{path}\n请在 设置 → Java 里重新选择，或开启「自动检测」。", path=user_java)
        )
    if java_override:
        java = java_override
    else:
        java = select_java(inst.game_version, java_auto=java_auto,
                           user_path=user_java, need_override=_need)
    # round-46：select_java 返回 None = 没有任何兼容该 MC 版本的 Java。
    # 之前会 fallback find_java()/裸 "java" → 老版本被高版本 Java 启动 → 崩 exit 1。
    if not java:
        from .i18n import t as _t
        need = _need
        raise RuntimeError(
            _t("err.java_compat_missing_list",
               default="此版本需要 Java {need}，未找到兼容的 Java 运行时。\n"
                       "已检测到：{detected}\n"
                       "请安装 Java {need}，或在 设置 → Java 开启「允许强制使用不兼容的 Java」。",
               need=need, detected=_java_detected_text())
        )
    # round-93 「Use Javaw.exe pls」根治。两条线同时处理：
    #   1) Windows 下统一用 javaw.exe 拉起游戏。PCL/HMCL 等导入客户端（尤其
    #      1.8.x）的 native 层会检测启动进程名——用 java.exe（会带出控制台
    #      窗口）启动时，客户端直接弹无标题英文框 "Use Javaw.exe pls" 且无
    #      引导（该字符串来自被导入客户端，非启动器代码；「选了 Java 还弹」即此现象）。
    #      主流启动器一律以 javaw.exe 启动，这里把选到的 java.exe 归一为同
    #      目录 javaw.exe，弹窗源随之消失。
    #   2) 手动固定 Java 与版本要求不匹配（如拿 Java 17 跑需 Java 8 的 1.8.9）
    #      → 老客户端模块系统直接崩（InaccessibleObjectException）+ 启动必
    #      失败且无提示（实测场景）。此时优先自动切换到兼容的已装
    #      Java 并明示；无可用才中文报错，绝不无声把玩家丢给游戏。
    if java:
        from .core.java import scan_javas as _scan_javas
        from .core.java import java_major as _java_major
        # (_need already includes the Cleanroom → 25 override above)
        _jmajor = 0
        _norm = os.path.normcase(os.path.normpath(java))
        for _j in _scan_javas(deep=False):
            if os.path.normcase(os.path.normpath(_j["path"])) == _norm:
                _jmajor = int(_j.get("major") or 0)
                break
        if not _jmajor:
            _jmajor = _java_major(str(os.path.basename(java)))
        if not _jmajor:
            # 兜底：手动路径不在扫描结果里时，从目录名（java17 / jre1_8）解析
            import re as _re
            _m = _re.search(r"(?:jdk|jre|java|openjdk)[-_ ]?(\d{1,2})",
                            java, flags=_re.IGNORECASE)
            if _m:
                _n = int(_m.group(1))
                _jmajor = 8 if _n == 1 else _n
        from .core.java import is_java_compatible as _java_ok
        if _jmajor and not _java_ok(_need, _jmajor):
            if force_java:
                # round-163：玩家已显式授权「本次就用这个不兼容的 Java」——
                # 不切换、不拦错，仅通过状态栏明示后果。
                from .i18n import t as _t
                _warn = callback.get("setStatus") if callback and hasattr(callback, "get") else None
                if callable(_warn):
                    _warn(_t("launch.java_forced",
                             major=_jmajor, need=_need,
                             default="已按你的要求强制使用 Java {major}（该版本建议 Java {need}）"))
            else:
                # 手动路径版本不符 → 尝试自动找一个兼容 Java；找到就切换并明示
                _alt = None
                if not java_auto:
                    _alt = select_java(inst.game_version, java_auto=True,
                                       need_override=_need)
                if _alt and _alt != java:
                    from .i18n import t as _t
                    _warn = callback.get("setStatus") if callback and hasattr(callback, "get") else None
                    if callable(_warn):
                        _warn(_t("launch.java_mismatch_auto",
                                 default="所选 Java {jv} 不适用于此版本（需要 Java {need}），已自动改用 {used}",
                                 jv=f"Java {_jmajor}", need=_need,
                                 used=os.path.basename(os.path.dirname(_alt))))
                    java = _alt
                elif not _alt:
                    from .i18n import t as _t
                    raise RuntimeError(
                        _t("err.java_compat_missing_list",
                           default="此版本需要 Java {need}，未找到兼容的 Java 运行时。\n"
                                   "已检测到：{detected}\n"
                                   "请安装 Java {need}，或在 设置 → Java 开启「允许强制使用不兼容的 Java」。",
                           need=_need, detected=_java_detected_text())
                    )
        if sys.platform == "win32" and java.lower().endswith("java.exe"):
            _javaw = os.path.join(os.path.dirname(java), "javaw.exe")
            if os.path.isfile(_javaw) and java != _javaw:
                java = _javaw
                from .i18n import t as _t
                _warn = callback.get("setStatus") if callback and hasattr(callback, "get") else None
                if callable(_warn):
                    _warn(_t("launch.switch_javaw",
                             default="已自动切换为 javaw.exe 启动（避免老客户端弹提示）"))
    if not os.path.isfile(java):
        from .i18n import t as _t
        raise RuntimeError(
            _t("err.java_missing", default="未找到可用的 Java 运行时。\n请到 设置 → Java 安装一个（或开启自动检测）。")
        )
    # round-55 启动高级设置（对齐主流「启动游戏/版本设置」）：全局默认 + 实例覆盖。
    # game_dir 先解析出来——窗口模式 options.txt 也要写到运行时目录才生效。
    game_dir = resolve_game_dir(inst, settings)
    try:
        os.makedirs(game_dir, exist_ok=True)  # 版本隔离 / 自定义目录首启前建好
    except OSError:
        pass
    jvm_preset = (getattr(inst, "jvm_preset", "") or "").strip() \
        or settings.get("jvm_preset", "default")
    if jvm_preset not in ("default", "aikar", "auto", "custom"):
        jvm_preset = "default"
    # 游戏附加参数：--server/--port 走 mll 直连，其余令牌追加到命令尾部
    game_args = (getattr(inst, "game_args", "") or "").strip() \
        or settings.get("game_args", "")
    # round-187 实例级「自动进入服务器」：填了 IP:端口 就相当于每次启动都带
    # --server/--port。优先级低于 round-83 的收藏服务器直连（一次性覆盖），
    # 高于全局 game_args —— 它是实例自己的属性，跟实例走。
    auto_server = (getattr(inst, "auto_server", "") or "").strip()
    if auto_server and not server_override and "--server" not in game_args:
        ip, _, port = auto_server.partition(":")
        if ip:
            game_args = (game_args + " --server " + ip).strip()
            if port.strip():
                game_args += " --port " + port.strip()
    _server, _port, extra_game = parse_game_args(game_args)
    if server_override:   # round-83 收藏服务器直连优先于附加参数里的 --server
        _server = server_override
        _port = port_override if port_override else _port

    # Honor the game window mode (fullscreen / borderless / windowed). This is
    # the launcher-side counterpart to the "窗口模式" setting — it must run
    # before the process spawns so options.txt is in place at launch.
    _apply_game_window_mode(game_dir, settings.get("window_mode", "windowed"))
    # round-182 亮度覆盖：写 options.txt 的 gamma，启动前生效、退出不还原。
    _apply_game_gamma(game_dir, settings)

    # External login: route auth through authlib-injector (third-party
    # Yggdrasil server). Jar path comes from settings (default
    # data/authlib-injector.jar, fetched on demand). round-53：每次启动后台
    # 检查 GitHub latest release，有新版自动替换（随版本更新，不阻塞启动）。
    authlib_args: dict = {}
    if account.get("type") == "yggdrasil" and account.get("server"):
        # round-45 修复：局部 import os 会把整个函数内的 os 变局部（模块级
        # os 在 11 行已导入）→ 190 行 os.path.isdir 报 UnboundLocalError
        inj = settings.get("authlib_path") or os.path.join(get_data_dir(), "authlib-injector.jar")
        if not os.path.exists(inj):
            inj = ensure_authlib(inj) or inj
        if os.path.exists(inj):
            authlib_args = {"authlib_injector": inj, "yggdrasil_server": account["server"]}
            try:
                from .core.authlib import try_update_authlib
                try_update_authlib(inj)
            except Exception:  # noqa: BLE001 - 更新失败绝不影响启动
                pass
        else:
            # round-143 修复「启动失败：'dict' object is not callable」：
            # ProgressWorker 传入的 callback 是 mll 风格的进度 dict，不可
            # 调用 —— 直接调用会让整次启动以 TypeError 失败。dict 侧交给
            # _emit_step 无 key 静默跳过。
            if callable(callback):
                callback(f"警告：未找到 authlib-injector.jar（{inj}），外置登录可能无法生效")

    # round-53：一次构建所有选项（含 authlib agent）——之前 yggdrasil 分支
    # 会第二遍 build_options 且只传全局 ram/jvm，把实例级覆盖丢回全局值
    # （round-42 的 ram_mb/jvm_args/renderer/perf 全部失效）。现在实例级
    # 覆盖一次注入，yggdrasil 只追加 javaagent 参数。
    # P0（横向审计）：账号存储是 profile 形态 {id, name, access_token}，
    # mll 的 MinecraftOptions 要 username/uuid/token。此前直接读后者，
    # 所有已登录账号都以 Player / '' / '' 空凭证启动；未登录时走的
    # OFFLINE_ACCOUNT 恰好是旧三键，反而正常，把问题掩盖了。
    _ident = launch_identity(account)
    opts = build_options(
        _ident["username"],
        _ident["uuid"],
        _ident["token"],
        mc_dir=inst.mc_dir,
        java=java,
        # round-42 实例级覆盖（对齐主流做法）：ram/jvm 优先实例，0/空回退全局
        ram_mb=int(getattr(inst, "ram_mb", 0) or 0) or settings.get("ram_mb", 4096),
        jvm_args=(getattr(inst, "jvm_args", "") or "").strip()
                 or settings.get("jvm_args", ""),
        # round-105 分辨率预设已删除：不再向游戏强制下发分辨率，由玩家在游戏内
        # 自由缩放窗口。显式传 res=None（不再读取可能残留的 res_w/res_h）。
        res=None,
        renderer=getattr(inst, "renderer", "auto") or "auto",
        perf_g1gc=bool(getattr(inst, "perf_g1gc", True)),
        perf_disable_explicit_gc=bool(getattr(inst, "perf_disable_explicit_gc", False)),
        # round-55 启动高级设置：运行时游戏目录 / JVM 预设 / 服务器直连
        game_dir=game_dir,
        jvm_preset=jvm_preset,
        gc_mode=((getattr(inst, "gc_mode", "") or "").strip()
                 or (settings.get("gc_mode", "") or "")),
        server=_server,
        port=_port,
        **authlib_args,
    )
    # round-263：mll 恒把 --userType 写成 msa，按账号类型在 get_command 后
    # 精确修正。offline/无账号 → legacy（离线无聊天签名能力），其余（微软/
    # 外置由 authlib 代理）→ msa。塞进 opts 由 get_command 消费（mll 忽略
    # 未知 option），不改 mll 源码、不动第三方。
    _acct_type = str(account.get("type") or "")
    opts["ac_user_type"] = "legacy" if (
        not _acct_type or _acct_type == "offline") else "msa"
    # round-92 外来 1.8 老客户端修复：混淆/自签字节码在 HotSpot 验证器里会
    # VerifyError 秒退（典型：`n.M()Lsun/misc/Unsafe| Bad type on operand stack`）。
    # PCL/主流启动器对 1.8.x 客户端普遍注入 -noverify 跳过字节码验证；对正常
    # 客户端无副作用（字节码验证本就是兜底）。限定：导入客户端（version_id 非空）
    # + 该版本要求 Java ≤ 8。
    if (getattr(inst, "version_id", "")
            and required_java_major(inst.game_version) <= 8
            and "-noverify" not in opts.get("jvmArguments", [])):
        opts.setdefault("jvmArguments", []).append("-noverify")
    # round-47 集成 natives 解压（MH「启动即秒退 exit 1」的根治之一）：
    # minecraft-launcher-lib 只把 nativesDirectory 写进 -Djava.library.path，
    # 但从不真正解压 LWJGL/OpenAL 的 dll。缺 dll → 游戏 JVM 直接抛
    # NativeLibraryNotFound 崩掉。启动前先解压到 versions/<id>/natives，
    # 并把该目录显式回传给命令构造，保证路径一致。

    def _assemble_command(set_natives=True) -> list[str]:
        """(解压 natives + 构造命令) 的单一出口，repair 后复用。"""
        nonlocal_cmd = opts
        if set_natives:
            nd = _prepare_natives(version, vroot)
            if nd:
                nonlocal_cmd["nativesDirectory"] = nd
        cmd = get_command(version, vroot, nonlocal_cmd)
        # round-55 游戏附加参数：--server/--port 已由 mll 处理，其余令牌原文追加
        if extra_game:
            cmd = cmd + extra_game
        # round-267 一次性参数（存档层 Quick Play）：排在 game_args 之后，
        # 同键时后写的生效，符合「点了某个世界就进那个世界」的预期。
        if extra_game_args:
            cmd = cmd + [str(a) for a in extra_game_args]
        return cmd

    # round-52 阶段上报：补齐缺失库与原生文件（点第 3 步，解压 natives /
    # classpath 补装期间可见）。
    _emit_step(callback, "prepare")
    cmd = _assemble_command()

    # round-47 根治之二：classpath 完整性自愈（对齐主流启动器的
    # 启动前校验）。之前反复「exit 1 修不好」的真正根因不只是 natives dll——
    # 1.8.9 等老版本的 lwjgl-platform 基础包 / 各主库 jar 若缺失，JVM 一起动
    # 就 ClassNotFound / UnsatisfiedLinkError 秒退。这里在启动前扫描客户端的
    # -cp，凡有游戏真正需要的库缺失，就先补装再重建命令；仅缺 natives 分类器
    # jar（只装 dll）则忽略（dll 已由 _prepare_natives 解压到 java.library.path）。
    missing = _missing_classpath(cmd)
    # round-92 外来完整客户端（version_id 非空，如 PCL2 导入）分流：绝不把它
    # 改造成官方布局（旧逻辑触发 install_minecraft_version 下载整套官方库，既污染
    # 实例又让玩家看到「在补 PCL 特殊格式」）。两步走：
    #   1) 用官方库 URL **精确补齐缺失 jar**——lwjgl-platform/jinput/twitch 等来自
    #      libraries.minecraft.net，URL 可依 maven 坐标直接构造（BMCLAPI 镜像自动
    #      回退官方源）；只写 jar 文件，不动 json / versions 目录，不碰布局。
    #   2) 仍补不齐（库不在官方仓库 / 网络失败）→ 宽容启动：JVM 会静默忽略缺失的
    #      classpath 条目（可选平台包缺了通常不影响进主菜单），仅提示不拦截。
    # round-211 P1：classpath 条目由 ``get_command(version, vroot, ...)`` 以
    # **vroot** 为根生成，旧实现却拿 ``mc_dir/libraries`` 算 relpath —— iso /
    # 外来布局下整批路径以 ``..`` 开头被下一行 continue 跳过，缺失库永远补不上。
    _libs_root = os.path.join(vroot, "libraries") if inst else ""
    if abort_requested():
        # round-172：玩家在安装/补全期间点了「取消启动」——不再进入任何补全下载。
        raise InstallCancelled("launch cancelled by user")
    if _needs_repair(missing) and getattr(inst, "version_id", ""):
        if missing and os.path.isdir(_libs_root):
            try:
                from .core.mirror import MirrorSession
                import hashlib as _hashlib
                _exp = _library_expectations(_vjson) if _vjson else {}
                with MirrorSession() as _sess:
                    for _p in list(missing):
                        if abort_requested():
                            raise InstallCancelled("launch cancelled by user")
                        _rel = os.path.relpath(_p, _libs_root)
                        if _rel.startswith(".."):
                            continue  # 目根之外的不属于本库区，跳过
                        _url = "https://libraries.minecraft.net/" + _rel.replace("\\", "/")
                        try:
                            _r = _sess.get(_url, timeout=20)
                            # 防 BMCLAPI 对缺失老库返回 22 字节 stub：内容过小视为
                            # 「仓库无此文件」，弃写（否则假 jar 会占住 classpath，
                            # 后续永远跳过补齐、真库也补不进来）。
                            _blob = _r.content
                            _rel_norm = _rel.replace("\\", "/")
                            _sha1, _size = _exp.get(_rel_norm, ("", 0))
                            # jar/zip 魔数 + 可选 size/sha1：任何一项不符都
                            # 弃写，绝不让假 jar 占住 classpath。
                            _valid = (_r.status_code == 200
                                      and len(_blob) > 1000
                                      and _blob[:2] == b"PK")
                            if _valid and _size and len(_blob) != _size:
                                _valid = False
                            if _valid and _sha1:
                                _valid = (_hashlib.sha1(_blob).hexdigest().lower()
                                          == _sha1.lower())
                            if _valid:
                                os.makedirs(os.path.dirname(_p), exist_ok=True)
                                _tmp = _p + ".part"
                                with open(_tmp, "wb") as _f:
                                    _f.write(_blob)
                                os.replace(_tmp, _p)
                                missing.remove(_p)
                        except Exception:  # noqa: BLE001 - 单个库下载失败不阻断
                            pass
            except InstallCancelled:
                raise  # round-172：取消必须真正中止，不能当成「镜像不可用」降级
            except Exception:  # noqa: BLE001 - 镜像整体不可用时降级到宽容启动
                pass
        if missing:
            # 仍缺 → 重建 cmd 让补齐的库/natives 生效；宽容提示不拦截
            degraded = "missing_libs"
            cmd = _assemble_command()
            _repair_status = callback.get("setStatus") if callback else None
            if _repair_status:
                _heads = "、".join(os.path.basename(p) for p in missing[:4])
                from .i18n import t as _t
                _repair_status(_t(
                    "launch.missing_libs_direct",
                    default="按原客户端直接启动：{n} 个缺失库不在客户端内（{heads}…），JVM 会忽略缺失条目",
                    n=len(missing), heads=_heads))
    elif _needs_repair(missing):
        _repair_status = callback.get("setStatus") if callback else None
        if _repair_status:
            _repair_status(f"检测到 {len(missing)} 个缺失库文件，正在补全…")
        import minecraft_launcher_lib as _mll
        # 修复目标用基础游戏版本：老版平台库（lwjgl-platform 等）都属 base install；
        # 加载器实例的库在 versions/<loader> 下，安装后即在，不走此分支。
        try:
            _mll.install.install_minecraft_version(
                inst.game_version, vroot, callback=callback or None
            )
        except InstallCancelled:
            raise  # round-172：取消启动 = 真的停下，绝不吞掉后继续拉起游戏
        except Exception as _e:  # noqa: BLE001 - 补全失败不阻塞启动，由 crash 分析兜底
            if abort_requested():
                # 取消时响应被 shutdown，底层抛的是 AttributeError/ConnectionError 等
                # 杂项异常——统一归一为 InstallCancelled，界面按「已取消」显示。
                raise InstallCancelled("launch cancelled by user") from _e
            degraded = "repair_failed"
        cmd = _assemble_command()
        # 修复后再扫一次：若仍有可选遗留库（如 1.8.9 的 jinput/twitch 平台包，
        # Mojang 已停供）缺失——它们不参与游戏主线程加载，JVM 会静默忽略缺失的
        # classpath 条目，**不影响启动**。这里只提示、不拦截（拦截会把本来能玩的
        # 版本误判为启动失败）。真正会崩的主库（lwjgl-platform 等）已由上面修复。
        still_missing = _missing_classpath(cmd)
        if _needs_repair(still_missing) and _repair_status:
            _heads = "、".join(os.path.basename(p) for p in still_missing[:4])
            _repair_status(f"提示：{len(still_missing)} 个可选遗留库不可用（{_heads}…），游戏仍会正常启动")

    log_path = None
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, f"{inst.id}.log")

    # round-49 N5 启动前模组冲突预检：非阻塞提示。真正会致崩的 missing_dep /
    # loader 不匹配等原因，在游戏起来前给玩家一个口头警告 + 指引（不拦截启动——
    # 有些实例能容忍缺失前置照常进主菜单）。完整报告走 实例→右键→「冲突预检」。
    # round-52 阶段上报：启动前模组冲突预检（点第 4 步）。
    _emit_step(callback, "precheck")
    try:
        from .core import mod_check
        from .i18n import t as _t
        _mc = mod_check.scan_conflicts(inst)
        _crit = _mc.get("critical", 0)
        if _crit and callback and hasattr(callback, "get") and callback.get("setStatus"):
            callback["setStatus"](_t("status.modcheck_crit", n=_crit))
    except Exception:  # noqa: BLE001 - 预检失败绝不影响启动
        pass

    # round-71 借鉴主流实现做启动前预检：游戏目录含非 ASCII 字符
    # （如中文路径）在部分 UTF-8 环境下会让老版本 MC 启动失败——只警告
    # 不拦截，且玩家可在设置里关闭；与主流的「不再提示」开关语义一致。
    try:
        from .i18n import t as _t2
        if settings.get("warn_non_ascii_path", True) and not game_dir.isascii():
            _warn = callback.get("setStatus") if callback and hasattr(callback, "get") else None
            if callable(_warn):
                _warn(_t2("launch.warn_non_ascii_path"))
    except Exception:  # noqa: BLE001 - 警告失败绝不影响启动
        pass

    # round-170：启动前命令——等它跑完再继续（常用来替换/清理文件）。
    # 超时 60 秒、非零退出都中止启动，并把命令输出尾巴带进错误提示。
    _pre = (settings.get("pre_launch_cmd") or "").strip()
    if _pre:
        from .i18n import t as _t3
        _st = callback.get("setStatus") if callback and hasattr(callback, "get") else None
        if callable(_st):
            _st(_t3("launch.pre_cmd_running"))
        _ok, _why = run_pre_launch_cmd(_pre, game_dir, timeout=60)
        if not _ok:
            raise RuntimeError(_t3("err.pre_launch_failed", err=_why))

    # round-170：包装命令在 spawn 前套用（超时/缺命令等错误由启动失败框呈现）。
    _wrap = (settings.get("wrapper_cmd") or "").strip()
    if _wrap:
        cmd = apply_wrapper(cmd, _wrap)

    # round-188 启动前内存优化（PCL 同名开关）：把启动器自己占的内存还给系统，
    # 让游戏拿到更多物理内存。失败一律静默 —— 优化失败绝不能挡住启动。
    try:
        from .core.memopt import optimize_memory, should_optimize
        if should_optimize(inst, settings):
            _freed = optimize_memory()
            _st = callback.get("setStatus") if callback and hasattr(callback, "get") else None
            if callable(_st) and _freed > (32 << 20):
                from .i18n import t as _t4
                _st(_t4("launch.mem_optimized", mb="%.0f" % (_freed / 1048576.0)))
    except Exception:  # noqa: BLE001 - 优化是锦上添花
        pass

    # round-52 阶段上报：即将拉起游戏进程（点第 5 步）。
    _emit_step(callback, "start")
    # round-69 进程优先级：读全局设置（实例级暂无独立覆盖），随 creationflags 生效。
    _pri = (settings.get("process_priority") or "normal")
    # round-226 P1-7：进程 cwd 必须与 opts["gameDirectory"] 一致，
    # 否则隔离实例下用相对路径读写资源的 mod 会漂到共享 .minecraft。
    proc, logf = launch_process(cmd, game_dir, log_path, priority=_pri)
    # round-55 启动后命令：游戏进程拉起后由启动器执行（不等待、失败静默）。
    # 退出后命令由 UI 层在轮询到游戏进程退出时执行（main_window._poll_game），
    # 这里只负责「游戏已启动」这一半。
    post_cmd = (getattr(inst, "post_launch_cmd", "") or "").strip() \
        or settings.get("post_launch_cmd", "")
    run_hook_cmd(post_cmd, game_dir)
    # round-226：日志打开失败时 launch_process 走 PIPE 分支返回 None，
    # 此时不能再把一个根本不存在的 log_path 交给控制台 tail / 崩溃弹窗。
    # round-262 批次5b：第三位是「补库降级」标记，主窗据此不记成干净成功。
    return proc, (log_path if logf is not None else None), degraded


# round-48 C：进程退出原因分类。返回 (i18n_key, kwargs)，UI 据此给出可操作提示。
_CRASH_LOG_TAIL = 4000


def classify_exit(returncode: int, log_path: str | None = None) -> tuple[str, dict]:
    """把游戏退出码 + 崩溃日志特征归类为一句可操作的中文提示。

    优先读日志末尾的关键特征（比裸退出码更能定位根因）；找不到特征再退到
    退出码本身。返回 (i18n_key, format_kwargs)。
    """
    tail = ""
    if log_path and os.path.isfile(log_path):
        try:
            with open(log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - _CRASH_LOG_TAIL))
                raw = f.read()
            tail = raw.decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - 读日志失败不阻塞分类
            tail = ""

    def has(*keys: str) -> bool:
        low = tail.lower()
        return any(k in low for k in keys)

    if returncode == 0:
        return "exit.normal", {}

    # 内存不足 → 指导加 RAM（最常见、玩家能自己改）
    if has("outofmemoryerror", "unable to create new native thread", "caused by: java.lang.outofmemoryerror"):
        return "exit.oom", {}

    # Java 版本不匹配
    if has("unsupportedclassversionerror", "class file has wrong version"):
        return "exit.java_version", {}

    # 主类/启动配置错误
    if has("could not find or load main class", "mainclassnotfoundexception", "no main manifest attribute"):
        return "exit.main_class", {}

    # 原生库缺失/加载失败
    if has("unsatisfiedlinkerror", "failed to load jni dll", "natives not found", "native librarynot found"):
        return "exit.native", {}

    # round-204：模组生态的真实报错先于「classpath 缺失」判定 —— 这两类日志
    # 也含 NoClassDefFoundError，但根因是模组/加载器不兼容，让玩家补前置或
    # 删模组，比「删实例重装」有用得多。
    if has("mixin apply", "mixintransformererror", "mixin transformation of",
           "invalidmixin", "@inject"):
        return "exit.mixin", {}
    if has("mod resolution failed", "formattedexception",
           "mandatory dependencies", "which is missing"):
        return "exit.mod_resolution", {}
    if has("modloadingexception", "failed to load mod", "mod loading failed"):
        return "exit.mod_loading", {}
    if has("duplicate mods", "duplicatemod", "duplicate mod file"):
        return "exit.duplicate_mod", {}
    if has("incompatibleclasschangeerror", "nosuchmethoderror",
           "nosuchfielderror"):
        return "exit.incompatible", {}

    # 普通库(classpath)缺失
    if has("noclassdeffounderror", "classnotfoundexception", "symbol not found:"):
        return "exit.classpath", {}

    # JVM 致命错误 → 一般伴随 hs_err_pid<N>.log
    if has("hs_err_pid", "# a fatal error has been detected"):
        return "exit.jvm_fatal", {}

    # Windows 退出码特殊值（0xC0000005 = 3221225477 = 非法内存访问）
    if returncode in (-1073741819, 3221225477):
        return "exit.access_violation", {}

    # 其余非零 → 通用崩溃
    if returncode in (1,):
        return "exit.crash_one", {}
    return "exit.generic", {"code": returncode}


def explain_exit(returncode: int, log_path: str | None = None) -> str:
    """把 classify_exit 的 i18n 结果渲染成一句完整的状态栏文案。"""
    from .i18n import t as _t
    key, kw = classify_exit(returncode, log_path)
    return _t(key, default=_t("exit.generic", default="游戏异常退出（退出码 {code}）", code=returncode), **kw)
