"""存档世界地图：``.mca`` → 顶视图 RGBA（round-171，P2）。

只读、只解表层：用区块的 ``Heightmaps.WORLD_SURFACE`` 定位每列最高的
非空气方块，查该 Y 所在 section 的调色板，得到方块 id；再按自建色表
（``block_palette``）着色，叠加「越高越亮」的明暗曲线。**不做光照/AO**。

版本分叉是最大的坑：1.16+ 的 long 数组不跨边界、1.18 起字段改为
``sections[].block_states``。这里按 ``DataVersion`` 分派，并在高度图解码
结果异常（> 255）时自动回退到旧的「跨 long」打包规则。

缓存：``<data>/map_cache/<world_hash>/<dim>/<rx>.<rz>.<mtime>.<size>.png``，
以 mca 的 mtime + size 作为失效键；第二次打开同一 region 直接读 PNG。
"""
from __future__ import annotations

import hashlib
import os
import re

from ..paths import get_data_dir
from . import nbt
from .nbt import NbtError, unpack_long_array
from .block_palette import color_for, is_air, known, normalize

REGION_BLOCKS = 512
CHUNKS_PER_SIDE = 32
CHUNK_BLOCKS = 16

# 单个区块解压后的上限（normal 区块撑死几 MB；这里给足但仍远小于整文件 512MB，
# 防止 「2MB 压缩 → 2GB 膨胀」把内存打爆）
_CHUNK_MAX_BYTES = 24 * 1024 * 1024

# 维度 → 目录定位。MC 1.16 (20w17a) 起改用「每世界独立维度目录」：
#   <world>/dimensions/minecraft/overworld/region
#   <world>/dimensions/minecraft/the_nether/region
#   <world>/dimensions/minecraft/the_end/region
# 老布局则是 <world>/region、<world>/DIM-1/region、<world>/DIM1/region。
# round-237：实测 26.3 存档只有新版目录，老代码写死老布局 → 主世界一个
# region 都找不到。改为「每维度一组候选路径，新版优先、老版兜底」。
DIMENSIONS = ("overworld", "nether", "end")   # 保持对外迭代顺序不变
_DIM_CANDIDATES = {
    # (新版相对路径, 老版相对路径)
    "overworld": ("dimensions/minecraft/overworld", ""),
    "nether": ("dimensions/minecraft/the_nether", "DIM-1"),
    "end": ("dimensions/minecraft/the_end", "DIM1"),
}

# 1.16（20w17a）起 long 数组不再跨边界
_DV_NON_CROSSING = 2529
# 1.18 起世界高度扩到 -64..319，高度图存 Y+64（此前是 0..255 存 Y+1）
_DV_EXPANDED_HEIGHT = 2860


class MapError(ValueError):
    """存档地图读取 / 解析失败。"""


def region_dir(world_dir: str, dim: str) -> str:
    """返回该维度实际存在的 region 目录（新版维度目录优先，老布局兜底）。

    候选按顺序探测，取第一个**含 .mca 文件**的；都不含时返回新版路径，
    让上层 region_grid 得到空列表并给出「该维度暂无地图数据」提示。
    """
    cands = _DIM_CANDIDATES.get(dim, _DIM_CANDIDATES["overworld"])
    paths = [os.path.join(world_dir, c, "region") if c
             else os.path.join(world_dir, "region") for c in cands]
    for p in paths:
        try:
            if any(n.startswith("r.") and n.endswith(".mca")
                   for n in os.listdir(p)):
                return p
        except OSError:
            continue
    return paths[0]


def region_path(world_dir: str, dim: str, rx: int, rz: int) -> str:
    return os.path.join(region_dir(world_dir, dim), "r.%d.%d.mca" % (rx, rz))


def region_grid(world_dir: str, dim: str) -> list[tuple[int, int]]:
    """该维度已存在的 region 坐标（按文件名解析）。"""
    d = region_dir(world_dir, dim)
    out: list[tuple[int, int]] = []
    try:
        for name in os.listdir(d):
            if not name.startswith("r.") or not name.endswith(".mca"):
                continue
            parts = name[2:-4].split(".")
            if len(parts) != 2:
                continue
            try:
                out.append((int(parts[0]), int(parts[1])))
            except ValueError:
                continue
    except OSError:
        return []
    return sorted(out)


