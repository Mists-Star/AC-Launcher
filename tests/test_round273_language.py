"""round-273 交互×竞品审查批 4 回归（F-008 / F-032）。

判据独立于被测逻辑：
- F-032：system_language 返回有效语言码；apply_qt_translation 在 zh/en 之间
  动态装卸 translator 并同步 QLocale；启动入口不再写死 zh_CN；pick_files 不再
  强制非原生 QFileDialog（跟随 Windows 系统区域）。
- F-008：真实 StorePage / InstancesPage 切语言后按钮文本随之改变；主窗重译
  覆盖状态栏任务按钮、顶栏主题按钮、百宝箱文本。
"""
from __future__ import annotations

import inspect
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QLocale  # noqa: E402
from PySide6.QtWidgets import QApplication, QRadioButton  # noqa: E402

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
    from src import i18n
    from src import settings_dialog as sd
    from src import win_rounded
    from src.main_window import MainWindow
    from src.pages_browse import StorePage
    from src.pages_instances import InstancesPage
    from src.theme import apply_qss, set_accent_color
    set_accent_color("#7C3AED")  # 初始化 COLORS['text_on_accent'] 等主题派生色
    apply_qss()

    orig_cfg = sd.CONFIG_FILE
    tmp = tempfile.mkdtemp(prefix="ac_r273_")
    sd.CONFIG_FILE = os.path.join(tmp, "launcher_config.json")
    i18n.set_language("zh-CN")
    try:
        # ── F-032 系统语言与 Qt 翻译 ────────────────────────────────────
        print("[F-032] 默认语言跟随系统区域 + Qt 翻译动态切换")
        sys_lang = i18n.system_language()
        check("system_language 返回受支持语言码", sys_lang in ("zh-CN", "en-US"), sys_lang)
        check("当前系统 UI 语言判为 zh-CN", sys_lang == "zh-CN", sys_lang)

        check("中文态加载 qt_zh_CN", i18n.apply_qt_translation(app, "zh-CN") is True)
        check("中文态默认 locale=zh_CN", QLocale().name() == "zh_CN", QLocale().name())
        check("英文态卸载中文 translator", i18n.apply_qt_translation(app, "en-US") is False)
        check("英文态无残留 translator", i18n._QT_TRANSLATOR is None)
        check("英文态默认 locale=en_US", QLocale().name() == "en_US", QLocale().name())
        check("切回中文重新加载", i18n.apply_qt_translation(app, "zh-CN") is True)

        main_src = open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()
        check("启动入口不再写死 QLocale('zh_CN')", 'QLocale("zh_CN")' not in main_src)
        check("启动入口调用 system_language()", "system_language()" in main_src)
        check("启动入口调用 set_language(_app_lang)", "set_language(_app_lang)" in main_src)

        pick_src = inspect.getsource(win_rounded.pick_files)
        check("pick_files 不再强制 DontUseNativeDialog",
              "DontUseNativeDialog" not in pick_src)
        check("pick_folder 仍走原生对话框",
              "DontUseNativeDialog" not in inspect.getsource(win_rounded.pick_folder))
        print()

        # ── 切语言联动 Qt 翻译 ──────────────────────────────────────────
        print("[F-032] 设置页切语言联动 Qt 翻译")
        sp = sd.SettingsPage()
        en_btn = next((b for b in sp.findChildren(QRadioButton)
                       if getattr(b, "lang_code", "") == "en-US"), None)
        check("设置页有 en-US 选项", en_btn is not None)
        if en_btn is not None:
            en_btn.setChecked(True)
            check("切英文后 i18n 语言为 en-US", i18n.get_language() == "en-US")
            check("切英文后 Qt translator 已卸载", i18n._QT_TRANSLATOR is None)
            check("切英文后磁盘 language=en-US",
                  sd.load_config().get("language") == "en-US")
            zh_btn = next((b for b in sp.findChildren(QRadioButton)
                           if getattr(b, "lang_code", "") == "zh-CN"), None)
            if zh_btn is not None:
                zh_btn.setChecked(True)
                check("切回中文后 Qt translator 恢复", i18n._QT_TRANSLATOR is not None)
        print()

        # ── F-008 控件级重译 ────────────────────────────────────────────
        print("[F-008] 状态栏/顶栏/百宝箱/商店/实例按钮重译")
        mw_src = inspect.getsource(MainWindow.retranslate_ui)
        for token in ('_tasks_btn.setText(t("tasks.open"))',
                      "_refresh_theme_toggle()",
                      "for _w, _key in getattr(self, \"_tb_texts\", [])"):
            check("MainWindow.retranslate_ui 覆盖 " + token.split("(")[0], token in mw_src)

        store = StorePage(lambda: [], lambda: None)
        store._search_timer.start = lambda: None  # 不触发真实网络
        i18n.set_language("zh-CN")
        store.retranslate_ui()
        zh_ver = store._ver_btn.text()
        zh_task = store._tasks_btn.text()
        i18n.set_language("en-US")
        store.retranslate_ui()
        check("商店「版本库」按钮随语言更新",
              zh_ver == i18n.t("nav.versions") or zh_ver != store._ver_btn.text(),
              "%s -> %s" % (zh_ver, store._ver_btn.text()))
        check("商店「任务」按钮随语言更新",
              zh_task != store._tasks_btn.text(),
              "%s -> %s" % (zh_task, store._tasks_btn.text()))
        check("商店按钮英文无 CJK",
              not any("\u4e00" <= c <= "\u9fff" for c in store._ver_btn.text() + store._tasks_btn.text()),
              store._ver_btn.text() + " / " + store._tasks_btn.text())

        ip = InstancesPage()
        ip._refresh = lambda **kw: None  # 不读真实实例目录
        i18n.set_language("zh-CN")
        ip.retranslate_ui()
        zh_trash = ip.trash_btn.text()
        i18n.set_language("en-US")
        ip.retranslate_ui()
        check("实例「回收站」按钮随语言更新",
              zh_trash != ip.trash_btn.text(),
              "%s -> %s" % (zh_trash, ip.trash_btn.text()))
        check("实例回收站英文无 CJK",
              not any("\u4e00" <= c <= "\u9fff" for c in ip.trash_btn.text()),
              ip.trash_btn.text())
        i18n.set_language("zh-CN")
        print()

        print("round-273: PASS %d / FAIL %d %s" % (PASS, FAIL, "全部通过" if not FAIL else ""))
        sys.stdout.flush()
        os._exit(1 if FAIL else 0)
    finally:
        sd.CONFIG_FILE = orig_cfg
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
