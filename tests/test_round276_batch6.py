"""round-276 交互×竞品审查批 6 回归（F-019/025/026）。

判据独立于被测逻辑：
- F-019：设置分区项带 UserRole key；MainWindow._select_settings_section('java')
  真正选中 java 行（此前查 self._sec_list 恒 None）。
- F-025：_do_clear_cache 仅累加真实删除成功的字节，锁住/删失败的文件不计入；
  _clear_cache 通过 Worker 异步执行（不阻塞主线程）。
- F-026：SavesDialog 设 WA_DeleteOnClose 且页头有「关闭」文字按钮。
"""
from __future__ import annotations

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
from PySide6.QtWidgets import QApplication, QMainWindow, QPushButton  # noqa: E402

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
    from src import settings_dialog as sd
    from src import saves_dialog as saves_mod
    from src.main_window import MainWindow
    from src.i18n import t
    from src.theme import apply_qss, set_accent_color

    set_accent_color("#7C3AED")
    apply_qss()
    orig_cfg = sd.CONFIG_FILE
    tmp = tempfile.mkdtemp(prefix="ac_r276_")
    sd.CONFIG_FILE = os.path.join(tmp, "cfg.json")
    try:
        # ── F-019 定位 Java 分区 ────────────────────────────────────────
        print("[F-019] 设置分区 UserRole 与 Java 直达")
        sp = sd.SettingsPage()
        keys = [sp._sec_list.item(i).data(Qt.UserRole)
                for i in range(sp._sec_list.count())]
        check("全部 9 个分区均有 UserRole key",
              len(keys) == 9 and all(keys), str(keys))
        check("Java 分区 key 存在", "java" in keys, str(keys))
        mw = MainWindow.__new__(MainWindow)
        QMainWindow.__init__(mw)
        mw._open_settings = lambda: None
        mw.settings_page = sp
        mw._select_settings_section("java")
        check("定位 Java 分区选中 java 行",
              sp._sec_list.currentItem().data(Qt.UserRole) == "java",
              str(sp._sec_list.currentItem().data(Qt.UserRole)))
        print()

        # ── F-025 清缓存真实字节 ────────────────────────────────────────
        print("[F-025] 清缓存只计真实删除字节 + Worker 异步")
        cache = os.path.join(tmp, "data", "cache")
        icons = os.path.join(cache, "icons")
        os.makedirs(icons)
        with open(os.path.join(cache, "ok.bin"), "wb") as f:
            f.write(b"x" * 1024)
        with open(os.path.join(icons, "icon.bin"), "wb") as f:
            f.write(b"y" * 512)
        locked = os.path.join(cache, "locked.bin")
        with open(locked, "wb") as f:
            f.write(b"z" * 2048)
        orig_remove = os.remove

        def flaky_remove(path):
            if os.path.basename(path) == "locked.bin":
                raise PermissionError("simulated locked file")
            return orig_remove(path)

        os.remove = flaky_remove
        try:
            freed = sd._do_clear_cache(os.path.join(tmp, "data"))
        finally:
            os.remove = orig_remove
        check("只累加真实删除字节（1024 + 512 = 1536）",
              freed == 1536, freed)
        check("删失败的文件仍在磁盘", os.path.isfile(locked))
        import inspect
        src = inspect.getsource(sd.SettingsPage._clear_cache)
        check("_clear_cache 走 Worker 异步", "Worker(_do_clear_cache" in src)
        check("_clear_cache 防重入", "_clearing_cache" in src)
        orig_remove(locked)
        print()

        # ── F-026 SavesDialog 关闭即销毁 + 关闭按钮 ────────────────────
        print("[F-026] SavesDialog 销毁与关闭按钮")
        src = inspect.getsource(saves_mod.SavesDialog.__init__)
        check("设置 WA_DeleteOnClose", "WA_DeleteOnClose" in src)
        inst = types.SimpleNamespace(id="inst-1", name="Test", game_dir=tmp, mc_dir=tmp)
        dlg = saves_mod.SavesDialog(inst)
        close_btns = [b for b in dlg.findChildren(QPushButton)
                      if b.text() == t("common.close")]
        check("页头有「关闭」文字按钮", len(close_btns) == 1, len(close_btns))
        dlg.close()
        print()

        print("round-276: PASS %d / FAIL %d %s" % (PASS, FAIL, "全部通过" if not FAIL else ""))
        sys.stdout.flush()
        os._exit(1 if FAIL else 0)
    finally:
        sd.CONFIG_FILE = orig_cfg
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
