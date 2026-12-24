"""存档层：世界元数据 / 备份 / 还原 / 快速进入（第 4 批 A，纯本地）。

主流启动器（PCL2 / HMCL）都能在不进游戏的情况下看清「我有几个世界、玩到
哪、多大、上次什么时候玩的」，并且能备份 / 还原。此前 AC 只有 ``map_dialog``
的地图查看和一键「打开存档文件夹」——玩家想知道世界名得自己开资源管理器。

数据来源全部只读：``level.dat``（gzip NBT，复用 ``core.nbt``）与
``icon.png``。写入只发生在两处，且都可撤销：

- 备份 → ``<game_dir>/backups/worlds/<世界目录名>/<时间戳>.zip``；
- 「删除」→ 软删：整目录移到 ``<game_dir>/backups/deleted/``，不真删。

红线：不做任何原地改写世界的操作；还原前必先自动备份当前世界。
"""
from __future__ import annotations

import os
import re
import shutil
import time
import uuid
import zipfile

from . import nbt
from . import world_map
from .nbt import NbtError


class SaveError(ValueError):
    """存档操作失败（备份 / 还原 / 删除）。"""


#: 游戏模式 id → i18n 键后缀（0 生存 / 1 创造 / 2 冒险 / 3 观战）。
GAME_TYPE_KEYS = {0: "survival", 1: "creative", 2: "adventure", 3: "spectator"}

#: 备份目录相对 game_dir（与实例隔离：版本隔离下每个实例各有一份）。
BACKUP_DIR = os.path.join("backups", "worlds")
DELETED_DIR = os.path.join("backups", "deleted")

#: 单个备份 zip 的压缩级别（存档多为已压缩的 region，6 兼顾速度与体积）。
_COMPRESS_LEVEL = 6

_TS_FMT = "%Y%m%d-%H%M%S"


# ── 查询 ────────────────────────────────────────────────────────────────
def saves_dir(game_dir: str) -> str:
    return os.path.join(game_dir, "saves")


def list_worlds(game_dir: str) -> list[str]:
    """实例 ``saves/`` 下的世界目录（判定逻辑与地图页共用一处）。"""
    return world_map.list_worlds(game_dir)


def icon_path(world_dir: str) -> str:
    """世界图标（游戏内 F2 之外的 ``icon.png``，64×64）；没有则空串。"""
    p = os.path.join(world_dir, "icon.png")
    return p if os.path.isfile(p) else ""


def dir_size(path: str) -> int:
    """目录内所有普通文件字节数之和（跳过符号链接与读取失败项）。"""
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                st = os.stat(os.path.join(root, name), follow_symlinks=False)
            except OSError:
                continue
            total += int(st.st_size)
    return total


def human_size(n: int) -> str:
    """1024 进制人类可读体积（与资源卡口径一致）。"""
    n = max(0, int(n))
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def _as_epoch_seconds(raw) -> int:
    """``LastPlayed`` 是毫秒；老存档 / 手改过的可能是秒。"""
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return 0
    if v <= 0:
        return 0
    return v // 1000 if v > 10 ** 12 else v


def _level_data(world_dir: str) -> dict:
    """``level.dat`` 的 Data 段；读不到返回空 dict（不抛）。"""
    path = os.path.join(world_dir, "level.dat")
    try:
        root = nbt.load_file(path)
    except (NbtError, OSError):
        return {}
    data = root.get("Data") if isinstance(root.get("Data"), dict) else root
    return data if isinstance(data, dict) else {}