# 启动器还原流程的临时/旧目录标记（round-267 后缀、round-268 前缀目录名均覆盖）。
_RESTORE_ARTIFACT_RE = re.compile(r"\.ac_restore_tmp$|\.ac_old_\d{8}-\d{6}")


def is_restore_artifact(name: str) -> bool:
    """名字是否是启动器还原流程制造的残骸（供清理逻辑精准匹配，不误伤玩家目录）。"""
    return bool(_RESTORE_ARTIFACT_RE.search(name))


def is_internal_entry(name: str) -> bool:
    """``saves/`` 下不该当作世界列出的条目（隐藏目录或还原残骸）。

    round-268：还原/换位中断时 ``*.ac_restore_tmp`` / ``*.ac_old_*`` 会带
    level.dat 留在 saves/；它们若被当成世界列出，启动器与游戏都会显示一个
    和真世界同名的「幻影世界」，玩家极易删错。
    """
    return name.startswith(".") or is_restore_artifact(name)


def list_worlds(game_dir: str) -> list[str]:
    """实例 ``saves/`` 下的世界目录（含 level.dat 的才算）。"""
    root = os.path.join(game_dir, "saves")
    try:
        names = os.listdir(root)
    except OSError:
        return []
    out = []
    for name in sorted(names, key=str.lower):
        if is_internal_entry(name):
            continue
        p = os.path.join(root, name)
        if os.path.isfile(os.path.join(p, "level.dat")):
            out.append(p)
            continue
        # 从别处复制区块过来的世界可能只有 region/*.mca 而没有 level.dat
        # （元数据留在源存档里）。地形本身真实可读，不能因为「半个存档」
        # 就从列表里消失 —— 否则有区块的世界反而看不到。
        # round-237：新版 MC 区块在 dimensions/.../region，老代码只查
        # world/region 会漏，改为逐维度走 region_dir 探测。
        if any(region_grid(p, d) for d in DIMENSIONS):
            out.append(p)
    return out


def world_info(world_dir: str) -> dict:
    """读取 level.dat：世界名 / 出生点 / 玩家坐标（未玩过则为 None）。"""
    info = {"name": os.path.basename(world_dir), "spawn": None, "player": None}
    path = os.path.join(world_dir, "level.dat")
    try:
        root = nbt.load_file(path)
    except NbtError:
        return info
    data = root.get("Data") if isinstance(root.get("Data"), dict) else root
    if not isinstance(data, dict):
        return info
    try:
        info["spawn"] = (int(data["SpawnX"]), int(data["SpawnY"]),
                         int(data["SpawnZ"]))
    except (KeyError, TypeError, ValueError):
        # 26.3（DataVersion 5023）起改为 ``spawn: {pos: [x,y,z], ...}``，
        # 老的 SpawnX/Y/Z 三个键不再存在。
        pos = data.get("spawn")
        if isinstance(pos, dict):
            pos = pos.get("pos")
        try:
            if len(pos) >= 3:
                info["spawn"] = (int(pos[0]), int(pos[1]), int(pos[2]))
        except (TypeError, ValueError):
            pass
    player = data.get("Player")
    if isinstance(player, dict):
        pos = player.get("Pos")
        try:
            if isinstance(pos, (list, tuple)) and len(pos) >= 3:
                info["player"] = (float(pos[0]), float(pos[1]), float(pos[2]))
        except (TypeError, ValueError):
            pass
    return info


# ── mca 读取 ────────────────────────────────────────────────────────────
def _chunk_locations(fh) -> list[tuple[int, int]]:
    """前 8 KiB：1024 个「3 字节扇区偏移 + 1 字节扇区数」。"""
    fh.seek(0)
    head = fh.read(4096)
    if len(head) < 4096:
        raise MapError("region 文件头不完整")
    out = []
    for i in range(1024):
        raw = int.from_bytes(head[i * 4:i * 4 + 4], "big")
        out.append((raw >> 8, raw & 0xFF))
    return out


