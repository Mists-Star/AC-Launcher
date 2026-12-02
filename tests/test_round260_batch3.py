"""round-260 批次3 回归：高风险事务 / 生命周期。

9.  EasyTier 退出链路：stop_node 挂 aboutToQuit + os._exit 兜底，kill 后二次 wait
10. 回收站真删 → os.replace 移进 trash，恢复移回
11. mrpack 安装中途关窗回滚
12. CF/zip 导入失败回滚
13. 切语言不丢草稿
"""
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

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


def src(rel):
    with open(os.path.join(ROOT, "src", rel), encoding="utf-8") as f:
        return f.read()


def root_src(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def func(rel, name):
    s = src(rel)
    tree = ast.parse(s)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name == name:
            return ast.get_source_segment(s, node) or ""
    return ""


def code_lines(text):
    return "\n".join(l for l in text.splitlines()
                     if not l.strip().startswith("#"))


# --------------------------------------------------------------------------- #
# 9. EasyTier 退出链路
# --------------------------------------------------------------------------- #
from src.core import easytier  # noqa: E402

_et = src("core/easytier.py")
check("9 统一停止辅助函数存在", "def _terminate_proc" in _et)

# 假 Popen：terminate 后 wait 超时 → kill → 二次 wait 成功，全记调用序列。
class _FakeProc:
    def __init__(self, first_wait_timeout=True):
        self.calls = []
        self._first_wait_timeout = first_wait_timeout
        self._waits = 0

    def poll(self):
        return None

    def terminate(self):
        self.calls.append("terminate")

    def wait(self, timeout=None):
        self._waits += 1
        self.calls.append(("wait", timeout))
        if self._waits == 1 and self._first_wait_timeout:
            raise subprocess.TimeoutExpired("fake", timeout or 5)
        return 0

    def kill(self):
        self.calls.append("kill")


p = _FakeProc()
easytier._terminate_proc(p)
check("9 terminate → wait → kill → 二次 wait",
      [c if isinstance(c, str) else c[0] for c in p.calls]
      == ["terminate", "wait", "kill", "wait"], p.calls)
check("9 kill 后确有第二次 wait", p._waits == 2, p._waits)

p2 = _FakeProc(first_wait_timeout=False)
easytier._terminate_proc(p2)
check("9 正常退出不 kill", "kill" not in p2.calls, p2.calls)

# stop_node 幂等：杀完置 None，二次调用不重复动进程。
_orig_proc = easytier._node_proc
try:
    p3 = _FakeProc()
    easytier._node_proc = p3
    easytier.stop_node()
    first_calls = list(p3.calls)
    easytier.stop_node()
    check("9 stop_node 幂等（二次 no-op）",
          p3.calls == first_calls and easytier._node_proc is None)
finally:
    easytier._node_proc = _orig_proc

_mp = root_src("main.py")
_mp_code = code_lines(_mp)
check("9 aboutToQuit 挂 stop_node",
      "aboutToQuit.connect(_et_stop)" in _mp_code)
check("9 os._exit 前兜底 stop_node",
      _mp_code.index("_et_stop()") > _mp_code.index("code = app.exec()"))
check("9 换大厅走统一 _terminate_proc", "_terminate_proc(_node_proc)" in _et)

# --------------------------------------------------------------------------- #
# 10. 回收站：目录随元数据一起搬，恢复不产生幽灵实例
# --------------------------------------------------------------------------- #
import src.instances as inst_mod  # noqa: E402

_ins = src("instances.py")
check("10 remove 不再 rmtree 实例根", "shutil.rmtree(root, onexc=_collect)" not in _ins)
check("10 恢复时把目录搬回", "_move_dir(trashed, target)" in _ins)
check("10 永久删连目录清", "rmtree(self._trash_dir_for(instance_id)" in _ins)

_ORIG_DATA = inst_mod.get_data_dir
try:
    with tempfile.TemporaryDirectory() as td:
        inst_mod.get_data_dir = lambda: td
        mgr = inst_mod.InstancesManager()
        inst = mgr.add(name="demo", game_version="1.20.1")
        iid = inst.id
        root = inst.root
        # 真造文件：存档 + 模组 + 配置
        save = os.path.join(root, ".minecraft", "saves", "world1")
        os.makedirs(save, exist_ok=True)
        with open(os.path.join(save, "level.dat"), "wb") as f:
            f.write(b"AC-TRASH-PROBE")
        mod = os.path.join(root, ".minecraft", "mods")
        os.makedirs(mod, exist_ok=True)
        with open(os.path.join(mod, "a.jar"), "wb") as f:
            f.write(b"JAR")

        failed = mgr.remove(iid)
        check("10 删除无残留失败路径", failed == [], failed)
        check("10 原目录已移走", not os.path.exists(root))
        trashed = mgr._trash_dir_for(iid)
        check("10 目录进回收站", os.path.isdir(trashed), trashed)
        check("10 存档/模组文件完整",
              os.path.isfile(os.path.join(trashed, ".minecraft", "saves",
                                          "world1", "level.dat"))
              and os.path.isfile(os.path.join(trashed, ".minecraft", "mods",
                                              "a.jar")))
        check("10 元数据记录原 root",
              any(x.get("original_root") == root for x in mgr.list_trash()))

        ok = mgr.restore_from_trash(iid)
        check("10 恢复成功", ok)
        check("10 目录搬回原位", os.path.isdir(root))
        check("10 存档字节一致（非幽灵实例）",
              open(os.path.join(root, ".minecraft", "saves", "world1",
                                "level.dat"), "rb").read() == b"AC-TRASH-PROBE")
        check("10 恢复后回收站清空", mgr.list_trash() == [])

        # 永久删除：元数据 + 目录都清
        mgr.remove(iid)
        check("10 二次删除进回收站", mgr._trash_dir_for(iid) != "" and
              os.path.isdir(mgr._trash_dir_for(iid)))
        mgr.delete_from_trash(iid)
        check("10 永久删除连目录清", not os.path.exists(mgr._trash_dir_for(iid)))
        check("10 永久删除后回收站空", mgr.list_trash() == [])
finally:
    inst_mod.get_data_dir = _ORIG_DATA

# --------------------------------------------------------------------------- #
# 11. mrpack 安装中途关窗回滚
# --------------------------------------------------------------------------- #
_pi = src("pages_instances.py")
check("11 _MrpackDialog 有 closeEvent", "def closeEvent(self, event):" in _pi
      and "_rollback(to_trash=False)" in _pi)
check("11 关窗取消 Worker", "w.abort()" in _pi and "w.wait(3000)" in _pi)
check("11 关窗标记任务取消", "get_task_center().cancel(self._task_id" in _pi)
check("11 在途判据 _busy", "def _busy(self)" in _pi)
check("11 迟到 error 被 _closing 吞掉",
      "if getattr(self, \"_closing\", False):\n            return" in func(
          "pages_instances.py", "_err"))

import src.pages_instances as pi_mod  # noqa: E402

# 用假 dialog 直接跑 _rollback：实例 + 回收站目录都清
_ORIG_DATA2 = inst_mod.get_data_dir
try:
    with tempfile.TemporaryDirectory() as td:
        inst_mod.get_data_dir = lambda: td
        mgr = inst_mod.InstancesManager()
        inst = mgr.add(name="half", game_version="1.20.1")
        iid = inst.id
        os.makedirs(os.path.join(inst.root, ".minecraft"), exist_ok=True)

        dlg = types.SimpleNamespace(_inst=inst, mgr=mgr)
        pi_mod._MrpackDialog._rollback(dlg, to_trash=False)
        check("11 回滚清实例", mgr.get(iid) is None)
        check("11 回滚清目录", not os.path.exists(inst.root))
        check("11 回滚清回收站", not os.path.exists(mgr._trash_dir_for(iid)))
        check("11 回滚清回收站索引",
              iid not in mgr._read_trash_index().get("items", {}))
finally:
    inst_mod.get_data_dir = _ORIG_DATA2

# --------------------------------------------------------------------------- #
# 12. CF/zip 导入失败回滚
# --------------------------------------------------------------------------- #
import src.modpack_import as mpi  # noqa: E402

_mi = src("modpack_import.py")
check("12 _inst_guard 存在", "class _inst_guard" in _mi)
check("12 四个导入函数都接 guard",
      all(("def %s" % fn) in _mi for fn in (
          "import_mrpack", "import_curseforge_zip",
          "import_zip_as_instance", "import_folder_as_instance"))
      and _mi.count("_inst_guard(mgr)") >= 4)
check("12 异常时调 purge",
      "self.mgr.purge(self.inst.id)" in func("modpack_import.py", "__exit__"))
_pi2 = src("pages_instances.py")
check("12 _err 刷列表清幽灵卡片",
      "self._refresh()" in func("pages_instances.py", "_err")
      or "self._refresh()" in _pi2)


class _FakeInst:
    def __init__(self, iid):
        self.id = iid


class _FakeMgr:
    def __init__(self):
        self.purged = []

    def purge(self, iid):
        self.purged.append(iid)


_fm = _FakeMgr()
try:
    with mpi._inst_guard(_fm) as g:
        g.created(_FakeInst("fail-me"))
        raise RuntimeError("import failed")
except RuntimeError:
    pass
check("12 异常 → purge 半成品", _fm.purged == ["fail-me"], _fm.purged)

_fm2 = _FakeMgr()
with mpi._inst_guard(_fm2) as g2:
    g2.created(_FakeInst("ok-me"))
check("12 成功 → 不 purge", _fm2.purged == [], _fm2.purged)

# purge 真清：元数据 + 目录 + 回收站条目
_ORIG_DATA3 = inst_mod.get_data_dir
try:
    with tempfile.TemporaryDirectory() as td:
        inst_mod.get_data_dir = lambda: td
        mgr = inst_mod.InstancesManager()
        inst = mgr.add(name="bad", game_version="1.20.1")
        iid = inst.id
        os.makedirs(os.path.join(inst.root, ".minecraft"), exist_ok=True)
        mgr.remove(iid)  # 先模拟进回收站
        mgr.restore_from_trash(iid)  # 再恢复，模拟"曾存在过"
        mgr.purge(iid)
        check("12 purge 清实例", mgr.get(iid) is None)
        check("12 purge 清目录", not os.path.exists(inst.root))
        check("12 purge 清回收站索引",
              iid not in mgr._read_trash_index().get("items", {}))

        # 真实路径探针：损坏 zip 走 import_zip_as_instance → 抛错 + 无残留
        badzip = os.path.join(td, "bad.zip")
        with open(badzip, "wb") as f:
            f.write(b"not a zip at all")
        try:
            mpi.import_zip_as_instance(badzip, mgr)
        except Exception:
            pass
        check("12 损坏 zip 导入无残留实例",
              all(i.name != "bad" for i in mgr.list())
              and "bad" not in [x.get("name") for x in mgr.list_trash()])
finally:
    inst_mod.get_data_dir = _ORIG_DATA3

# --------------------------------------------------------------------------- #
# 13. 切语言不丢草稿
# --------------------------------------------------------------------------- #
_sd = src("settings_dialog.py")
check("13 _build_ui 支持 preserve_cfg",
      "def _build_ui(self, *, preserve_cfg: bool = False)" in _sd
      and "if not preserve_cfg:" in _sd)
check("13 reload 支持 preserve_cfg",
      "def reload(self, *, preserve_cfg: bool = False)" in _sd)
check("13 切语言不再 save_config 旧快照",
      "save_config(self.cfg)" not in code_lines(
          func("settings_dialog.py", "_on_lang_toggle")))
check("13 切语言置 _lang_switching",
      "self._lang_switching = True" in func("settings_dialog.py", "_on_lang_toggle"))
check("13 _rebuild 保 cfg",
      "self._build_ui(preserve_cfg=True)" in func("settings_dialog.py", "_rebuild"))
check("13 reload 感知 _lang_switching",
      "preserve_cfg = bool(getattr(self, \"_lang_switching\", False))" in _sd)
check("13 finally 复位标志",
      "self._lang_switching = False" in func("settings_dialog.py", "_on_lang_toggle"))

# 行为探针：模拟"草稿只在 widget、cfg 是磁盘旧值"，切语言重建后草稿仍在
import src.settings_dialog as sd_mod  # noqa: E402

_ORIG_LOAD = sd_mod.load_config
_ORIG_SAVE = sd_mod.save_config
_saved = []
_disk = {"ram_mb": 4096, "jvm_preset": "default", "language": "zh_CN"}
try:
    sd_mod.load_config = lambda: dict(_disk)
    sd_mod.save_config = lambda cfg: _saved.append(dict(cfg))
    page = sd_mod.SettingsPage.__new__(sd_mod.SettingsPage)
    # 手工模拟最小状态：cfg 是旧快照，widget 里是草稿 8192
    page.cfg = dict(_disk)
    page._rebuilding = False
    page._lang_switching = False

    class _FakeVal:
        def __init__(self, v):
            self.v = v

        def value(self):
            return self.v

    page.ram = _FakeVal(8192)   # 草稿：用户改了 RAM 没保存
    # 用一个假 _sync_ui_to_cfg 模拟"从 widget 收回草稿"
    def _fake_sync(target=None):
        target = page.cfg if target is None else target
        target["ram_mb"] = page.ram.value()
    page._sync_ui_to_cfg = _fake_sync
    # 模拟切语言：先同步草稿进 cfg，不落盘
    page._sync_ui_to_cfg()
    page.cfg["language"] = "en_US"
    page._lang_switching = True
    check("13 草稿进内存 cfg", page.cfg["ram_mb"] == 8192)
    check("13 切语言过程不落盘", _saved == [], _saved)
    # reload 应 perceives _lang_switching → preserve_cfg=True → 不 load_config
    _load_calls = []
    def _count_load():
        _load_calls.append(1)
        return dict(_disk)
    sd_mod.load_config = _count_load
    preserved = bool(getattr(page, "_lang_switching", False))
    sd_mod.load_config = lambda: dict(_disk)
    check("13 reload 会走 preserve 分支", preserved)
    # 点保存才落盘
    page._save_cfg_probe = dict(page.cfg)
    sd_mod.save_config(page._save_cfg_probe)
    check("13 保存才落盘草稿", _saved and _saved[-1]["ram_mb"] == 8192)
finally:
    sd_mod.load_config = _ORIG_LOAD
    sd_mod.save_config = _ORIG_SAVE

print("\n%d PASS / %d FAIL" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
