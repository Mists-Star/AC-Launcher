"""round-260 批次2 回归：账号/皮肤/修复的一致性。

1. accounts.remove 同步清 skins.json 的按账号皮肤/披风归属
2. skin_dialog 设当前/删除即时通知主窗，模态路径不双刷
3. mod_repair 登记来源 + 复检磁盘，已删 jar 不写回来源表
4. 首页实例卡 retheme 只改颜色不动几何
"""
import ast
import json
import os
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


def func(rel, name):
    s = src(rel)
    tree = ast.parse(s)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name == name:
            return ast.get_source_segment(s, node) or ""
    return ""


print("== 1. 删账号清皮肤归属 ==")
check("remove 调 forget_account",
      "forget_account(account_id)" in func("accounts.py", "remove"))
forget = func("skins.py", "forget_account")
check("清 active 与 active_cape",
      "self._active.pop" in forget and "self._active_cape.pop" in forget)
check("有变更才落盘", "if had_skin or had_cape:" in forget)

import src.skins as skmod  # noqa: E402

tmp_skin = tempfile.mkdtemp(prefix="ac_r260_skin_")
old_gdd_skin = skmod.get_data_dir
try:
    skmod.get_data_dir = lambda: tmp_skin
    mgr = skmod.SkinManager()
    mgr._active["acc1"] = "skin1"
    mgr._active["acc2"] = "skin2"
    mgr._active_cape["acc1"] = "cape1"
    mgr.forget_account("acc1")
    check("目标账号归属被清",
          "acc1" not in mgr._active and "acc1" not in mgr._active_cape)
    check("其它账号不受影响", mgr._active.get("acc2") == "skin2")
    with open(os.path.join(tmp_skin, "skins.json"), encoding="utf-8") as f:
        data = json.load(f)
    check("skins.json 已落盘清除",
          "acc1" not in data["active"] and "acc1" not in data["active_cape"])
finally:
    skmod.get_data_dir = old_gdd_skin

import src.accounts as accmod  # noqa: E402

tmp_acc = tempfile.mkdtemp(prefix="ac_r260_acc_")
old_gdd_acc = accmod.get_data_dir
old_manager_fn = skmod.manager
calls = []


class _FakeSkins:
    def forget_account(self, account_id):
        calls.append(account_id)


try:
    accmod.get_data_dir = lambda: tmp_acc
    skmod.manager = lambda: _FakeSkins()
    am = accmod.AccountsManager()
    am.add({"id": "acc1", "name": "A"})
    am.remove("acc1")
    check("删账号触发皮肤归属清理", calls == ["acc1"], str(calls))
finally:
    accmod.get_data_dir = old_gdd_acc
    skmod.manager = old_manager_fn

print("== 2. 皮肤窗通知链路 ==")
sd_src = src("skin_dialog.py")
check("_set_active 补通知", "_notify_parent()" in func("skin_dialog.py", "_set_active"))
check("_delete 补通知", "_notify_parent()" in func("skin_dialog.py", "_delete"))
check("通知成功置位标记", "_parent_notified = True" in func("skin_dialog.py", "_notify_parent"))
check("模态路径按标记去重",
      "if not getattr(dlg, \"_parent_notified\", False)" in src("main_window.py"))

import src.skin_dialog as sdmod  # noqa: E402

refreshed = []
fake_parent = types.SimpleNamespace(
    _refresh_account_avatar=lambda: refreshed.append(1))
fake_dialog = types.SimpleNamespace(
    _parent_notified=False, parent=lambda: fake_parent)
sdmod.SkinDialog._notify_parent(fake_dialog)
check("通知调到主窗刷新", refreshed == [1] and fake_dialog._parent_notified)

notified = []
fake_skins = types.SimpleNamespace(set_active=lambda *_: None)
fake_dlg2 = types.SimpleNamespace(
    _account_id="acc1", _skins=fake_skins,
    _rebuild=lambda: None,
    _notify_parent=lambda: notified.append(1))
sdmod.SkinDialog._set_active(fake_dlg2, "skin1")
check("设当前后即时通知", notified == [1], str(notified))

old_confirm = sdmod.confirm
deleted = []
try:
    sdmod.confirm = lambda *_a, **_k: True
    fake_skins2 = types.SimpleNamespace(
        get=lambda sid: {"name": "x"},
        remove=lambda sid: deleted.append(sid))
    fake_dlg3 = types.SimpleNamespace(
        _skins=fake_skins2, _rebuild=lambda: None,
        _notify_parent=lambda: notified.append(1))
    sdmod.SkinDialog._delete(fake_dlg3, "skin1")
    check("删除皮肤后即时通知",
          deleted == ["skin1"] and notified == [1, 1], str(notified))
