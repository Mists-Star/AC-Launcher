"""round-271 交互×竞品审查第二阶段批 2 回归（F-014/021/024/029）。

判据独立于被测逻辑：
- F-029 P0：HealthPanel 第一参数必须是实例对象（不是 InstancesPage），点「补装」
  能建出 LaunchProgressDialog 并启动 install_instance；暂停/继续/重试/取消四个
  信号真接线且状态收敛，失败保留对话框走 mark_failed 不再弹裸 QMessageBox。
- F-014/F-021：首页补装类项走 HealthPanel._run_install（不调 apply_fix 假装修好），
  点非当前实例的修复/查看不改默认实例。
- F-024：诊断按实例实际 Java 与 version json 缺加载器/缺库判，不再取系统最大 Java
  和「任意版本 jar 存在」就报假绿。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS", name)
    else:
        FAIL += 1
        print("  FAIL", name, detail)


def drain(ms=400):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


class FakeInst:
    def __init__(self, mc_dir="", version_id="1.20.1", game_version="1.20.1",
                 loader="vanilla", java_path="", name="Test"):
        self.id = "inst-test"
        self.name = name
        self.mc_dir = mc_dir
        self.version_id = version_id
        self.game_version = game_version
        self.loader = loader
        self.java_path = java_path
        self.java_force = False
        self.external = False


def test_f029_health_panel():
    print("[F-029] 页内体检补装 P0 崩溃与四信号接线")
    from src import mod_check_dialog as mcd
    from src.core import install as install_mod
    from src.launch_dialog import LaunchProgressDialog

    orig_install = install_mod.install_instance
    calls = []
    gate = threading.Event()

    def slow_install(inst, *a, **kw):
        calls.append(inst)
        cb = kw.get("callback") or {}
        cancel = cb.get("cancel") or (lambda: False)
        for _ in range(200):
            if cancel() or getattr(threading.current_thread(), "isInterruptionRequested", lambda: False)():
                raise RuntimeError("cancelled by test")
            time.sleep(0.02)
        return "done"

    install_mod.install_instance = slow_install
    try:
        inst = FakeInst(name="Survival")
        panel = mcd.HealthPanel(inst, {"findings": [], "critical": 0})
        panel._note = lambda *a, **k: None  # 避免离屏 toast 退化为模态
        check("HealthPanel.inst 是真实例而非宿主页面", panel.inst is inst,
              type(panel.inst).__name__)

        panel._run_install()
        drain(150)  # 等 Worker 线程真正进入 install_instance
        dlg = getattr(panel, "_install_dlg", None)
        check("补装建出 LaunchProgressDialog", isinstance(dlg, LaunchProgressDialog),
              repr(dlg))
        check("补装调用 install_instance（传入真实例）", calls and calls[0] is inst,
              str(calls))
        if dlg is None:
            return

        # 暂停 → 等旧 worker 退出 → 对话框进入 paused
        dlg.pause_requested.emit()
        drain(700)
        check("暂停信号生效（dlg._paused）", bool(dlg._paused))
        check("暂停后 _installing 复位", not panel._installing)

        # 继续 → 复用同一个 dlg，重新起 worker
        before = len(calls)
        dlg.resume_requested.emit()
        drain(200)
        check("继续信号重启 worker", len(calls) > before,
              "%d -> %d" % (before, len(calls)))
        check("继续不新建对话框", panel._install_dlg is dlg)
        check("继续后回到运行中", panel._installing and not dlg._paused)

        # 失败 → 保留对话框 mark_failed + 重试按钮出现
        panel._on_install_error("stubbed network error")
        check("失败保留对话框且 _failed=True", bool(dlg._failed))
        check("失败显示重试按钮", dlg.retry_btn.isVisible())
        check("失败文案含错误详情", "stubbed network error" in dlg.status_lbl.text(),
              dlg.status_lbl.text())

        # 重试 → 复用 dlg 再起 worker
        before = len(calls)
        dlg.retry_requested.emit()
        drain(200)
        check("重试信号重启 worker", len(calls) > before,
              "%d -> %d" % (before, len(calls)))

        # 取消 → 协作中断后进度框给终态
        dlg.cancel_requested.emit()
        drain(700)
        check("取消后 _installing 复位", not panel._installing)
        check("取消后对话框标记已取消", dlg._finished, str(dlg.status_lbl.text()))
        try:
            dlg.close()
        except RuntimeError:
            pass
    finally:
        install_mod.install_instance = orig_install
        gate.set()


def test_f014_f021_home_install():
    print("[F-014/F-021] 首页补装走真补装 + 不偷改默认实例")
    from src.main_window import HomePage
    from src.core import instance_health
    from src.mod_check_dialog import HealthPanel

    inst = FakeInst(name="External")
    page = HomePage.__new__(HomePage)
    page.inst_mgr = types.SimpleNamespace(get=lambda iid: inst)
    page._current_instance = FakeInst(name="Default")
    page._open_instances = lambda: None
    page._refresh = lambda: None
    page.set_current_instance = lambda iid: setattr(page, "_forced_iid", iid)
    page.get_current_instance = lambda: page._current_instance

    item = types.SimpleNamespace(
        instance_id="ext-1", action="fix",
        fix={"action": "install_loader", "mode": "install", "label": "health.fixlabel.loader_missing"})

    # 首页点修复不得改默认实例
    page._on_attention_action(item)
    check("点非当前实例修复不改默认实例", not hasattr(page, "_forced_iid"))

    # 假主窗 + 假实例页，验证 install 描述符不打 apply_fix 而是走 HealthPanel._run_install
    orig_apply = instance_health.apply_fix
    applied = []
    instance_health.apply_fix = lambda *a, **k: applied.append(1) or False
    started = []
    fake_health = HealthPanel(inst, {"findings": [], "critical": 0})
    fake_health._run_install = lambda: started.append(1)
    fake_ip = types.SimpleNamespace(
        _select=lambda iid: None,
        _health_check=lambda i: None,
        _body_stack=types.SimpleNamespace(currentWidget=lambda: fake_health),
    )
    fake_win = types.SimpleNamespace(instances_page=fake_ip)
    orig_window = HomePage.window
    HomePage.window = lambda self: fake_win
    try:
        page._apply_home_fix(item)
        check("首页补装走 HealthPanel._run_install", len(started) == 1, str(started))
        check("首页补装不走 apply_fix 假修", not applied, str(applied))
    finally:
        HomePage.window = orig_window
        instance_health.apply_fix = orig_apply


def test_f024_diagnostics():
    print("[F-024] 诊断按实例实际 Java 与版本库判")
    import src.diagnostics as diag
    from src.core import java as java_mod
    from src.instances import manager as im

    orig_current = im().current
    orig_plan = java_mod.java_plan
    orig_check_install = diag.instance_health._check_install if hasattr(diag, "instance_health") else None
    try:
        inst = FakeInst(name="Survival")
        im().current = lambda: inst
        # Java 26 配 1.20.1（需要 Java 17）→ 必须 WARN，不得假绿
        java_mod.java_plan = lambda i, cfg=None: {
            "need": 17, "major": 26, "path": "C:/java26/bin/java.exe",
            "compatible": False, "forced": False,
        }
        r = diag._check_java()
        check("Java 26 跑 1.20.1 报 WARN", r.status == diag.STATUS_WARN,
              "%s %s" % (r.status, r.detail))
        check("WARN 文案说明需要版本", "17" in r.detail and "26" in r.detail, r.detail)

        # 兼容 Java → OK
        java_mod.java_plan = lambda i, cfg=None: {
            "need": 17, "major": 17, "path": "C:/java17/bin/java.exe",
            "compatible": True, "forced": False,
        }
        r = diag._check_java()
        check("匹配 Java 报 OK", r.status == diag.STATUS_OK, r.status)

        # 缺加载器 / 缺库 → gamefiles WARN
        from src.core import instance_health as ih
        orig_ci = ih._check_install
        ih._check_install = lambda i: [types.SimpleNamespace(
            severity=ih.SEV_CRITICAL, kind="loader_missing")]
        # diagnostics 里 import 的 instance_health 模块对象与 ih 同源，打桩生效
        try:
            r = diag._check_gamefiles()
            check("缺加载器版本 json 报 WARN", r.status == diag.STATUS_WARN,
                  "%s %s" % (r.status, r.detail))
            check("缺加载器可修复", r.repairable)
        finally:
            ih._check_install = orig_ci

        # 真造一个 version json（含 library 路径）→ 缺 jar 报 WARN，补齐报 OK
        tmp = tempfile.mkdtemp()
        try:
            mc = os.path.join(tmp, "mc")
            vid = "1.20.1-fabric"
            vdir = os.path.join(mc, "versions", vid)
            os.makedirs(vdir)
            os.makedirs(os.path.join(mc, "libraries", "com", "example"))
            with open(os.path.join(vdir, vid + ".json"), "w", encoding="utf-8") as f:
                json.dump({
                    "id": vid, "jar": vid,
                    "libraries": [
                        {"name": "com.example:lib:1.0",
                         "downloads": {"artifact": {"path": "com/example/lib-1.0.jar"}}}
                    ],
                }, f)
            inst2 = FakeInst(mc_dir=mc, version_id=vid, game_version="1.20.1")
            im().current = lambda: inst2
            ih._check_install = lambda i: []
            r = diag._check_gamefiles()
            check("缺版本 jar / 库文件报 WARN", r.status == diag.STATUS_WARN,
                  "%s %s" % (r.status, r.detail))
            open(os.path.join(vdir, vid + ".jar"), "wb").close()
            open(os.path.join(mc, "libraries", "com", "example", "lib-1.0.jar"), "wb").close()
            r = diag._check_gamefiles()
            check("jar 与库齐全报 OK", r.status == diag.STATUS_OK,
                  "%s %s" % (r.status, r.detail))
        finally:
            ih._check_install = orig_ci if 'orig_ci' in locals() else ih._check_install
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
    finally:
        im().current = orig_current
        java_mod.java_plan = orig_plan


def main():
    test_f029_health_panel()
    print()
    test_f014_f021_home_install()
    print()
    test_f024_diagnostics()
    print()
    print("round-271: PASS %d / FAIL %d %s" % (PASS, FAIL, "全部通过" if not FAIL else ""))
    sys.stdout.flush()
    os._exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