def _chunk_nbt(fh, sector: int, count: int) -> dict | None:
    fh.seek(sector * 4096)
    head = fh.read(5)
    if len(head) < 5:
        return None
    length = int.from_bytes(head[:4], "big")
    ctype = head[4]
    if length <= 1 or length > 2 * 1024 * 1024:
        return None
    payload = fh.read(length - 1)
    if len(payload) < length - 1:
        return None
    if ctype == 4:  # LZ4（部分整合包/模组存档），不支持
        return None
    if ctype == 3:  # 未压缩
        try:
            return _parse_nbt_plain(payload)
        except NbtError:
            return None
    try:
        return nbt.load_bytes(payload, max_bytes=_CHUNK_MAX_BYTES)
    except NbtError:
        return None


def _parse_nbt_plain(payload: bytes) -> dict:
    """未压缩区块（压缩类型 3）：跳过解压直接解析。"""
    r = nbt._Reader(payload)               # noqa: SLF001 - 同包内部工具
    tag = r._u8()                          # noqa: SLF001
    if tag != nbt.TAG_COMPOUND:
        raise NbtError("根标签不是 Compound")
    r._str()                               # noqa: SLF001
    return r.named(0)                      # noqa: SLF001


def _chunk_coords(root: dict, dv: int) -> tuple[int, int] | None:
    lvl = root.get("Level") if isinstance(root.get("Level"), dict) else None
    src = root if root.get("xPos") is not None else (lvl or {})
    try:
        return int(src["xPos"]), int(src["zPos"])
    except (KeyError, TypeError, ValueError):
        return None


def _sections(root: dict) -> list[dict]:
    if isinstance(root.get("sections"), list):
        return [s for s in root["sections"] if isinstance(s, dict)]
    lvl = root.get("Level")
    if isinstance(lvl, dict) and isinstance(lvl.get("Sections"), list):
        return [s for s in lvl["Sections"] if isinstance(s, dict)]
    return []


def _heightmap(root: dict) -> list[int]:
    """WORLD_SURFACE 高度（每列最高非空气方块 +1），解不出返回空列表。"""
    hm = root.get("Heightmaps")
    if not isinstance(hm, dict):
        lvl = root.get("Level")
        hm = lvl.get("Heightmaps") if isinstance(lvl, dict) else None
    if not isinstance(hm, dict):
        return []
    for key in ("WORLD_SURFACE", "MOTION_BLOCKING", "OCEAN_FLOOR"):
        raw = hm.get(key)
        if raw is None:
            continue
        dv = int(root.get("DataVersion") or 0)
        for crossing in (dv < _DV_NON_CROSSING, dv >= _DV_NON_CROSSING):
            try:
                vals = unpack_long_array(raw, 9, 256, crossing=crossing)
            except NbtError:
                return []
            # 1.18+ 世界高度 -64..319，高度图存 Y+64 → 上限 384。
            # 旧实现写死 255，会把新版存档的高度图整张判为无效，
            # 结果所有 region 都画成全透明（区块其实解析成功了）。
            if len(vals) == 256 and min(vals) >= 0 and max(vals) <= 384:
                return vals
    return []


def _section_palette(sec: dict, dv: int) -> tuple[list[str], object, int] | None:
    """→ (方块名列表, BlockStates 原始长数组, 位宽)；单一调色板时数组为 None。"""
    if isinstance(sec.get("block_states"), dict):
        pal = sec["block_states"].get("palette")
        raw = sec["block_states"].get("data")
    else:
        pal = sec.get("Palette")
        raw = sec.get("BlockStates")
    if not isinstance(pal, list) or not pal:
        return None
    names: list[str] = []
    for entry in pal:
        if isinstance(entry, dict):
            names.append(str(entry.get("Name") or "minecraft:air"))
        else:
            names.append(str(entry))
    if len(names) == 1 and raw is None:
        return names, None, 0
    if raw is None:
        return names, None, 0
    bits = max(4, (len(names) - 1).bit_length())
    return names, raw, bits


