"""round-275 交互×竞品审查批 5 回归（F-002/005/006/009/020）。

判据独立于被测逻辑：
- F-002：store.meta 模板与 format_count 传参匹配，无 {downloads:,} 占位泄漏。
- F-005：confirm/info/warn 按钮显示走 t() 且返回规范键；confirm 不用紫色 accent。
- F-006：外部实例删除确认明示「仅删启动器记录」，本地实例仍提示删目录。
- F-009：分页首页按钮文案改「第一页」，不再与侧栏首页歧义。
- F-020：text_input 回车=确定（不是取消），取消按钮关闭 autoDefault。
"""
from __future__ import annotations

import inspect
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton  # noqa: E402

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


def has_cjk(s: str) -> bool:
    return any("\u4e00" <= c <= "\u9fff" for c in (s or ""))


def main():
    global PASS, FAIL
    from src import i18n
    from src import win_rounded as wr
    from src.pages_instances import InstancesPage

    i18n.set_language("zh-CN")
    orig_exec = QDialog.exec
    captured = {}

    def fake_exec(self):
        captured["buttons"] = [(b.text(), b.property("cls"), b.isDefault(),
                                b.autoDefault())
                               for b in self.findChildren(QPushButton)]
        captured["edits"] = self.findChildren(QLineEdit)
        if "pick_btn" in captured:
            captured["pick_btn"](self)
        return captured.get("exec_return", self.result() or 1)

    QDialog.exec = fake_exec
    try:
        # ── F-002 占位泄漏 ──────────────────────────────────────────────
        print("[F-002] 资源中心卡片下载数占位")
        check("中文模板不含 {downloads:,}",
              "{downloads:,}" not in i18n._STRINGS["zh-CN"]["store.meta"])
        check("英文模板不含 {downloads:,}",
              "{downloads:,}" not in i18n._STRINGS["en-US"]["store.meta"])
        meta = i18n.t("store.meta", downloads="1,234", author="Foo")
        check("格式化结果完整替换占位", "1,234" in meta and "Foo" in meta
              and "{" not in meta, meta)
        print()

        # ── F-005 弹窗按钮本地化 ────────────────────────────────────────
        print("[F-005] confirm/info/warn 按钮本地化")
        captured.clear()
        captured["pick_btn"] = lambda dlg: next(
            b for b in dlg.findChildren(QPushButton)
            if b.text() == i18n.t("common.no")).click()
        ans = wr.confirm(None, "标题", "内容")
        labels = [x[0] for x in captured["buttons"]]
        check("confirm 按钮无硬编码英文 Yes/No",
              "Yes" not in labels and "No" not in labels, str(labels))
        check("confirm 显示本地化 是/否",
              i18n.t("common.yes") in labels and i18n.t("common.no") in labels,
              str(labels))
        check("confirm 返回规范布尔值 False", ans is False)
        check("confirm 的「是」不带紫色 accent",
              all(cls != "accent" for _t, cls, _d, _a in captured["buttons"]),
              str(captured["buttons"]))
        check("confirm 默认安全键 = 否",
              any(txt == i18n.t("common.no") and is_def
                  for txt, _cls, is_def, _a in captured["buttons"]),
              str(captured["buttons"]))

        captured.clear()
        captured["pick_btn"] = lambda dlg: None
        wr.info(None, "标题", "内容")
        check("info 按钮显示本地化「确定」",
              [x[0] for x in captured["buttons"]] == [i18n.t("common.ok")],
              str(captured["buttons"]))
        print()

        # ── F-006 外部实例删除确认文案 ──────────────────────────────────
        print("[F-006] 外部实例删除确认分支")
        fake = types.SimpleNamespace(_guard_running=lambda iid: False)
        orig_confirm = wr.confirm
        args = {}

        def fake_confirm(parent, title, text, detail="", **kw):
            args.update(title=title, text=text, detail=detail)
            return False  # 取消删除，不触及后续 mgr

        wr.confirm = fake_confirm
        try:
            ext = types.SimpleNamespace(id="ext-1", name="PCL 导入",
                                        mc_dir="D:/game", external=True)
            InstancesPage._delete_instance(fake, ext)
            check("外部实例用如实文案",
                  "仅删除启动器内的记录" in args["text"]
                  and ".minecraft" not in args["text"], args["text"])
            check("外部实例不谎报移入回收站",
                  "回收站" not in args["detail"], args["detail"])

            args.clear()
            local = types.SimpleNamespace(id="local-1", name="本地实例",
                                          mc_dir="D:/local", external=False)
            InstancesPage._delete_instance(fake, local)
            check("本地实例保留删目录与回收站提示",
                  ".minecraft" in args["text"] and "回收站" in args["detail"],
                  str(args))
        finally:
            wr.confirm = orig_confirm
        print()

        # ── F-009 分页按钮文案 ──────────────────────────────────────────
        print("[F-009] 分页首页按钮消歧")
        check("中文「第一页」不再写「回到首页」",
              i18n._STRINGS["zh-CN"]["store.page_first"] == "第一页")
        print()

        # ── F-020 text_input 回车=确定 ──────────────────────────────────
        print("[F-020] text_input 回车确定")
        captured.clear()

        def press_enter(dlg):
            edit = dlg.findChildren(QLineEdit)[0]
            edit.setText("新名字")
            edit.returnPressed.emit()

        captured["pick_btn"] = press_enter
        val, ok = wr.text_input(None, "标题", "输入", "旧名字")
        btns = captured["buttons"]
        check("回车提交返回 ok=True", ok is True and val == "新名字",
              "%r %r" % (val, ok))
        check("取消按钮关闭 autoDefault",
              all(is_def is False and auto_def is False
                  for txt, _cls, is_def, auto_def in btns
                  if txt == i18n.t("common.cancel")), str(btns))
        check("确定按钮 isDefault=True",
              any(is_def is True for txt, _cls, is_def, _a in btns
                  if txt == i18n.t("common.ok")), str(btns))
        print()

        print("round-275: PASS %d / FAIL %d %s" % (PASS, FAIL, "全部通过" if not FAIL else ""))
        sys.stdout.flush()
        os._exit(1 if FAIL else 0)
    finally:
        QDialog.exec = orig_exec


if __name__ == "__main__":
    main()