def world_meta(world_dir: str) -> dict:
    """一个世界的展示信息（全部容错：缺字段退回目录名 / mtime）。

    键：``folder`` ``name`` ``icon`` ``game_type`` ``hardcore``
    ``version`` ``last_played``（epoch 秒）``size``（字节）。
    """
    data = _level_data(world_dir)
    folder = os.path.basename(os.path.normpath(world_dir))
    name = data.get("LevelName")
    if not isinstance(name, str) or not name.strip():
        name = folder
    game_type = data.get("GameType")
    player = data.get("Player")
    if game_type is None and isinstance(player, dict):
        game_type = player.get("GameType")
    try:
        game_type = int(game_type) if game_type is not None else -1
    except (TypeError, ValueError):
        game_type = -1
    version = ""
    ver = data.get("Version")
    if isinstance(ver, dict):
        v = ver.get("Name")
        version = v if isinstance(v, str) else ""
    last = _as_epoch_seconds(data.get("LastPlayed"))
    if not last:
        try:
            last = int(os.path.getmtime(os.path.join(world_dir, "level.dat")))
        except OSError:
            last = 0
    return {
        "folder": folder,
        "name": name,
        "icon": icon_path(world_dir),
        "game_type": game_type,
        "hardcore": bool(data.get("Hardcore")) if "Hardcore" in data else False,
        "version": version,
        "last_played": last,
        "size": dir_size(world_dir),
    }


def all_worlds(game_dir: str) -> list[dict]:
    """列表页数据：按最后游玩时间倒序（没玩过的按目录名垫后）。"""
    out = []
    for w in list_worlds(game_dir):
        meta = world_meta(w)
        meta["path"] = w
        out.append(meta)
    out.sort(key=lambda m: (m.get("last_played") or 0, m.get("name") or ""),
             reverse=True)
    return out


# ── 备份 ────────────────────────────────────────────────────────────────
def backup_root(game_dir: str) -> str:
    return os.path.join(game_dir, BACKUP_DIR)


def _stamp(now: float | None = None) -> str:
    return time.strftime(_TS_FMT, time.localtime(now if now else time.time()))


def _safe_component(name: str) -> str:
    """世界目录名可能带非法路径字符，压成单层安全名。"""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name)).strip(" .")
    return cleaned or "world"


def backup_world(world_dir: str, game_dir: str, *,
                 progress=None, cancel=None) -> str:
    """把世界目录打成 zip，返回 zip 路径。失败抛 :class:`SaveError`。"""
    if not os.path.isdir(world_dir):
        raise SaveError("world not found: %s" % world_dir)
    folder = _safe_component(os.path.basename(os.path.normpath(world_dir)))
    dest_dir = os.path.join(backup_root(game_dir), folder)
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except OSError as exc:
        raise SaveError(str(exc)) from exc
    target = os.path.join(dest_dir, _stamp() + ".zip")
    # 同一秒内连点两次：加后缀而不是覆盖掉刚做的备份。
    n = 1
    while os.path.exists(target):
        target = os.path.join(dest_dir, "%s-%d.zip" % (_stamp(), n))
        n += 1
    total = dir_size(world_dir)
    done = 0
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED,
                             compresslevel=_COMPRESS_LEVEL) as zf:
            for root, _dirs, files in os.walk(world_dir):
                for name in files:
                    src = os.path.join(root, name)
                    arc = os.path.relpath(src, world_dir)
                    try:
                        zf.write(src, arc)
                        st = os.stat(src, follow_symlinks=False)
                        done += int(st.st_size)
                    except OSError:
                        continue
                    if cancel is not None and cancel():
                        raise SaveError("cancelled")
                    if progress is not None and total:
                        progress(min(100, int(done * 100 / total)))
    except SaveError:
        _unlink_quiet(target)
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        _unlink_quiet(target)
        raise SaveError(str(exc)) from exc
    return target