def _section_indices(sec: dict, dv: int, cache: dict,
                     sy: int) -> tuple[list[str], list[int] | None]:
    """解码一个 section 的 4096 个方块索引（结果按 Y 缓存）。"""
    if sy in cache:
        return cache[sy]
    got = _section_palette(sec, dv)
    if got is None:
        cache[sy] = (["minecraft:air"], None)
        return cache[sy]
    names, raw, bits = got
    if raw is None:
        idx: list[int] | None = None
    else:
        try:
            idx = unpack_long_array(raw, bits, 4096,
                                    crossing=dv < _DV_NON_CROSSING)
        except NbtError:
            idx = None
    cache[sy] = (names, idx)
    return cache[sy]


def _top_blocks(root: dict, dv: int) -> tuple[list[str], list[int]]:
    """256 列（z*16+x）的（表面方块 id, 表面 Y）；无方块时 Y 为 -1。"""
    sections = {}
    for sec in _sections(root):
        try:
            sections[int(sec.get("Y", 0))] = sec
        except (TypeError, ValueError):
            continue
    cache: dict[int, tuple[list[str], list[int] | None]] = {}
    out = ["minecraft:air"] * 256
    top_y = [-1] * 256

    def block_at(x: int, y: int, z: int) -> str:
        sy = y // 16
        sec = sections.get(sy)
        if sec is None:
            return "minecraft:air"
        names, idx = _section_indices(sec, dv, cache, sy)
        if idx is None:
            return names[0] if names else "minecraft:air"
        i = ((y - sy * 16) * 16 + z) * 16 + x
        if not (0 <= i < len(idx)) or idx[i] >= len(names):
            return "minecraft:air"
        return names[idx[i]]

    heights = _heightmap(root)
    if heights:
        # 高度图记的是表面上方一格（Y+1）；1.18 起再整体偏移 64 → Y+65
        h_base = 65 if dv >= _DV_EXPANDED_HEIGHT else 1
        for i, h in enumerate(heights):
            y = h - h_base
            if y < -64 or y > 319:
                continue
            sid = block_at(i % 16, y, i // 16)
            if is_air(sid):
                continue
            out[i] = sid
            top_y[i] = y
        return out, top_y

    # 老版本没有 Heightmaps：从最高的 section 往下扫，每列只认第一个非空气。
    pending = set(range(256))
    for sy in sorted(sections, reverse=True):
        names, idx = _section_indices(sections[sy], dv, cache, sy)
        for ly in range(15, -1, -1):
            if not pending:
                break
            for z in range(16):
                for x in range(16):
                    col = z * 16 + x
                    if col not in pending:
                        continue
                    i = (ly * 16 + z) * 16 + x
                    if idx is None:
                        name = names[0] if names else "minecraft:air"
                    elif i < len(idx) and idx[i] < len(names):
                        name = names[idx[i]]
                    else:
                        name = "minecraft:air"
                    if not is_air(name):
                        out[col] = name
                        top_y[col] = sy * 16 + ly
                        pending.discard(col)
        if not pending:
            break
    return out, top_y


def render_region(path: str) -> tuple[bytes, int, int, int] | None:
    """渲染一个 region → ``(RGBA bytes, 未知方块种类数, 区块数, 损坏槽位数)``。

    RGBA 为 512×512；没有区块的像素 alpha=0（由 UI 填底色）。

    round-214：**一个区块都没解析成功**（文件存在但内容损坏 / LZ4 压缩 /
    被杀软截断）时返回 ``None``，不再返回一张全透明 RGBA —— 旧实现会让
    ``load_region_image`` 把这张「看似正常的空白图」写进缓存，玩家看到的
    就是一张永久空白地图且没有任何错误提示。空 region（本来就没有区块）
    仍然返回全透明图，因为那是正确结果。
    """
    try:
        fh = open(path, "rb")
    except OSError:
        return None
    rgba = bytearray(REGION_BLOCKS * REGION_BLOCKS * 4)
    unknown: set[str] = set()
    chunks = 0
    failed = 0
    try:
        with fh:
            locs = _chunk_locations(fh)
            for slot, (sector, count) in enumerate(locs):
                if sector == 0 or count == 0:
                    continue
                root = _chunk_nbt(fh, sector, count)
                if not isinstance(root, dict):
                    failed += 1
                    continue
                dv = int(root.get("DataVersion") or 0)
                if dv <= 0:
                    lvl = root.get("Level")
                    dv = int(lvl.get("DataVersion") or 0) if isinstance(lvl, dict) else 0
                pos = _chunk_coords(root, dv)
                if pos is None:
                    continue
                # region 内区块槽位由文件名决定；xPos/zPos 缺失时退回槽位。
                cx = pos[0] % CHUNKS_PER_SIDE
                cz = pos[1] % CHUNKS_PER_SIDE
                tops, top_y = _top_blocks(root, dv)
                chunks += 1
                bx0 = cx * CHUNK_BLOCKS
                bz0 = cz * CHUNK_BLOCKS
                for z in range(CHUNK_BLOCKS):
                    row = (bz0 + z) * REGION_BLOCKS
                    for x in range(CHUNK_BLOCKS):
                        k = z * CHUNK_BLOCKS + x
                        bid = tops[k]
                        if is_air(bid):
                            continue
                        if not known(bid):
                            unknown.add(normalize(bid))
                        r, g, b = color_for(bid)
                        # 越高越亮：-64 层约 0.55，接近建筑限高约 1.0 封顶
                        shade = 0.55 + min(max(top_y[k], -64), 320) / 384.0 * 0.45
                        i = (row + bx0 + x) * 4
                        rgba[i] = min(255, int(r * shade))
                        rgba[i + 1] = min(255, int(g * shade))
                        rgba[i + 2] = min(255, int(b * shade))
                        rgba[i + 3] = 255
    except (OSError, ValueError):
        return None
    if chunks == 0 and failed > 0:
        # 全是坏块 / 不支持的压缩 → 这不是一张「空地图」，是解析失败。
        return None
    return bytes(rgba), len(unknown), chunks, failed


def image_cache_path(world_dir: str, dim: str, rx: int, rz: int,
                     src: str) -> str:
    """缓存文件按 mtime+size 命名：源文件一变，旧缓存自然不再命中。"""
    st = os.stat(src)
    key = hashlib.sha1(os.path.abspath(world_dir).encode("utf-8")).hexdigest()[:12]
    d = os.path.join(get_data_dir(), "map_cache", key,
                     dim or "overworld")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "%d.%d.%d.%d.png" % (rx, rz, st.st_mtime_ns, st.st_size))


