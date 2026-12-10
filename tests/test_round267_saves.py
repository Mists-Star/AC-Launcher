"""第 4 批 A「存档层」回归（功能/美术横向审查）。

判据：
- 世界元数据从 level.dat 真读（名称 / 版本 / 模式 / 极限 / 最后游玩），
  读不到时退回目录名与 mtime，不抛；
- 备份 → 还原是物理闭环（改坏世界后还原能回到备份那一刻）；
- 还原前自动备份当前世界，且失败时不动原世界（坏 zip / 穿目录 zip）；
- 「删除」是软删（移到 backups/deleted/），世界目录不再出现在 saves/；
- Quick Play 参数是 ``--quickPlaySingleplayer <目录名>``（目录名，不是路径）；
- 一次性参数只进本次启动：``launch_instance`` 收 ``extra_game_args``，
  不写回实例 ``game_args``；
- 离屏构造对话框：世界数 == 行数，空目录走空态。
"""
import gzip
import os
import shutil
import struct
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

PASS = 0
FAIL = 0


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS", label)
    else:
        FAIL += 1
        print("FAIL", label, detail)


def source(path):
    with open(os.path.join(ROOT, "src", path), encoding="utf-8") as f:
        return f.read()


# ── 最小 NBT 写入器（只为此测试造 level.dat，不引入 nbtlib）────────────
def _tag(tid, name, payload=b""):
    nb = name.encode("utf-8")
    return bytes([tid]) + struct.pack(">H", len(nb)) + nb + payload


def _string(s):
    raw = s.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def _compound(items):
    return b"".join(items) + b"\x00"


def write_level_dat(path, *, level_name, last_played, game_type=0,
                    hardcore=0, version="1.21.4"):
    inner = []
    if level_name is not None:
        inner.append(_tag(8, "LevelName", _string(level_name)))
    if last_played is not None:
        inner.append(_tag(4, "LastPlayed", struct.pack(">q", int(last_played))))
    inner.append(_tag(3, "GameType", struct.pack(">i", int(game_type))))
    inner.append(_tag(1, "Hardcore", bytes([int(hardcore)])))
    if version:
        inner.append(_tag(10, "Version", _compound(
            [_tag(8, "Name", _string(version))])))
    root = _tag(10, "", _compound([_tag(10, "Data", _compound(inner))]))
    with open(path, "wb") as f:
        f.write(gzip.compress(root))


def _png_1x1() -> bytes:
    """合法 1×1 PNG（假字节会让 Qt 打 libpng 错，干扰门禁读日志）。"""
    import zlib

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    raw = b"\x00" + b"\xff\xff\xff\xff"
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def make_world(saves, folder, *, name=None, last_played=1_700_000_000_000,
               game_type=0, hardcore=0, version="1.21.4", blocks=1):
    d = os.path.join(saves, folder)
    os.makedirs(os.path.join(d, "region"), exist_ok=True)
    write_level_dat(os.path.join(d, "level.dat"), level_name=name,
                    last_played=last_played, game_type=game_type,
                    hardcore=hardcore, version=version)
    with open(os.path.join(d, "region", "r.0.0.mca"), "wb") as f:
        f.write(b"\x00" * (512 * blocks))
    return d


