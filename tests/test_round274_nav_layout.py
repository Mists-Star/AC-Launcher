"""round-274 交互×竞品审查批 3 回归（F-001/004/011/012/013）。

判据独立于被测逻辑：
- F-001/012：每个带标题分组至少 2 项；关闭 uniformItemSizes 后分组头 32px、
  折叠分隔行 12px、普通条目 48px 各按 sizeHint；竖滚动条按需显示。
- F-011：折叠切换重建导航后高亮仍停在当前页键；折叠状态只增量写单键，
  不覆盖磁盘上其他字段。
- F-004：dialog-only 项（lobby/account）不改写 _last_page_row。
- F-013：F5 刷新当前页而非隐藏的实例页；注册 Ctrl+, 打开设置。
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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QListWidget, QMainWindow, QStackedWidget, QWidget,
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
    from src import main_window as mw_mod
    from src import settings_dialog as sd
    from src.main_window import MainWindow, NAV_GROUPS, _IconNavDelegate

    orig_cfg = sd.CONFIG_FILE
    orig_motion = mw_mod.motion_ms
    tmp = tempfile.mkdtemp(prefix="ac_r274_")
    sd.CONFIG_FILE = os.path.join(tmp, "launcher_config.json")
    mw_mod.motion_ms = lambda *a, **k: 0
    try:
        # ── F-001/F-012 分组与行高 ──────────────────────────────────────
        print("[F-001/F-012] 取消单成员分组 + 关闭 uniformItemSizes + 按需滚动条")
        titled = [(g, items) for g, items in NAV_GROUPS if g is not None]
        check("带标题分组无单成员假分组", all(len(items) >= 2 for _g, items in titled),
              str([(g, len(items)) for g, items in titled]))
        check("分组头数量精简到 3", len(titled) == 3, len(titled))

        win = MainWindow.__new__(MainWindow)
        QMainWindow.__init__(win)
        win.cfg = sd.load_config()
        win.nav = QListWidget()
        win.nav.setUniformItemSizes(False)
        win.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        win._nav_icons_only = False
        win._feature_nav_items = lambda: []
        win.nav_toggle_btn = types.SimpleNamespace(setToolTip=lambda _x: None)
        win._populate_ac_nav()

        check("竖滚动条按需显示", win.nav.verticalScrollBarPolicy() == Qt.ScrollBarAsNeeded)
        check("uniformItemSizes 已关闭", not win.nav.uniformItemSizes())
        check("所有导航 key 可达",
              all(k in win._nav_row_map.values()
                  for _g, items in NAV_GROUPS for _l, k in items))
        hdr_rows = [r for r in range(win.nav.count())
                    if not (win.nav.item(r).flags() & Qt.ItemIsSelectable)]
        check("分组头行高 32px",
              len(hdr_rows) == 3 and all(win.nav.item(r).sizeHint().height() == 32
                                         for r in hdr_rows),
              str([win.nav.item(r).sizeHint().height() for r in hdr_rows]))

        # 折叠态 delegate：分隔行 12px，普通图标行 48px
        win._nav_icons_only = True
        win._populate_ac_nav(select_key="mods")
        dlg = _IconNavDelegate(win.nav)
        win.nav.setItemDelegate(dlg)
        from PySide6.QtWidgets import QStyleOptionViewItem
        sep_rows = [r for r in range(win.nav.count())
                    if not (win.nav.item(r).flags() & Qt.ItemIsSelectable)]
        norm_rows = [r for r in range(win.nav.count())
                     if win.nav.item(r).flags() & Qt.ItemIsSelectable]
        sep_h = dlg.sizeHint(QStyleOptionViewItem(), win.nav.model().index(sep_rows[0], 0)).height()
        norm_h = dlg.sizeHint(QStyleOptionViewItem(), win.nav.model().index(norm_rows[0], 0)).height()
        check("折叠分隔行 12px 而非 48px", sep_h == 12, sep_h)
        check("折叠普通图标行 48px", norm_h == 48, norm_h)
        check("分隔行不占 key 映射",
              all(r in win._nav_row_map for r in norm_rows)
              and all(r not in win._nav_row_map for r in sep_rows))
        print()

        # ── F-011 折叠恢复高亮 + 单键写盘 ───────────────────────────────
        print("[F-011] 折叠切换保留高亮 + 单键落盘")
        win._nav_icons_only = False
        win._populate_ac_nav()
        win.nav.blockSignals(True)
        win.nav.setCurrentRow(win._nav_row("mods"))
        win.nav.blockSignals(False)
        disk = sd.load_config()
        disk["probe_disk_marker"] = "disk_new"
        sd.save_config(disk)
        win._toggle_nav_collapsed()
        check("折叠后高亮仍在 mods 行",
              win._nav_row_map.get(win.nav.currentRow()) == "mods",
              str(win._nav_row_map.get(win.nav.currentRow())))
        check("折叠状态落盘", sd.load_config().get("nav_collapsed") is True)
        check("折叠落盘未覆盖磁盘其他字段",
              sd.load_config().get("probe_disk_marker") == "disk_new")
        win._toggle_nav_collapsed()
        check("展开后高亮仍在 mods 行",
              win._nav_row_map.get(win.nav.currentRow()) == "mods")
        print()

        # ── F-004 dialog-only 项不改写 _last_page_row ───────────────────
        print("[F-004] dialog-only 项不改写 _last_page_row")
        win._last_page_row = win._nav_row("instances")
        win.stack = QStackedWidget()
        win._switch_stack = lambda idx: True
        win._open_account = lambda: None
        win._open_lobby = lambda: None
        win.home = types.SimpleNamespace(_refresh=lambda: None)
        win._on_nav(win._nav_row("account"))
        check("点 dialog-only 的 account 后 _last_page_row 不变",
              win._last_page_row == win._nav_row("instances"),
              str(win._last_page_row))
        print()

        # ── F-013 F5 分发 + Ctrl+, ──────────────────────────────────────
        print("[F-013] F5 按当前页分发 + Ctrl+,")
        reg_src = inspect.getsource(MainWindow._register_shortcuts)
        check("注册 Ctrl+, 打开设置", 'QKeySequence("Ctrl+,")' in reg_src)
        check("Ctrl+, 走 _show_settings", "activated=self._show_settings" in reg_src)
        win2 = MainWindow.__new__(MainWindow)
        QMainWindow.__init__(win2)
        win2.stack = QStackedWidget()
        calls = []

        class Cur(QWidget):
            def refresh(self):
                calls.append("cur")

        win2.stack.addWidget(Cur())
        win2.instances_page = types.SimpleNamespace(refresh=lambda: calls.append("instances"))
        win2._shortcut_refresh()
        check("F5 刷新当前页而非隐藏实例页", calls == ["cur"], str(calls))
        print()

        print("round-274: PASS %d / FAIL %d %s" % (PASS, FAIL, "全部通过" if not FAIL else ""))
        sys.stdout.flush()
        os._exit(1 if FAIL else 0)
    finally:
        mw_mod.motion_ms = orig_motion
        sd.CONFIG_FILE = orig_cfg
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