# round-216：缓存治理。文件名带 mtime+size，意味着**每次区块变动都会新生成
# 一份**，而旧的那份从来没被删过——逛一圈地图就能在 data/map_cache 里堆出几百
# MB。两级清理：① 同一块（rx.rz）只留最新一份；② 整棵缓存树按总大小封顶，
# 超了就删最久没读过的。
_CACHE_TILE_KEEP = 128           # 每个维度目录最多保留的缓存块数
_CACHE_TOTAL_MB = 256            # map_cache 总大小上限
_cache_swept = False


def _prune_tile_versions(d: str, keep: str, rx: int, rz: int) -> None:
    """删掉同一块旧版本的缓存文件（不同 mtime/size 的同名族）。"""
    prefix = "%d.%d." % (rx, rz)
    keep_set = {os.path.basename(keep), os.path.basename(keep) + ".meta"}
    try:
        names = os.listdir(d)
    except OSError:
        return
    for n in names:
        if n.startswith(prefix) and n not in keep_set:
            try:
                os.remove(os.path.join(d, n))
            except OSError:
                pass


def _prune_dir_budget(d: str, keep_name: str) -> None:
    """单个维度目录按**块数**封顶，超出部分按 mtime 从旧到新删。"""
    try:
        names = [n for n in os.listdir(d) if n.endswith(".png")]
    except OSError:
        return
    if len(names) <= _CACHE_TILE_KEEP:
        return
    rows = []
    for n in names:
        if n == keep_name:
            continue
        try:
            rows.append((os.path.getmtime(os.path.join(d, n)), n))
        except OSError:
            continue
    rows.sort()
    excess = len(names) - _CACHE_TILE_KEEP
    for _mt, n in rows[:max(0, excess)]:
        for p in (os.path.join(d, n), os.path.join(d, n) + ".meta"):
            try:
                os.remove(p)
            except OSError:
                pass