finally:
    sdmod.confirm = old_confirm

print("== 3. 自动修复来源与删除复检 ==")
repair_src = src("core/mod_repair.py")
repair_fn = func("core/mod_repair.py", "repair_missing")
check("下载传 manifest_out", "manifest_out=manifest" in repair_fn)
check("只登记仍在盘上的文件", "os.path.isfile(os.path.join(mods_dir, fn))" in repair_fn)
check("主文件被删不报已补装", "if path and os.path.isfile(path)" in repair_fn)

import src.core.mod_repair as mrmod  # noqa: E402
import src.net_api as netmod  # noqa: E402
import src.core.mod_sources as msmod  # noqa: E402

tmp_mods = tempfile.mkdtemp(prefix="ac_r260_mods_")
target = {"project_id": "pid-a", "title": "Dep A", "slug": "dep-a"}
recorded = []


def _fake_download(project_id, dest_dir, mc, loader, manifest_out=None, **kw):
    p1 = os.path.join(dest_dir, "primary.jar")
    p2 = os.path.join(dest_dir, "dep.jar")
    for p in (p1, p2):
        with open(p, "wb") as f:
            f.write(b"jar")
    manifest_out.extend([
        {"filename": "primary.jar", "project_id": "pid-a"},
        {"filename": "dep.jar", "project_id": "pid-b"},
    ])
    os.remove(p2)  # 模拟修复期间玩家在 Mods 页删掉同名 jar
    return p1


_old_scan = mrmod.scan_missing
_old_search = netmod.search_mods
_old_match = mrmod.match_project
_old_download = netmod.download_mod_to
_old_record = msmod.record
try:
    mrmod.scan_missing = lambda inst: {
        "skipped": False, "jar_count": 1, "missing": ["dep-a"], "message": ""}
    netmod.search_mods = lambda *a, **k: [target]
    mrmod.match_project = lambda dep, hits: target
    netmod.download_mod_to = _fake_download
    msmod.record = lambda inst, entries: recorded.append(entries)
    inst = types.SimpleNamespace(mods_dir=tmp_mods, id="i1")
    result = mrmod.repair_missing(inst)
    check("已删 jar 不写回来源表",
          recorded and [e["filename"] for e in recorded[0]] == ["primary.jar"],
          str(recorded))
    check("已删 jar 不报已补装",
          result["downloaded"] == ["primary.jar"], str(result["downloaded"]))
    check("主文件来源标为资源中心",
          recorded[0][0]["source"] == "modrinth"
          and recorded[0][0]["project_id"] == "pid-a")
finally:
    mrmod.scan_missing = _old_scan
    netmod.search_mods = _old_search
    mrmod.match_project = _old_match
    netmod.download_mod_to = _old_download
    msmod.record = _old_record

print("== 4. 首页实例卡 retheme ==")
mw_src = src("main_window.py")
check("_InstanceCard 有 retheme", "def retheme(self)" in mw_src)
check("_retheme_apply 逐个调 retheme",
      "if isinstance(w, _InstanceCard):" in func("main_window.py", "_retheme_apply")
      and "w.retheme()" in func("main_window.py", "_retheme_apply"))

import src.main_window as mwmod  # noqa: E402
from src.theme import COLORS, _theme_mode, set_theme_mode  # noqa: E402

old_mode = _theme_mode
set_theme_mode("light")  # 与启动路径一致；裸测直接构造卡会缺 text_on_accent
fake_inst = types.SimpleNamespace(
    id="i1", name="Test", game_version="1.20.1", loader="vanilla",
    icon_path="", favorite=True, last_played=0, launcher="AC")
card = mwmod._InstanceCard(fake_inst, True, lambda *_: None, lambda *_: None)
old_colors = dict(COLORS)
try:
    before = card.sizeHint()
    COLORS["accent"] = "#123456"
    COLORS["accent_hover"] = "#234567"
    COLORS["border"] = "#345678"
    COLORS["text_on_accent"] = "#FFFFFF"
    card.retheme()
    check("星标色随主题刷新", "#123456" in card._star_lbl.styleSheet())
    check("当前标签色刷新", "#123456" in card._cur_label.styleSheet())
    check("播放按钮色刷新", "#123456" in card._play_btn.styleSheet())
    check("卡片描边色刷新", card._border_color == "#123456")
    check("几何未变", card.sizeHint() == before)
finally:
    COLORS.clear()
    COLORS.update(old_colors)
    set_theme_mode(old_mode)
    card.deleteLater()

print("\n%d PASS / %d FAIL" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
