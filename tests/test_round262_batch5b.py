"""批次5 第二批回归（D 列老账）：pcl2 切语言顶栏 / 模组更新备份 /
模组启停用覆盖 / 补库失败记成功。

物理探针 + 临时目录 fixture，不碰真实实例 / 网络 / 游戏进程。
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from src import mod_updater as MU  # noqa: E402
from src import net_api  # noqa: E402
from src.core import last_session  # noqa: E402
from src.mod_list import ModListPanel  # noqa: E402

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


def func_body(path, name):
    """粗略截出一个 def 的正文（到下一个同缩进 def 为止）。"""
    lines = source(path).splitlines()
    # 同名方法可能分属不同类（main_window 里有两个 retranslate_ui），
    # 取最后一个 = MainWindow 的那个，避免断言打在错误对象上。
    starts = [i for i, l in enumerate(lines) if l.strip().startswith("def " + name)]
    start = starts[-1]
    indent = len(lines[start]) - len(lines[start].lstrip())
    out = []
    for l in lines[start + 1:]:
        if l.strip() and not l.startswith(" " * (indent + 1)):
            break
        out.append(l)
    return "\n".join(out)


# ── [1] pcl2 切语言顶栏覆盖 ────────────────────────────────────────
retranslate = func_body("main_window.py", "retranslate_ui")
check("1 retranslate 不再用顶栏 key 覆盖 stack",
      "STACK_INDEX.get(self._pcl2_active_top" not in retranslate)
check("1 retranslate 仍调 _pcl2_select_top",
      "self._pcl2_select_top(self._pcl2_active_top)" in retranslate)
check("1 pcl2_apply_sub 仍负责切页",
      "self._switch_stack(idx)" in func_body("main_window.py", "_pcl2_apply_sub"))

# ── [2] mod_updater 备份失败不能删旧 ───────────────────────────────
_orig_download = net_api.download_file
with tempfile.TemporaryDirectory(prefix="ac5b_upd_") as td:
    old = os.path.join(td, "sodium.jar")
    new = os.path.join(td, "sodium-0.6.jar")
    with open(old, "wb") as f:
        f.write(b"PK\x03\x04old")
    inst = types_simple = type("Inst", (), {"mods_dir": td})()

    def _fake_download(url, path):
        with open(path, "wb") as f:
            f.write(b"PK\x03\x04new")
        return path

    net_api.download_file = _fake_download
    _orig_replace = os.replace

    def _fail_replace(src, dst):
        if dst.endswith(os.path.join(".updates_backup", "sodium.jar")):
            raise OSError("busy")
        return _orig_replace(src, dst)

    os.replace = _fail_replace
    try:
        ok = MU.update_mods(inst, [{
            "filename": "sodium.jar", "slug": "sodium", "title": "Sodium",
            "latest_version": "sodium-0.6", "url": "https://example.invalid/x",
            "project_id": "pid",
        }])
    finally:
        os.replace = _orig_replace
        net_api.download_file = _orig_download
    check("2 备份失败不计成功", ok == 0, str(ok))
    check("2 备份失败旧 jar 仍在", os.path.isfile(old))
    check("2 备份失败新 jar 被清（不留 duplicate）", not os.path.exists(new))

# 成功路径：备份成功 → 旧进 backup、新留在 mods、计 1
with tempfile.TemporaryDirectory(prefix="ac5b_updok_") as td:
    old = os.path.join(td, "sodium.jar")
    new = os.path.join(td, "sodium-0.6.jar")
    with open(old, "wb") as f:
        f.write(b"PK\x03\x04old")
    inst = type("Inst", (), {"mods_dir": td})()
    net_api.download_file = _fake_download
    try:
        ok = MU.update_mods(inst, [{
            "filename": "sodium.jar", "slug": "sodium", "title": "Sodium",
            "latest_version": "sodium-0.6", "url": "https://example.invalid/x",
            "project_id": "pid",
        }])
    finally:
        net_api.download_file = _orig_download
    check("2 备份成功计 1", ok == 1, str(ok))
    check("2 备份成功旧 jar 进 backup",
          os.path.isfile(os.path.join(td, ".updates_backup", "sodium.jar")))
    check("2 备份成功新 jar 留在 mods", os.path.isfile(new))

# ── [3] 模组启停用不覆盖已存在目标 ─────────────────────────────────
with tempfile.TemporaryDirectory(prefix="ac5b_toggle_") as td:
    disabled = os.path.join(td, "foo.jar.disabled")
    enabled = os.path.join(td, "foo.jar")
    with open(disabled, "wb") as f:
        f.write(b"disabled-copy")
    with open(enabled, "wb") as f:
        f.write(b"enabled-copy")
    err = ModListPanel._switch_mod_state(disabled, True)
    check("3 启用时目标已存在返回错误", bool(err), str(err))
    with open(enabled, "rb") as f:
        check("3 已启用的 jar 未被覆盖", f.read() == b"enabled-copy")
    check("3 disabled 文件仍在", os.path.isfile(disabled))

    os.remove(enabled)
    err = ModListPanel._switch_mod_state(disabled, True)
    check("3 目标不存在时启用成功", err == "", str(err))
    check("3 启用后文件名正确", os.path.isfile(enabled) and not os.path.isfile(disabled))
    err = ModListPanel._switch_mod_state(enabled, False)
    check("3 停用成功", err == "" and os.path.isfile(disabled), str(err))
    check("3 重复停用幂等", ModListPanel._switch_mod_state(disabled, False) == "")
    check("3 已启用重复启用幂等", ModListPanel._switch_mod_state(enabled, True) == "")

check("3 批量路径也用统一守卫（无裸 os.replace）",
      "os.replace" not in func_body("mod_list.py", "_batch_enable"))

# ── [4] 补库失败不记干净成功 ───────────────────────────────────────
launch_src = source("launch.py")
check("4 launch_instance 返回三元组",
      "return proc, (log_path if logf is not None else None), degraded" in launch_src)
check("4 外来客户端补不齐标 degraded",
      'degraded = "missing_libs"' in launch_src)
check("4 补库异常标 degraded（取消除外）",
      'degraded = "repair_failed"' in launch_src)
check("4 主窗 lambda 传第三位",
      "_res[2]" in func_body("main_window.py", "_on_launch_done") or
      "len(_res) > 2" in source("main_window.py"))
_done = func_body("main_window.py", "_on_launch_done")
check("4 degraded 记 degraded 而非 ok",
      '"degraded" if degraded else "ok"' in _done)
check("4 degraded 文案走新 i18n 键",
      "status.launched_degraded" in _done)

# 链路末端：last_session 能正确保存/读回 degraded + reason
with tempfile.TemporaryDirectory(prefix="ac5b_session_") as td:
    _orig_dir = last_session.get_data_dir
    last_session.get_data_dir = lambda: td
    try:
        last_session.record("iid-x", "degraded", "repair_failed")
        rec = last_session.load("iid-x")
        check("4 last_session 保存 degraded + reason",
              rec and rec.get("outcome") == "degraded"
              and rec.get("reason") == "repair_failed", str(rec))
        last_session.record("iid-y", "ok")
        check("4 正常启动仍记 ok",
              last_session.load("iid-y").get("outcome") == "ok")
    finally:
        last_session.get_data_dir = _orig_dir

# i18n 中英齐备
check("4 i18n 中英 launched_degraded 齐备",
      '"status.launched_degraded"' in source("i18n.py"))
check("3 i18n 中英 toggle_target_exists 齐备",
      source("i18n.py").count('"mods.toggle_target_exists"') >= 2)

print("\n%d PASS / %d FAIL" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