def _unlink_quiet(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def list_backups(world_dir: str, game_dir: str) -> list[dict]:
    """该世界的备份（按时间倒序）：``path`` ``name`` ``mtime`` ``size``。"""
    folder = _safe_component(os.path.basename(os.path.normpath(world_dir)))
    d = os.path.join(backup_root(game_dir), folder)
    try:
        names = os.listdir(d)
    except OSError:
        return []
    out = []
    for name in names:
        if not name.lower().endswith(".zip"):
            continue
        p = os.path.join(d, name)
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append({"path": p, "name": name[:-4],
                    "mtime": int(st.st_mtime), "size": int(st.st_size)})
    out.sort(key=lambda b: b["mtime"], reverse=True)
    return out


def _zip_has_world(zf: zipfile.ZipFile) -> bool:
    for info in zf.infolist():
        n = info.filename.replace("\\", "/")
        if n.endswith("level.dat") or "/region/" in "/" + n:
            return True
    return False


def _safe_extract(zf: zipfile.ZipFile, dest: str) -> None:
    """拒绝绝对路径与 ``..`` —— 备份 zip 来自本地，但还原同样不该被穿目录。"""
    root = os.path.abspath(dest)
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ".." in name.split("/"):
            raise SaveError("unsafe path in backup: %s" % info.filename)
        target = os.path.abspath(os.path.join(root, name))
        if not (target == root or target.startswith(root + os.sep)):
            raise SaveError("unsafe path in backup: %s" % info.filename)
    zf.extractall(root)


def _restore_workspace(game_dir: str) -> str:
    """还原用的临时/旧目录统一放在 ``backups/.restore/``，绝不落进 ``saves/``。

    round-268：旧实现把 ``.ac_restore_tmp`` / ``.ac_old_*`` 建在世界目录同级
    （即 saves/ 下），一旦断电或进程被杀，残留目录带 level.dat 会被启动器和
    游戏都当成「幻影世界」列出来。移出 saves/ 后，同卷 os.replace 仍是原子的，
    且即使崩溃也不会污染世界列表。
    """
    d = os.path.join(game_dir, "backups", ".restore")
    os.makedirs(d, exist_ok=True)
    return d


def restore_backup(zip_path: str, world_dir: str, game_dir: str) -> str:
    """用备份覆盖世界目录，返回还原前自动备份的 zip 路径（可能为空串）。

    顺序：校验 zip → 自动备份当前世界 → 解到 backups/.restore/ → 目录换位。
    任何一步失败都保持原世界不动（临时目录清掉）。
    """
    if not os.path.isfile(zip_path):
        raise SaveError("backup not found: %s" % zip_path)
    folder = _safe_component(os.path.basename(os.path.normpath(world_dir)))
    try:
        work = _restore_workspace(game_dir)
        # tmp 用唯一目录名：即使并发对同一世界发起两次还原，也不会互相 rmtree
        # 对方的解压目录（旧实现固定 folder+".tmp" 存在互相清目录风险）。
        tmp = os.path.join(work, "%s-%s.tmp" % (folder, uuid.uuid4().hex[:8]))
        old = os.path.join(work, "%s.old-%s" % (folder, _stamp()))
        if os.path.exists(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
        with zipfile.ZipFile(zip_path) as zf:
            bad = zf.testzip()
            if bad:
                raise SaveError("corrupt backup entry: %s" % bad)
            if not _zip_has_world(zf):
                raise SaveError("backup has no world data")
            safety = ""
            if os.path.isdir(world_dir):
                safety = backup_world(world_dir, game_dir)
            os.makedirs(tmp, exist_ok=True)
            try:
                _safe_extract(zf, tmp)
            except Exception:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise SaveError(str(exc)) from exc
    try:
        if os.path.isdir(world_dir):
            os.replace(world_dir, old)
        os.replace(tmp, world_dir)
    except OSError as exc:
        # 换位失败：把原目录换回去，别让玩家丢世界。
        if os.path.isdir(old) and not os.path.isdir(world_dir):
            try:
                os.replace(old, world_dir)
            except OSError:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
        raise SaveError(str(exc)) from exc
    if os.path.isdir(old):
        shutil.rmtree(old, ignore_errors=True)
    return safety


_STALE_OLD_WS_RE = re.compile(r"^(?P<folder>.+)\.old-\d{8}-\d{6}$")


def _move_old_dir_out(old_path: str, orig_base: str, game_dir: str) -> bool:
    """处理还原遗留的旧世界目录 —— 绝不物理删除可能唯一的世界数据。

    - 原位 ``saves/<orig_base>`` 不存在（说明还原换位中途崩溃，真世界被挪走了）：
      直接搬回原位救回；
    - 原位已存在（旧副本只是多余备份）：移入 ``backups/deleted/`` 软删，
      玩家可在「最近删除」里查看或恢复，绝不 ``rmtree``。
    """
    saves = saves_dir(game_dir)
    target = os.path.join(saves, _safe_component(orig_base))
    try:
        if not os.path.exists(target):
            shutil.move(old_path, target)
            return True
        del_root = os.path.join(game_dir, DELETED_DIR)
        os.makedirs(del_root, exist_ok=True)
        dest = os.path.join(del_root, "%s-%s" % (_safe_component(orig_base), _stamp()))
        n = 1
        while os.path.exists(dest):
            dest = os.path.join(del_root, "%s-%s-%d" % (_safe_component(orig_base), _stamp(), n))
            n += 1
        shutil.move(old_path, dest)
        return True
    except OSError:
        return False


def cleanup_stale_artifacts(game_dir: str, *, max_age_sec: int = 3600) -> int:
    """清理还原残骸（只在打开存档页的后台线程调用），返回处理个数。

    只碰启动器内部标记目录（``*.ac_restore_tmp``、``*.ac_old_YYYYMMDD-HHMMSS``
    以及 ``backups/.restore/`` 下的 ``*.tmp`` / ``*.old-*``）：
    - ``.tmp`` / ``.ac_restore_tmp`` 是未完成解压的临时副本 → 删除；
    - ``.ac_old_*`` / ``.old-*`` 里可能是玩家唯一的世界数据 → 原位空缺则救回原位，
      否则移入软删回收站，绝不物理删除；``backups/.restore/`` 下的旧目录需超过
      ``max_age_sec`` 才处理（避开可能正在进行中的还原）。
    """
    removed = 0
    if not game_dir:
        return 0
    sdir = saves_dir(game_dir)
    try:
        names = os.listdir(sdir)
    except OSError:
        names = []
    for name in names:
        p = os.path.join(sdir, name)
        if not os.path.isdir(p) or name.startswith("."):
            continue
        if name.endswith(".ac_restore_tmp") and world_map.is_restore_artifact(name):
            shutil.rmtree(p, ignore_errors=True)
            removed += 1
        elif world_map.is_restore_artifact(name) and ".ac_old_" in name:
            orig = name.split(".ac_old_", 1)[0]
            if orig and _move_old_dir_out(p, orig, game_dir):
                removed += 1

    work = os.path.join(game_dir, "backups", ".restore")
    now = time.time()
    try:
        wnames = os.listdir(work)
    except OSError:
        wnames = []
    for name in wnames:
        if name.startswith("."):
            continue
        p = os.path.join(work, name)
        if not os.path.isdir(p):
            continue
        m = _STALE_OLD_WS_RE.match(name)
        if not name.endswith(".tmp") and m is None:
            continue
        try:
            if now - os.path.getmtime(p) < max_age_sec:
                continue
        except OSError:
            continue
        if m is not None:
            if _move_old_dir_out(p, m.group("folder"), game_dir):
                removed += 1
        else:
            shutil.rmtree(p, ignore_errors=True)
            removed += 1
    return removed


def delete_backup(zip_path: str) -> None:
    try:
        os.remove(zip_path)
    except OSError as exc:
        raise SaveError(str(exc)) from exc


def trash_world(world_dir: str, game_dir: str) -> str:
    """「删除」世界 = 移到 ``backups/deleted/``，返回新位置（可手动恢复）。"""
    if not os.path.isdir(world_dir):
        raise SaveError("world not found: %s" % world_dir)
    dest_dir = os.path.join(game_dir, DELETED_DIR)
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except OSError as exc:
        raise SaveError(str(exc)) from exc
    base = _safe_component(os.path.basename(os.path.normpath(world_dir)))
    dest = os.path.join(dest_dir, "%s-%s" % (base, _stamp()))
    n = 1
    while os.path.exists(dest):
        dest = os.path.join(dest_dir, "%s-%s-%d" % (base, _stamp(), n))
        n += 1
    try:
        shutil.move(world_dir, dest)
    except OSError as exc:
        raise SaveError(str(exc)) from exc
    return dest


# ── 世界回收站 ──────────────────────────────────────────────────────────
_DELETED_SUFFIX = re.compile(r"-\d{8}-\d{6}(?:-\d+)?$")


def _original_name(folder: str) -> str:
    return _DELETED_SUFFIX.sub("", folder) or folder


def list_deleted(game_dir: str, *, with_size: bool = True) -> list[dict]:
    """``backups/deleted/`` 下可恢复的世界（按移入时间倒序）。

    键：``path`` ``name``（原目录名） ``mtime`` ``size``。
    ``with_size=False`` 时不遍历目录算体积（``size`` 为 0）——菜单直接弹出的
    路径用它，避免几十个已删世界在主线程逐个 ``os.walk`` 卡死界面。
    """
    root = os.path.join(game_dir, DELETED_DIR)
    try:
        names = os.listdir(root)
    except OSError:
        return []
    out = []
    for name in names:
        p = os.path.join(root, name)
        if not os.path.isdir(p):
            continue
        if not (os.path.isfile(os.path.join(p, "level.dat"))
                or os.path.isdir(os.path.join(p, "region"))):
            continue
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append({"path": p, "name": _display_name(p, name),
                    "mtime": int(st.st_mtime),
                    "size": dir_size(p) if with_size else 0})
    out.sort(key=lambda b: b["mtime"], reverse=True)
    return out


def _display_name(world_dir: str, fallback_folder: str) -> str:
    """回收站展示名：优先 level.dat 里的 LevelName（玩家在游戏里认的名字），
    只读几 KB 的 level.dat 不遍历体积；读不到退回目录名。"""
    lvl = _level_data(world_dir).get("LevelName")
    if isinstance(lvl, str) and lvl.strip():
        return lvl.strip()
    return _original_name(fallback_folder)


def restore_deleted(dir_path: str, game_dir: str) -> str:
    """把软删的世界搬回 ``saves/``，返回新路径；同名冲突时加后缀不覆盖。

    注意：``normcase`` 只用于前缀包含关系比较，绝不用于实际路径（Windows 下
    ``normcase`` 会把目录名全部转小写，把 ``RealWorld`` 恢复成 ``realworld``）。
    """
    root_raw = os.path.abspath(os.path.join(game_dir, DELETED_DIR))
    src_raw = os.path.abspath(dir_path)
    root = os.path.normcase(root_raw)
    src = os.path.normcase(src_raw)
    if not (src.startswith(root + os.sep) and os.path.isdir(src_raw)):
        raise SaveError("not a deleted world: %s" % dir_path)
    saves = saves_dir(game_dir)
    try:
        os.makedirs(saves, exist_ok=True)
    except OSError as exc:
        raise SaveError(str(exc)) from exc
    base = _safe_component(_original_name(os.path.basename(src_raw)))
    dest = os.path.join(saves, base)
    if os.path.exists(dest):
        dest = os.path.join(saves, "%s-restored-%s" % (base, _stamp()))
        n = 1
        while os.path.exists(dest):
            dest = os.path.join(saves, "%s-restored-%s-%d" % (base, _stamp(), n))
            n += 1
    try:
        shutil.move(src_raw, dest)
    except OSError as exc:
        raise SaveError(str(exc)) from exc
    return dest


# ── 启动参数 ────────────────────────────────────────────────────────────
def supports_quick_play(game_version: str) -> bool:
    """该游戏版本是否支持 ``--quickPlaySingleplayer``（1.20 引入）。

    只明确拦截 ``1.x`` 且 ``x < 20`` 的版本；快照号（``23w14a``）或未来新号段
    解析不出时不误拦，交由游戏自身参数处理。
    """
    m = re.match(r"^\s*1\.(\d+)", str(game_version or ""))
    if not m:
        return True
    return int(m.group(1)) >= 20


def quick_play_args(world_dir: str) -> list[str]:
    """1.20+ 的「直接进入世界」参数：``--quickPlaySingleplayer <目录名>``。

    游戏认的是 ``saves/`` 下的**目录名**而不是绝对路径；传路径会开一个
    找不到存档的报错界面，比不用还糟。
    """
    folder = os.path.basename(os.path.normpath(world_dir))
    if not folder or folder in (".", ".."):
        return []
    return ["--quickPlaySingleplayer", folder]
