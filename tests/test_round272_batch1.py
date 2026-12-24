"""round-272 交互×竞品审查第二阶段批 1 回归（F-007/016/017/018/030/031）。

判据独立于被测逻辑：
- F-016：设置页 dirty 时点「取消」，侧栏紫底/currentRow/_last_page_row 一起回滚、
  内容仍留设置页，再点目标页能正常触发（不锁死）；ask_save_dialog 默认键为「取消」。
- F-017：放弃更改后控件回写磁盘值，is_dirty() 归零，不反复弹窗。
- F-018：底部按钮文案与弹窗「取消」消歧，保存并关闭发 close_requested。
- F-030：closeEvent 只读盘合并几何两键，不覆盖磁盘其他字段；活跃任务确认早于托盘拦截。
- F-007：切语言即时增量落盘 language 键，不动草稿其他字段。
- F-031：retranslate_ui 调 settings_page（不是不存在的 settings_dialog）。
"""
from __future__ import annotations

import inspect
import os
import shutil
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtGui import QCloseEvent  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QListWidget, QMainWindow, QStackedWidget, QRadioButton,
)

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


def main():
    global PASS, FAIL
    tmp = tempfile.mkdtemp(prefix="ac_r272_")
    from src import settings_dialog as sd
    from src import win_rounded
    from src.main_window import MainWindow
    from src.i18n import set_language, t

    orig_cfg = sd.CONFIG_FILE
    sd.CONFIG_FILE = os.path.join(tmp, "launcher_config.json")
    set_language("zh-CN")
    try:
        # ── F-016 导航回滚 ──────────────────────────────────────────────
        print("[F-016] 未保存取消 → 导航回滚与默认安全键")
        sp = sd.SettingsPage()
        sp._window = None
        win = MainWindow.__new__(MainWindow)
        QMainWindow.__init__(win)
        win.cfg = sd.load_config()
        win.nav = QListWidget()
        for key in ("home", "instances", "settings"):
            win.nav.addItem(key)
        win._nav_row_map = {0: "home", 1: "instances", 2: "settings"}
        win.stack = QStackedWidget()
        win.stack.addWidget(QListWidget())   # 0 home
        win.stack.addWidget(QListWidget())   # 1 instances
        win.stack.addWidget(sp)              # 2 settings
        win.stack.setCurrentIndex(2)
        win.settings_page = sp
        win._ensure_page = lambda idx: None
        win.home = types.SimpleNamespace(_refresh=lambda: None)
        win._maybe_save_settings = lambda: False  # 模拟三选一点「取消」
        win._last_page_row = 2
        win.nav.blockSignals(True)
        win.nav.setCurrentRow(2)
        win.nav.blockSignals(False)

        win._on_nav(0)
        check("取消后 stack 留在设置页", win.stack.currentIndex() == 2,
              str(win.stack.currentIndex()))
        check("取消后侧栏紫底回滚到设置页行", win.nav.currentRow() == 2,
              str(win.nav.currentRow()))
        check("取消后 _last_page_row 回滚", win._last_page_row == 2,
              str(win._last_page_row))
        win._maybe_save_settings = lambda: True
        win._on_nav(0)
        check("再点同一目标页不再锁死", win.stack.currentIndex() == 0,
              str(win.stack.currentIndex()))

        captured = {}

        def fake_ask(parent, title, text, buttons, detail="", icon="warning"):
            captured["buttons"] = buttons
            captured["detail"] = detail
            return buttons[0]  # 模拟回车/Esc 落默认键

        orig_ask = win_rounded.ask
        win_rounded.ask = fake_ask
        try:
            ans = sp.ask_save_dialog()
            check("未保存弹窗默认安全键 = 取消", ans == "cancel", ans)
            check("未保存弹窗首按钮是取消",
                  bool(captured.get("buttons")) and captured["buttons"][0] == t("common.cancel"),
                  str(captured.get("buttons")))
        finally:
            win_rounded.ask = orig_ask
        print()

        # ── F-017 放弃更改回写控件 ──────────────────────────────────────
        print("[F-017] 放弃更改后控件回写磁盘值")
        sp2 = sd.SettingsPage()
        tray_sec = -1
        for _i in range(len(sp2._sec_builders)):
            sp2._show_section(_i)
            if hasattr(sp2, "tray_chk") and sp2.tray_chk is not None:
                tray_sec = _i
                break
        check("构建出 tray_chk 控件", tray_sec >= 0)
        disk = sd.load_config()
        check("磁盘初始 tray_minimize 为 False", not disk.get("tray_minimize", False))
        sp2.tray_chk.setChecked(True)
        check("勾选后 is_dirty=True", sp2.is_dirty())
        sp2.discard_changes()
        check("放弃后 is_dirty=False", not sp2.is_dirty())
        sp2._show_section(tray_sec)  # reload 后分区重建，重新展开核对控件值
        check("放弃后控件回写磁盘值",
              sp2.tray_chk is not None
              and sp2.tray_chk.isChecked() == bool(sd.load_config().get("tray_minimize", False))
              and not sp2.is_dirty())
        print()

        # ── F-018 底部按钮消歧与保存并关闭 ──────────────────────────────
        print("[F-018] 底部按钮文案与落点")
        from PySide6.QtWidgets import QPushButton
        texts = [b.text() for b in sp2.findChildren(QPushButton)]
        check("底部有「放弃更改」按钮", t("settings.footer_discard") in texts, str(texts[-4:]))
        check("底部有「保存并关闭」按钮", t("settings.footer_save") in texts, str(texts[-4:]))
        saved_calls = []
        closed = []
        sp2._save = lambda: saved_calls.append(1)
        sp2.close_requested.connect(lambda: closed.append(1))
        sp2._save_and_close()
        check("保存并关闭先保存再发关闭信号",
              len(saved_calls) == 1 and len(closed) == 1,
              str((saved_calls, closed)))
        print()

        # ── F-030 closeEvent 增量写与任务确认顺序 ───────────────────────
        print("[F-030] 关窗只合并几何 + 任务确认先于托盘")
        disk_before = sd.load_config()
        disk_before["probe_disk_marker"] = "disk_new"
        sd.save_config(disk_before)
        mw = MainWindow.__new__(MainWindow)
        QMainWindow.__init__(mw)
        mw.cfg = {"tray_minimize": True, "probe_disk_marker": "stale_mem"}
        mw._tray = object()
        mw._tray_notify_hide = lambda: None
        mw._has_active_tasks = lambda: False
        ev = QCloseEvent()
        mw.closeEvent(ev)
        disk_after = sd.load_config()
        check("磁盘新字段未被旧内存快照冲掉",
              disk_after.get("probe_disk_marker") == "disk_new",
              str(disk_after.get("probe_disk_marker")))
        check("几何两键仍被写入", "win_geometry" in disk_after and "win_maximized" in disk_after)

        hidden = []
        mw.hide = lambda: hidden.append(1)
        mw._has_active_tasks = lambda: True
        mw._confirm_quit_with_tasks = lambda: False
        ev2 = QCloseEvent()
        mw.closeEvent(ev2)
        check("活跃任务确认早于托盘拦截（窗口未被 hide）",
              not ev2.isAccepted() and not hidden, str(hidden))
        print()

        # ── F-007 语言切换即时落盘 ──────────────────────────────────────
        print("[F-007] 语言切换即时增量落盘")
        sp3 = sd.SettingsPage()
        en_btn = None
        for rb in sp3.findChildren(QRadioButton):
            if getattr(rb, "lang_code", "") == "en-US":
                en_btn = rb
                break
        check("设置页有 en-US 语言选项", en_btn is not None)
        if en_btn is not None:
            en_btn.setChecked(True)
            check("切换后磁盘 language=en-US",
                  sd.load_config().get("language") == "en-US",
                  str(sd.load_config().get("language")))
            set_language("zh-CN")
        print()

        # ── F-031 retranslate_ui 属性名 ────────────────────────────────
        print("[F-031] retranslate_ui 属性名")
        src = inspect.getsource(MainWindow.retranslate_ui)
        check("重译调用 settings_page.retranslate_ui",
              "settings_page.retranslate_ui()" in src)
        check("重译不再引用不存在的 settings_dialog",
              "self.settings_dialog" not in src)
        print()

        print("round-272: PASS %d / FAIL %d %s" % (PASS, FAIL, "全部通过" if not FAIL else ""))
        sys.stdout.flush()
        os._exit(1 if FAIL else 0)
    finally:
        sd.CONFIG_FILE = orig_cfg
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