def prune_cache_budget(max_mb: int = _CACHE_TOTAL_MB) -> int:
    """整棵 map_cache 按总大小封顶，返回删除的文件数。

    进程内只跑一次（地图对话框每次打开都会触发写入路径，没必要回回全树统计）。
    """
    global _cache_swept
    if _cache_swept:
        return 0
    _cache_swept = True
    root = os.path.join(get_data_dir(), "map_cache")
    if not os.path.isdir(root):
        return 0
    entries = []
    total = 0
    for base, _dirs, files in os.walk(root):
        for fn in files:
            p = os.path.join(base, fn)
            try:
                st = os.stat(p)
            except OSError:
                continue
            entries.append((st.st_mtime, st.st_size, p))
            total += st.st_size
    if total <= max_mb * 1024 * 1024:
        return 0
    entries.sort()          # 最久未改写的先删
    limit = max_mb * 1024 * 1024
    removed = 0
    for _mt, size, p in entries:
        if total <= limit:
            break
        try:
            os.remove(p)
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


def load_region_image(world_dir: str, dim: str, rx: int, rz: int,
                      *, with_stats: bool = False):
    """取 region 顶视图（带磁盘缓存）。返回 QImage 或 None。

    ``with_stats=True`` 时返回 ``(QImage, 未知方块种类数, 区块数)``，供地图
    对话框统计图例；缓存命中时统计值随缓存文件旁的 ``.meta`` 一起复用。
    """
    from PySide6.QtGui import QImage
    src = region_path(world_dir, dim, rx, rz)
    if not os.path.isfile(src):
        return None
    try:
        cache = image_cache_path(world_dir, dim, rx, rz, src)
    except OSError:
        cache = ""
    if cache and os.path.isfile(cache):
        img = QImage(cache)
        if not img.isNull():
            # round-214：缓存必须带「区块数 / 损坏数」才可信。旧版本只有
            # 两个值，而且会把「整片解析失败」存成全透明 PNG —— 这里把
            # 旧格式和 broken 标记都判为无效，落到下面重渲染并覆盖。
            meta_ok = False
            unknown = chunks = 0
            try:
                with open(cache + ".meta", "r", encoding="utf-8") as fh:
                    parts = [int(x) for x in fh.read().strip().split(",")]
                if len(parts) >= 3:
                    unknown, chunks, failed = parts[0], parts[1], parts[2]
                    if not (chunks == 0 and failed > 0):
                        meta_ok = True
            except (OSError, ValueError):
                meta_ok = False
            if meta_ok:
                if not with_stats:
                    return img
                return img, unknown, chunks
    got = render_region(src)
    if got is None:
        return None
    data, unknown, chunks, failed = got
    img = QImage(data, REGION_BLOCKS, REGION_BLOCKS,
                 REGION_BLOCKS * 4, QImage.Format.Format_RGBA8888)
    if cache:
        try:
            img.save(cache, "PNG")
            with open(cache + ".meta", "w", encoding="utf-8") as fh:
                fh.write("%d,%d,%d" % (unknown, chunks, failed))
            _d = os.path.dirname(cache)
            _prune_tile_versions(_d, cache, rx, rz)
            _prune_dir_budget(_d, os.path.basename(cache))
            prune_cache_budget()
        except Exception:  # noqa: BLE001 - 缓存失败不影响显示
            pass
    if with_stats:
        return img, unknown, chunks
    return img
