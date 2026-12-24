"""round-269 审查 P2 批回归（P2-3 坏配置取证 / P2-4 切语言保视图 / P2-5 Quick Play
版本提示 / P2-6 内容删除越界 / P2-7 存档双入口区分与网格 3×3 方阵）。

判据独立于被测逻辑：
- 坏配置：.bak 字节与原坏文件逐字节一致；同一文件重复读不重复备；覆盖配置后
  证据仍保留；文件缺失不备；PermissionError 不崩启动。
- 切语言：真实 QScrollArea 滚到非零位置 + 展开到 120 条后 retranslate，断言滚动值、
  已展开条数不变，同时卡片文本确实已变成英文（证明重译真发生而不是没跑）。
- Quick Play：运行真实 _open_saves_dialog（假 SavesDialog 拦截 exec 直接触发
  on_enter 回调），断言 1.19.4 走正常启动 + toast 提示，1.20.1 带 quick_play。
- 内容删除：越界 ../、绝对路径、.. 目录一律不弹确认、不删文件、发 warn。
- 网格：按真实 Qt 几何坐标统计每行按钮数（不查源码公式自证）。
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


def has_cjk(s: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in (s or ""))


def main():
    from PySide6.QtWidgets import QApplication, QWidget, QPushButton, QListWidget, QListWidgetItem
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    app = QApplication.instance() or QApplication([])

    from src import i18n

    # ── P2-3 load_config 坏配置取证 ──
    import src.settings_dialog as sd
    tmp = tempfile.mkdtemp(prefix="ac_r269_")
    cfg_path = os.path.join(tmp, "launcher_config.json")
    orig_cfg_file = sd.CONFIG_FILE
    sd.CONFIG_FILE = cfg_path
    try:
        bad_bytes = b'{"ram_mb": 4096, broken,,,'
        with open(cfg_path, "wb") as f:
            f.write(bad_bytes)
        cfg = sd.load_config()
        baks = [n for n in os.listdir(tmp) if ".corrupt-" in n and n.endswith(".bak")]
        check("坏 JSON 返回默认配置并生成 1 个取证副本",
              isinstance(cfg, dict) and len(baks) == 1, baks)
        if baks:
            with open(os.path.join(tmp, baks[0]), "rb") as f:
                check("取证副本与原坏文件字节逐字节一致", f.read() == bad_bytes)
        for _ in range(3):
            sd.load_config()
        baks2 = [n for n in os.listdir(tmp) if ".corrupt-" in n and n.endswith(".bak")]
        check("同一损坏文件反复 load_config 不重复刷副本", baks2 == baks, baks2)

        # 合法配置保存后证据仍在
        sd.save_config({"language": "en-US"})
        cfg2 = sd.load_config()
        baks3 = [n for n in os.listdir(tmp) if ".corrupt-" in n and n.endswith(".bak")]
        check("正常保存/读取恢复且坏文件副本未被清掉",
              cfg2.get("language") == "en-US" and baks3 == baks, (cfg2.get("language"), baks3))

        # 非 dict JSON（"[1,2]"）也留证据（纳秒时间戳不与上一例撞名）
        with open(cfg_path, "w", encoding="utf-8") as f:
            f.write("[1, 2, 3]")
        sd.load_config()
        baks4 = [n for n in os.listdir(tmp) if ".corrupt-" in n and n.endswith(".bak")]
        check("非 dict JSON 同样留存取证副本（共 2 份）", len(baks4) == 2, baks4)

        # 文件不存在：返回默认且不产生副本
        os.remove(cfg_path)
        cfg_none = sd.load_config()
        baks5 = [n for n in os.listdir(tmp) if ".corrupt-" in n and n.endswith(".bak")]
        check("配置文件不存在时返回默认且不生成取证副本",
              isinstance(cfg_none, dict) and baks5 == baks4, baks5)

        # PermissionError（只读/杀软占用）不崩启动
        import builtins
        orig_open = builtins.open

        def deny_open(file, *a, **k):
            if os.path.abspath(str(file)) == os.path.abspath(cfg_path):
                raise PermissionError("simulated lock")
            return orig_open(file, *a, **k)

        builtins.open = deny_open
        try:
            cfg_perm = sd.load_config()
            check("读取配置遇 PermissionError 不抛异常、回落默认值",
                  isinstance(cfg_perm, dict))
        finally:
            builtins.open = orig_open
    finally:
        sd.CONFIG_FILE = orig_cfg_file

    # ── P2-4 版本页切语言保滚动 / 保条数 / 不重播淡入但真重译 ──
    ALL = [
        {"id": "1.21.-%d" % i if i < 100 else "23w%02da" % i,
         "type": "release" if i < 100 else "snapshot",
         "releaseTime": "2026-01-01", "april": False}
        for i in range(200)
    ]
    # 统一 type 用 release，避免分组排序影响滚动基准；id 前 120 个稳定
    for v in ALL:
        v["type"] = "release"
    import src.net_api as na
    import src.pages_browse as pb

    class _Sig:
        def __init__(self):
            self.slots = []

        def connect(self, fn):
            self.slots.append(fn)

        def emit(self, value):
            for fn in list(self.slots):
                fn(value)

    class SyncWorker:
        def __init__(self, fn, *a, **k):
            self.finished = _Sig()
            self.error = _Sig()
            self._fn = fn

        def start(self):
            try:
                self.finished.emit(self._fn())
            except Exception as exc:  # noqa: BLE001
                self.error.emit(str(exc))

    orig_fetch = na.fetch_versions
    orig_worker = pb.Worker
    na.fetch_versions = lambda: (None, ALL)
    pb.Worker = SyncWorker
    try:
        page = pb.VersionsPage()
        page.resize(820, 600)
        page.show()
        QTest.qWait(40)
        page._load_more()  # 展开到 120 张
        QTest.qWait(30)
        bar = page.scroll.verticalScrollBar()
        bar.setValue(180)
        QTest.qWait(30)
        pos_before = bar.value()
        lim_before = page._visible_limit
        check("滚动与展开前置就绪（位置>0、条数=120）",
              pos_before > 50 and lim_before == 120, (pos_before, lim_before))

        i18n.set_language("en-US")
        page.retranslate_ui()
        app.processEvents()
        QTest.qWait(60)
        pos_after = page.scroll.verticalScrollBar().value()
        # 抽第一张卡的 type tag 是否已切英文（无中文）
        first_card_labels = []
        if page._cards:
            first_card_labels = [
                lb.text() for lb in page._cards[0][0].findChildren(type(page.title_lbl))
            ]
        check("切语言后滚动位置保留（不跳回顶部）",
              abs(pos_after - pos_before) <= 2, (pos_before, pos_after))
        check("切语言后已展开条数保留（不被重置回 60）",
              page._visible_limit == lim_before and len(page._cards) == lim_before,
              (page._visible_limit, len(page._cards)))
        check("切语言后卡片确实已重译为英文（非跳过渲染的假保留）",
              page.title_lbl.text() == i18n.t("versions.title")
              and not has_cjk(page.title_lbl.text())
              and bool(first_card_labels)
              and all(not has_cjk(s) for s in first_card_labels),
              (page.title_lbl.text(), first_card_labels))

        # 对照：正常切筛选仍重置回第一页 60 条
        page._apply_filter()
        check("普通切筛选默认路径仍重置为第一页 60 条",
              page._visible_limit == 60 and len(page._cards) == 60,
              (page._visible_limit, len(page._cards)))
        page.close()
        page.deleteLater()
    finally:
        na.fetch_versions = orig_fetch
        pb.Worker = orig_worker
        i18n.set_language("zh-CN")

    # ── P2-5 Quick Play <1.20 提示并降级为正常启动到主菜单 ──
    import src.pages_instances as pi
    import src.win_rounded as wr
    import src.saves_dialog as sd_mod

    orig_saves_dlg = sd_mod.SavesDialog
    orig_wr_toast = wr.toast
    captured_enter = {}
    toasts269 = []

    class FakeSavesDialog:
        def __init__(self, inst, parent=None, on_enter=None):
            self.on_enter = on_enter

        def exec(self):
            self.on_enter(os.path.join("C:", "fake", "saves", "MyWorld"))

    sd_mod.SavesDialog = FakeSavesDialog
    wr.toast = lambda *a, **k: toasts269.append(a)
    try:
        play_calls = []
        mw = types.SimpleNamespace(
            _handle_play=lambda inst, **kw: play_calls.append((inst, kw)))
        fake_self = types.SimpleNamespace(window=lambda: mw)

        inst_old = types.SimpleNamespace(id="old1", game_version="1.19.4",
                                         game_dir=tmp, mc_dir=tmp, name="旧版")
        pi.InstancesPage._open_saves_dialog(fake_self, inst_old)
        check("1.19.4 点进入世界：toast 提示不支持且降级为正常启动（不带 quick_play）",
              len(toasts269) == 1 and len(play_calls) == 1
              and play_calls[0][1] == {}, (toasts269, play_calls))

        toasts269.clear()
        play_calls.clear()
        inst_new = types.SimpleNamespace(id="new1", game_version="1.20.1",
                                         game_dir=tmp, mc_dir=tmp, name="新版")
        pi.InstancesPage._open_saves_dialog(fake_self, inst_new)
        check("1.20.1 点进入世界：不弹提示且携带 quick_play 路径",
              toasts269 == [] and len(play_calls) == 1
              and str(play_calls[0][1].get("quick_play", "")).endswith("MyWorld"),
              play_calls)
    finally:
        sd_mod.SavesDialog = orig_saves_dlg
        wr.toast = orig_wr_toast

    # ── P2-6 _delete_content 越界路径拦截 ──
    import src.instance_editor as ie
    orig_confirm, orig_warn = ie.confirm, ie.warn
    confirm_calls, warn_calls = [], []
    ie.confirm = lambda *a, **k: confirm_calls.append(a) or True
    ie.warn = lambda *a, **k: warn_calls.append(a)
    try:
        content_root = os.path.join(tmp, "instance", "mods")
        os.makedirs(content_root, exist_ok=True)
        outside_file = os.path.join(tmp, "instance", "outside.txt")
        with open(outside_file, "w") as f:
            f.write("DO NOT DELETE")
        abs_target = os.path.join(tmp, "abs_outside.txt")
        with open(abs_target, "w") as f:
            f.write("ABS SAFE")

        lst = QListWidget()
        fake_ed = types.SimpleNamespace(
            _content_lists={"mod": lst},
            _content_dir=lambda key: content_root,
            _reload_content=lambda: None,
        )

        def del_named(val):
            lst.clear()
            it = QListWidgetItem(str(val))
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            it.setData(Qt.UserRole, val)
            lst.addItem(it)
            lst.setCurrentRow(0)
            ie.InstanceEditorPanel._delete_content(fake_ed, "mod")

        normal = os.path.join(content_root, "a.jar")
        open(normal, "w").write("x")
        del_named("a.jar")
        check("正常 jar 文件确认后删除",
              not os.path.exists(normal) and len(confirm_calls) == 1
              and len(warn_calls) == 0, (confirm_calls, warn_calls))

        del_named("../outside.txt")
        del_named(abs_target)
        del_named("..")
        check("越界相对路径 / 绝对路径 / '..' 全部拦截（不弹确认、文件与目录完好）",
              os.path.isfile(outside_file) and os.path.isfile(abs_target)
              and os.path.isdir(content_root)
              and len(confirm_calls) == 1 and len(warn_calls) == 3,
              (len(confirm_calls), len(warn_calls), os.path.isdir(content_root)))
        lst.deleteLater()
    finally:
        ie.confirm, ie.warn = orig_confirm, orig_warn

    # ── P2-7 双入口文案区分 + 网格 3×3 真实几何 ──
    i18n.set_language("zh-CN")
    zh_open, zh_tile = i18n.t("instances.open_saves"), i18n.t("saves.tile")
    i18n.set_language("en-US")
    en_open, en_tile = i18n.t("instances.open_saves"), i18n.t("saves.tile")
    i18n.set_language("zh-CN")
    check("双入口文案不再同名（世界管理 vs 打开存档文件夹）",
          zh_tile != zh_open and "文件夹" in zh_open and zh_tile == "世界管理"
          and en_tile != en_open and en_open == "Open Saves Folder",
          (zh_tile, zh_open, en_tile, en_open))

    from src.ui_flow import FlowGrid
    host_g = QWidget()
    fg = FlowGrid(h_spacing=8, v_spacing=8, min_item_width=104, max_cols=3)
    host_g.setLayout(fg)
    btns = [QPushButton("btn%d" % i) for i in range(9)]
    for b in btns:
        fg.addWidget(b)
    host_g.resize(560, 400)
    host_g.show()
    QTest.qWait(30)
    ys = sorted({b.geometry().y() for b in btns})
    per_row = [sum(1 for b in btns if b.geometry().y() == y) for y in ys]
    check("宽窗口 9 个入口真实排成 3 行 × 每行 3 个（无孤立尾行）",
          len(ys) == 3 and per_row == [3, 3, 3], (len(ys), per_row))

    host_g.resize(235, 500)
    QTest.qWait(30)
    ys_n = sorted({b.geometry().y() for b in btns})
    max_per_row = max(sum(1 for b in btns if b.geometry().y() == y) for y in ys_n)
    check("窄窗口仍自适应降列（每行不超过 2 个）", max_per_row <= 2, max_per_row)
    host_g.close()
    host_g.deleteLater()

    with open(os.path.join(ROOT, "src", "pages_instances.py"), encoding="utf-8") as f:
        pi_src = f.read()
    check("入口 tooltip 已接线（网格世界管理 + 菜单打开存档文件夹）",
          't("saves.tile_tip")' in pi_src and 't("instances.open_saves_tip")' in pi_src)

    # ── P1-1 目视轨防回归：禁用态渲染像素确实变灰（不查 QSS 字符串，直接读像素）──
    from src.theme import set_accent_color, apply_qss
    set_accent_color("#7C3AED")
    apply_qss(now=True)
    app.processEvents()
    for cls_name in ("accent", "danger"):
        b_on = QPushButton("State")
        b_on.setProperty("cls", cls_name)
        b_on.setFixedSize(140, 36)
        b_on.style().unpolish(b_on)
        b_on.style().polish(b_on)
        b_on.show()
        b_off = QPushButton("State")
        b_off.setProperty("cls", cls_name)
        b_off.setFixedSize(140, 36)
        b_off.setEnabled(False)
        b_off.style().unpolish(b_off)
        b_off.style().polish(b_off)
        b_off.show()
        QTest.qWait(20)
        img_on = b_on.grab().toImage()
        img_off = b_off.grab().toImage()
        # 取左侧内边距区域（x=8, y=18）避开文字与边框，专读按钮底色
        c_on = img_on.pixelColor(8, 18)
        c_off = img_off.pixelColor(8, 18)
        diff = (abs(c_on.red() - c_off.red())
                + abs(c_on.green() - c_off.green())
                + abs(c_on.blue() - c_off.blue()))
        check("cls=%s 禁用按钮渲染底色与可用态显著不同（防 QSS 权重压死禁用态）" % cls_name,
              diff > 80, "on=%s off=%s diff=%d" % (c_on.name(), c_off.name(), diff))
        b_on.close()
        b_off.close()

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("round-269: PASS %d / FAIL %d %s" % (PASS, FAIL, "全部通过" if not FAIL else ""))
    sys.stdout.flush()
    os._exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
