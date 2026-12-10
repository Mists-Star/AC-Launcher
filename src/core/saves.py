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


def restore_backup(zip_path: str, world_dir: str, game_dir: str) -> str:
    """用备份覆盖世界目录，返回还原前自动备份的 zip 路径（可能为空串）。

    顺序：校验 zip → 自动备份当前世界 → 解到同级临时目录 → 目录换位。
    任何一步失败都保持原世界不动（临时目录清掉）。
    """
    if not os.path.isfile(zip_path):
        raise SaveError("backup not found: %s" % zip_path)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            bad = zf.testzip()
            if bad:
                raise SaveError("corrupt backup entry: %s" % bad)
            if not _zip_has_world(zf):
                raise SaveError("backup has no world data")
            safety = ""
            if os.path.isdir(world_dir):
                safety = backup_world(world_dir, game_dir)
            tmp = world_dir + ".ac_restore_tmp"
            if os.path.exists(tmp):
                shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp, exist_ok=True)
            try:
                _safe_extract(zf, tmp)
            except Exception:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise SaveError(str(exc)) from exc
    old = world_dir + ".ac_old_%s" % _stamp()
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


# ── 启动参数 ────────────────────────────────────────────────────────────
def quick_play_args(world_dir: str) -> list[str]:
    """1.20+ 的「直接进入世界」参数：``--quickPlaySingleplayer <目录名>``。

    游戏认的是 ``saves/`` 下的**目录名**而不是绝对路径；传路径会开一个
    找不到存档的报错界面，比不用还糟。
    """
    folder = os.path.basename(os.path.normpath(world_dir))
    if not folder or folder in (".", ".."):
        return []
    return ["--quickPlaySingleplayer", folder]
