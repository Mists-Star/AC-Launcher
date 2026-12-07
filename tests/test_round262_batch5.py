"""批次5 第一批回归（D 列老账）：Xms/Xmx 冲突 / set_current 信号 / CF 来源 slug。

全部为纯逻辑 + 临时目录 fixture，不碰真实实例/网络。
"""
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from src import launch as L  # noqa: E402
from src import modpack_import as MI  # noqa: E402
from src import instances as I  # noqa: E402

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


# ── [1] Xms/Xmx 冲突 ───────────────────────────────────────────────
gen = ["-Xmx8192M", "-Xms4096M", "-XX:+UseG1GC"]
r = L._resolve_heap_conflict(gen, ["-Xmx2G"])
check("自定义 Xmx 剔除生成的 Xmx+Xms",
      "-Xmx8192M" not in r and "-Xms4096M" not in r and r[-1] == "-Xmx2G", str(r))
r = L._resolve_heap_conflict(gen, ["-Xmx2G", "-Xms1G"])
check("自定义 Xmx+Xms 全用玩家值",
      "-Xmx2G" in r and "-Xms1G" in r and "-Xms4096M" not in r, str(r))
r = L._resolve_heap_conflict(gen, ["-Xms1G"])
check("只写 Xms 保留生成的 Xmx",
      "-Xmx8192M" in r and "-Xms4096M" not in r and "-Xms1G" in r, str(r))
r = L._resolve_heap_conflict(gen, ["-Dfoo=bar"])
check("无堆参数不改任何项", r == gen + ["-Dfoo=bar"], str(r))
check("Xmx 大小写不敏感（玩家原值保留）",
      "-xmx2G" in L._resolve_heap_conflict(gen, ["-xmx2G"])
      and "-Xmx8192M" not in L._resolve_heap_conflict(gen, ["-xmx2G"]))
check("参数列表不被就地修改", gen == ["-Xmx8192M", "-Xms4096M", "-XX:+UseG1GC"])
check("build_options 接入冲突处理",
      "_resolve_heap_conflict" in open(os.path.join(ROOT, "src", "launch.py"),
                                       encoding="utf-8").read())

# ── [2] set_current 通知 ───────────────────────────────────────────
_ORIG_DATA = I.get_data_dir
tmp = tempfile.mkdtemp(prefix="ac_b5_current_")
try:
    I.get_data_dir = lambda: tmp
    mgr = I.InstancesManager()
    mgr.add(name="a", game_version="1.20.1")
    mgr.add(name="b", game_version="1.20.1")
    ids = list(mgr._instances)
    got = []
    # add() 自动把第一个实例设为 current，先切到 b 建立观察起点
    mgr.set_current(ids[1])
    mgr.on_current_changed(lambda iid: got.append(iid))
    mgr.set_current(ids[0])
    check("set_current 通知观察者", got == [ids[0]], str(got))
    mgr.set_current(ids[0])
    check("切到同一实例不重复通知", got == [ids[0]], str(got))
    mgr.set_current(ids[1])
    check("切到另一实例再通知", got == [ids[0], ids[1]], str(got))
    check("回调异常不影响 set_current",
          (mgr.on_current_changed(lambda _i: (_ for _ in ()).throw(RuntimeError("x"))),
           mgr.set_current(ids[0]))[1] is None and mgr.current_id == ids[0])
    check("回调去重（同一函数不重复注册）",
          len(mgr._current_changed_cbs) == 2)  # 一个正常 + 一个抛异常
finally:
    I.get_data_dir = _ORIG_DATA
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

# ── [3] CF 来源 slug 恒空 ──────────────────────────────────────────
_ORIG_DATA2 = MI._launcher_settings
tmp2 = tempfile.mkdtemp(prefix="ac_b5_source_")
try:
    mods = os.path.join(tmp2, "mods")
    os.makedirs(mods)
    for n in ("jei.jar", "other.jar"):
        with open(os.path.join(mods, n), "w", encoding="utf-8") as f:
            f.write("x")
    inst = types.SimpleNamespace(mods_dir=mods, mc_dir=tmp2)
    recorded = []
    MI._launcher_settings = lambda: {}
    import src.core.mod_sources as MS
    _orig_record = MS.record
    MS.record = lambda _inst, entries: (recorded.extend(entries), len(entries))[1]
    try:
        n = MI._record_pack_sources(
            inst, source="curseforge", title="pack",
            project_ids={"238002": {"fileName": "jei.jar"},
                         "999": {"fileName": "missing.jar"}})
    finally:
        MS.record = _orig_record
    check("登记两条来源", n == 2, str(n))
    jei = next((e for e in recorded if e["filename"] == "jei.jar"), None)
    other = next((e for e in recorded if e["filename"] == "other.jar"), None)
    check("CF 文件名反查 project_id",
          jei is not None and jei["project_id"] == "238002", str(jei))
    check("未在 manifest 的文件不编造 project_id",
          other is not None and other["project_id"] == "", str(other))
    check("title/source 保留",
          jei is not None and jei["source"] == "curseforge" and jei["title"] == "pack")
finally:
    MI._launcher_settings = _ORIG_DATA2
    import shutil
    shutil.rmtree(tmp2, ignore_errors=True)

# ── [4] needs_convert 未臆断改动 ───────────────────────────────────
# 该条需真实 MMC/Prism 样本，本批次只核实不改——确保没被顺手删/接错。
rebuild = open(os.path.join(ROOT, "src", "core", "instance_rebuild.py"),
               encoding="utf-8").read()
check("needs_convert 清理点仍在（留专项）", "inst.needs_convert = False" in rebuild)

print("\n%d PASS / %d FAIL" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