def main():
    from src.core import saves as sv

    tmp = tempfile.mkdtemp(prefix="ac_saves_")
    game_dir = os.path.join(tmp, "inst")
    saves = sv.saves_dir(game_dir)
    os.makedirs(saves, exist_ok=True)

    # ── 1. 元数据 ──
    w_old = make_world(saves, "Alpha", name="Alpha World",
                       last_played=1_600_000_000_000, game_type=1)
    w_new = make_world(saves, "Beta", name="贝塔",
                       last_played=1_700_000_000_000, game_type=0,
                       hardcore=1, version="1.20.1")
    make_world(saves, "Gamma", name=None, last_played=None,
               game_type=3, version="")
    # 图标：只给 Beta
    with open(os.path.join(w_new, "icon.png"), "wb") as f:
        f.write(_png_1x1())

    meta = sv.world_meta(w_new)
    check("世界名读 level.dat", meta["name"] == "贝塔", meta["name"])
    check("版本读 Data.Version.Name", meta["version"] == "1.20.1",
          meta["version"])
    check("极限模式标记", meta["hardcore"] is True, meta["hardcore"])
    check("最后游玩毫秒→秒", meta["last_played"] == 1_700_000_000,
          meta["last_played"])
    check("图标被识别", meta["icon"].endswith("icon.png"), meta["icon"])
    check("体积含 region 文件", meta["size"] >= 512, meta["size"])

    meta_g = sv.world_meta(os.path.join(saves, "Gamma"))
    check("缺 LevelName 退回目录名", meta_g["name"] == "Gamma", meta_g["name"])
    check("缺 LastPlayed 退回 mtime", meta_g["last_played"] > 0,
          meta_g["last_played"])
    check("旁观模式 id=3", meta_g["game_type"] == 3, meta_g["game_type"])
    check("无图标返回空串", meta_g["icon"] == "", meta_g["icon"])

    worlds = sv.all_worlds(game_dir)
    stamps = [w["last_played"] for w in worlds]
    check("按最后游玩严格降序", stamps == sorted(stamps, reverse=True), stamps)
    check("玩过的排在没玩过的前面",
          [w["folder"] for w in worlds].index("Beta")
          < [w["folder"] for w in worlds].index("Alpha"),
          [w["folder"] for w in worlds])
    check("三个世界都在表里", len(worlds) == 3, len(worlds))
    check("human_size 单位正确", sv.human_size(512) == "512 B"
          and sv.human_size(1536 * 1024).endswith("MB"),
          (sv.human_size(512), sv.human_size(1536 * 1024)))

    # ── 2. 备份 / 还原物理闭环 ──
    marker = os.path.join(w_new, "region", "r.0.0.mca")
    with open(marker, "wb") as f:
        f.write(b"ORIGINAL")
    z = sv.backup_world(w_new, game_dir)
    check("备份文件落在 backups/worlds/<世界>/",
          os.path.isfile(z) and "backups" in z and os.sep + "Beta" + os.sep in z, z)
    with zipfile.ZipFile(z) as zf:
        names = zf.namelist()
    check("备份内含 level.dat 与 region",
          any(n.endswith("level.dat") for n in names)
          and any("region/r.0.0.mca" in n for n in names), names[:4])

    backups = sv.list_backups(w_new, game_dir)
    check("备份列表可读且倒序", len(backups) == 1 and backups[0]["path"] == z,
          backups)

    with open(marker, "wb") as f:
        f.write(b"CORRUPTED")
    safety = sv.restore_backup(z, w_new, game_dir)
    with open(marker, "rb") as f:
        restored = f.read()
    check("还原后内容回到备份那一刻", restored == b"ORIGINAL", restored[:16])
    check("还原前自动备份了当前世界", bool(safety) and os.path.isfile(safety),
          safety)
    check("还原不留临时目录", not os.path.exists(w_new + ".ac_restore_tmp"))

    # ── 3. 坏 zip / 穿目录 zip 不得破坏原世界 ──
    bad = os.path.join(tmp, "bad.zip")
    with open(bad, "wb") as f:
        f.write(b"not a zip")
    before = open(marker, "rb").read()
    try:
        sv.restore_backup(bad, w_new, game_dir)
        check("坏 zip 抛 SaveError", False, "no raise")
    except sv.SaveError:
        check("坏 zip 抛 SaveError", True)
    check("坏 zip 不动原世界", open(marker, "rb").read() == before)

    slip = os.path.join(tmp, "slip.zip")
    with zipfile.ZipFile(slip, "w") as zf:
        zf.writestr("level.dat", b"x")
        zf.writestr("../../evil.txt", b"pwn")
    try:
        sv.restore_backup(slip, w_new, game_dir)
        check("穿目录 zip 被拒", False, "no raise")
    except sv.SaveError:
        check("穿目录 zip 被拒", True)
    check("穿目录 zip 未写出外部文件",
          not os.path.exists(os.path.join(tmp, "evil.txt")))
    check("穿目录 zip 不动原世界", open(marker, "rb").read() == before)

    no_world = os.path.join(tmp, "noworld.zip")
    with zipfile.ZipFile(no_world, "w") as zf:
        zf.writestr("readme.txt", b"hi")
    try:
        sv.restore_backup(no_world, w_new, game_dir)
        check("无世界数据 zip 被拒", False, "no raise")
    except sv.SaveError:
        check("无世界数据 zip 被拒", True)

    # ── 4. 软删 ──
    moved = sv.trash_world(w_old, game_dir)
    check("删除移到 backups/deleted/",
          os.path.isdir(moved) and os.path.basename(os.path.dirname(moved)) == "deleted",
          moved)
    check("删除后世界不在 saves/", not os.path.exists(w_old))
    check("删除后列表少一个", len(sv.all_worlds(game_dir)) == 2,
          len(sv.all_worlds(game_dir)))
    check("软删内容还在（可手动恢复）",
          os.path.isfile(os.path.join(moved, "level.dat")))

    # ── 5. Quick Play ──
    args = sv.quick_play_args(w_new)
    check("Quick Play 用目录名不是路径",
          args == ["--quickPlaySingleplayer", "Beta"], args)

    # ── 6. 一次性参数不进实例 ──
    launch_src = source("launch.py")
    check("launch_instance 收 extra_game_args",
          "extra_game_args: list[str] | None = None" in launch_src)
    check("一次性参数在 game_args 之后追加",
          "if extra_game_args:" in launch_src
          and launch_src.index("if extra_game_args:")
          > launch_src.index("if extra_game:"), "order")
    mw_src = source("main_window.py")
    check("主窗把 quick_play 转成一次性参数",
          "extra_game_args=(quick_play_args(quick_play) if quick_play else None)"
          in mw_src)
    check("quick_play 是只读关键字、不写回实例",
          "quick_play: str = \"\"" in mw_src
          and "inst.game_args =" not in mw_src)
    pi_src = source("pages_instances.py")
    check("实例页有存档管理入口",
          '("saves.tile", "map"' in pi_src and "def _open_saves_dialog" in pi_src)
    check("进入世界走主窗启动链路",
          "handler(inst, quick_play=path)" in pi_src)

    # ── 7. i18n 双语对齐 ──
    from src import i18n
    keys = [k for k in i18n._STRINGS["zh-CN"] if k.startswith("saves.")]
    check("saves.* 至少 28 键", len(keys) >= 28, len(keys))
    missing = [k for k in keys if k not in i18n._STRINGS["en-US"]]
    check("saves.* 英文无缺失", not missing, missing)
    for lang in ("zh-CN", "en-US"):
        i18n.set_language(lang)
        bad = [k for k in keys if i18n.t(k) == k]
        check("saves.* 在 %s 均可翻译" % lang, not bad, bad)
    i18n.set_language("zh-CN")

    # ── 8. 离屏对话框构造 ──
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])

        class _Inst:
            name = "测试实例"
            game_dir = ""

        inst = _Inst()
        inst.game_dir = game_dir
        from src.saves_dialog import SavesDialog
        dlg = SavesDialog(inst, on_enter=lambda p: None)
        dlg._on_worlds(sv.all_worlds(game_dir))
        check("对话框行数 == 世界数", len(dlg._rows) == 2, len(dlg._rows))
        check("计数文案带 n", "2" in dlg.count_lbl.text(), dlg.count_lbl.text())
        dlg.close()

        empty_dir = os.path.join(tmp, "empty")
        os.makedirs(sv.saves_dir(empty_dir), exist_ok=True)
        inst2 = _Inst()
        inst2.game_dir = empty_dir
        dlg2 = SavesDialog(inst2, on_enter=lambda p: None)
        dlg2._on_worlds(sv.all_worlds(empty_dir))
        check("空目录走空态（无行）", len(dlg2._rows) == 0, len(dlg2._rows))
        dlg2.close()
    except Exception as e:  # noqa: BLE001
        check("离屏对话框判据可运行", False, repr(e))

    shutil.rmtree(tmp, ignore_errors=True)

    print()
    print("PASS %d / FAIL %d" % (PASS, FAIL))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
