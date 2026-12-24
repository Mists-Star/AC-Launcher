"""round-270 回归：剥除成就页与关闭默认远程功能包索引。

判据独立性与自检对照（防止「恒返回空」式假通过）：
  - 退役 id ``achievements`` 被拒的同时，同目录非退役 id ``demo`` 必须被正常
    扫描、安装、注册进 MainWindow 功能栈；
  - 默认索引 URL 为空时 ``fetch_feature_index`` 零网络返回 ``[]``，显式传入
    非空 URL 时必须真的调用 ``urlopen``；
  - 默认无远程按钮的同时，临时配置非空索引 URL 时按钮与加载调用必须出现。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
os.environ["AC_DEV_TEMP"] = "1"
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

app = QApplication.instance() or QApplication([])

import src.features as F  # noqa: E402
import src.modules as M  # noqa: E402
import src.onboarding as ONB  # noqa: E402
from src.achievements import Achievements  # noqa: E402
from src.i18n import t  # noqa: E402

FAILS: list[str] = []


def check(label: str, cond: bool, detail: str = "") -> None:
    if cond:
        print("  PASS  %s" % label)
    else:
        msg = "  FAIL  %s%s" % (label, ("  -- " + str(detail)) if detail else "")
        print(msg)
        FAILS.append(label)


def write_pack(folder: str, fid: str, entry_src: str | None = None) -> str:
    os.makedirs(folder, exist_ok=True)
    m = {
        "schema_version": 1,
        "id": fid,
        "name": fid,
        "name_en": fid,
        "version": "1.0.0",
        "entry": "entry.py",
        "icon": "tools",
        "nav_group": "extensions",
    }
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False)
    src = entry_src or "def create_page(ctx):\n    return object()\n"
    with open(os.path.join(folder, "entry.py"), "w", encoding="utf-8") as f:
        f.write(src)
    return folder


def expect_feature_error(fn, label: str) -> None:
    try:
        fn()
        check(label, False, "未抛 FeatureError")
    except F.FeatureError:
        check(label, True)
    except Exception as e:  # noqa: BLE001
        check(label, False, "抛了非 FeatureError: %r" % e)


# ══════════════════════════════════════════════════════════════════════════
# 1. 远程索引默认关闭（零网络）与显式 URL 对照
# ══════════════════════════════════════════════════════════════════════════
print("== 1. 远程索引开关语义 ==")
check("DEFAULT_FEATURE_INDEX_URL 默认为空", F.DEFAULT_FEATURE_INDEX_URL == "",
      repr(F.DEFAULT_FEATURE_INDEX_URL))

with mock.patch.object(F.urllib.request, "urlopen",
                       side_effect=AssertionError("不应发起网络请求")) as m_open:
    res = F.fetch_feature_index()
    check("默认 fetch_feature_index 返回 []", res == [], repr(res))
    check("默认 fetch_feature_index 未调用 urlopen", m_open.call_count == 0,
          "call_count=%s" % m_open.call_count)


class _FakeResp:
    def __init__(self, payload: bytes):
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, _n=-1):
        return self._payload


payload = json.dumps({"version": 1, "features": [
    {"id": "achievements", "name": "旧成就", "version": "1",
     "download_url": "https://example.invalid/a.zip"},
    {"id": "demo", "name": "正常扩展", "version": "1",
     "download_url": "https://example.invalid/d.zip"},
]}).encode("utf-8")

with mock.patch.object(F.urllib.request, "urlopen",
                       return_value=_FakeResp(payload)) as m_open2:
    remote = F.fetch_feature_index("https://example.invalid/index.json")
    check("显式 URL 真的调用 urlopen（对照）", m_open2.call_count == 1,
          "call_count=%s" % m_open2.call_count)
    check("显式索引里已下线 achievements 被过滤、demo 保留",
          [x.id for x in remote] == ["demo"], repr([x.id for x in remote]))

# 显式不可达 URL 仍走错误语义（证明默认返回 [] 不是因为吞掉所有异常）
try:
    F.fetch_feature_index("http://127.0.0.1:1/definitely-not-there.json", timeout=1)
    check("显式坏 URL 抛 FeatureError（非静默吞异常）", False)
except F.FeatureError:
    check("显式坏 URL 抛 FeatureError（非静默吞异常）", True)

# ══════════════════════════════════════════════════════════════════════════
# 2. RETIRED_PACK_IDS 全安装路径拦截 + 不删磁盘旧目录
# ══════════════════════════════════════════════════════════════════════════
print("== 2. 已下线扩展包拦截 ==")
tmp = tempfile.mkdtemp(prefix="ac_r270_")
data_root = os.path.join(tmp, "features")
os.makedirs(data_root, exist_ok=True)
bundled_root = os.path.join(tmp, "bundled")
os.makedirs(bundled_root, exist_ok=True)

# 模拟老玩家磁盘上已安装的 achievements 目录（不允许删用户文件）
old_ach = write_pack(os.path.join(data_root, "achievements"), "achievements")
write_pack(os.path.join(data_root, "demo"), "demo")

scanned_ids = sorted(p.id for p in F.scan_installed(root=data_root))
check("scan_installed 跳过残留 achievements", "achievements" not in scanned_ids,
      repr(scanned_ids))
check("scan_installed 仍扫出非退役 demo（对照）", "demo" in scanned_ids,
      repr(scanned_ids))
check("残留 achievements 磁盘目录未被删除", os.path.isdir(old_ach))

# bundled 里即使有残留 achievements，也不安装、不列出、不能恢复
write_pack(os.path.join(bundled_root, "achievements"), "achievements")
write_pack(os.path.join(bundled_root, "music"), "music")
ens_root = os.path.join(tmp, "ens")
installed_b = F.ensure_builtins(dest_root=ens_root, bundled=bundled_root)
check("ensure_builtins 只安装 music 不安装 achievements",
      sorted(installed_b) == ["music"], repr(installed_b))
check("bundled_ids / list_builtins 不含 achievements",
      "achievements" not in F.bundled_ids(bundled_root)
      and all(b["id"] != "achievements" for b in F.list_builtins(
          dest_root=ens_root, bundled=bundled_root)))
expect_feature_error(
    lambda: F.restore_builtin("achievements", dest_root=ens_root,
                              bundled=bundled_root),
    "restore_builtin('achievements') 拒绝")
expect_feature_error(
    lambda: F.install_from_folder(old_ach, root=os.path.join(tmp, "f1"),
                                  check_dir_name=True),
    "install_from_folder(achievements) 拒绝")

ach_script = os.path.join(tmp, "achievements.py")
with open(ach_script, "w", encoding="utf-8") as f:
    f.write("def create_page(ctx):\n    return object()\n")
expect_feature_error(
    lambda: F.install_from_script(ach_script, root=os.path.join(tmp, "f2")),
    "install_from_script(achievements.py) 拒绝")

ach_zip = os.path.join(tmp, "achievements.zip")
with zipfile.ZipFile(ach_zip, "w") as zf:
    zf.write(os.path.join(old_ach, "manifest.json"), "manifest.json")
    zf.write(os.path.join(old_ach, "entry.py"), "entry.py")
expect_feature_error(
    lambda: F.install_from_zip(ach_zip, root=os.path.join(tmp, "f3")),
    "install_from_zip(achievements.zip) 拒绝")

# 对照：同名 zip 换一个非退役 id 能正常安装
ok_zip = os.path.join(tmp, "demo.zip")
with zipfile.ZipFile(ok_zip, "w") as zf:
    zf.write(os.path.join(data_root, "demo", "manifest.json"), "manifest.json")
    zf.write(os.path.join(data_root, "demo", "entry.py"), "entry.py")
ok_root = os.path.join(tmp, "f4")
zp = F.install_from_zip(ok_zip, root=ok_root)
check("非退役 zip 正常安装（对照）", zp.id == "demo"
      and os.path.isdir(os.path.join(ok_root, "demo")))

# ══════════════════════════════════════════════════════════════════════════
# 3. 资产与后端兼容边界
# ══════════════════════════════════════════════════════════════════════════
print("== 3. 资产清理与音乐包兼容后端 ==")
check("源码 assets/features/achievements 已删除",
      not os.path.exists(os.path.join(HERE, "assets", "features", "achievements")))
check("源码 bundle/effect-achievement-toast 已删除",
      not os.path.exists(os.path.join(
          HERE, "assets", "modules", "bundle", "effect-achievement-toast")))

cat_ids = [e.get("id") for e in M.load_catalog()]
check("模块市场 catalog 不含 effect-achievement-toast",
      "effect-achievement-toast" not in cat_ids, repr(cat_ids))

eff_keys = {k for k, *_ in ONB._APPEARANCE_EFFECTS}
check("新手向导效果列表不含 achievement_toasts",
      "achievement_toasts" not in eff_keys and
      "achievement_toasts" not in ONB._EFFECT_MODULES and
      all("achievement_toasts" not in s for s in ONB._STYLE_TIERS.values()))

# 兼容后端保留：音乐包已装副本里 _ach.unlock("playlist_5") 仍可执行
ach_mgr = Achievements()
check("src.achievements 存储后端仍支持 playlist_5（音乐包兼容）",
      ach_mgr.unlock("playlist_5") is True and ach_mgr.is_unlocked("playlist_5"))

# 已装旧 effect-achievement-toast 模块切换时不报「未知特效键」
legacy_dir = os.path.join(tmp, "legacy_mod")
os.makedirs(legacy_dir, exist_ok=True)
with open(os.path.join(legacy_dir, "effect.json"), "w", encoding="utf-8") as f:
    json.dump({"settings": {"achievement_toasts": True}}, f)
mod_info = M.ModuleInfo(
    id="effect-achievement-toast", folder=legacy_dir,
    manifest={"id": "effect-achievement-toast", "type": "effect"},
    type="effect", name="旧成就弹窗", version="1.0.0")
_fake_cfg: dict = {}
with mock.patch.object(M, "_cfg", lambda: dict(_fake_cfg)), \
        mock.patch.object(M, "_save", lambda c: _fake_cfg.update(c)), \
        mock.patch.object(M, "_reapply_appearance", lambda: None):
    try:
        M.apply_effect_module(mod_info, reapply=False)
        check("旧已装成就弹窗模块切换不报错（向后兼容）", True)
    except Exception as e:  # noqa: BLE001
        check("旧已装成就弹窗模块切换不报错（向后兼容）", False, repr(e))
check("旧成就弹窗模块切换后不写入退役键 achievement_toasts",
      "achievement_toasts" not in _fake_cfg, repr(_fake_cfg))

check("achievement_toasts 不在 EFFECT_CONFIG_KEYS（防设置页恒脏）",
      "achievement_toasts" not in M.EFFECT_CONFIG_KEYS)

# ══════════════════════════════════════════════════════════════════════════
# 4. UI 层：ModulesPage / SettingsPage / MainWindow
# ══════════════════════════════════════════════════════════════════════════
print("== 4. UI 剥除与残留包不加载 ==")
import src.modules_page as MP  # noqa: E402
from src.settings_dialog import SettingsPage  # noqa: E402
import src.main_window as MW  # noqa: E402

# ModulesPage：默认不建远程按钮、不触发远程加载；非空 URL 对照组两者都出现。
with mock.patch.object(F, "get_data_dir", return_value=tmp), \
        mock.patch.object(F, "_ROOT_CACHE", None):
    with mock.patch.object(F, "DEFAULT_FEATURE_INDEX_URL", ""), \
            mock.patch.object(MP.ModulesPage, "_load_remote_features",
                              autospec=True) as m_load_off:
        page_off = MP.ModulesPage()
        btn_texts_off = [b.text() for b in page_off.findChildren(QPushButton)]
        check("默认无远程索引时扩展区无「远程安装」按钮",
              t("features.install_remote") not in btn_texts_off, repr(btn_texts_off))
        check("默认无远程索引时不调用 _load_remote_features",
              not m_load_off.called, "called=%s" % m_load_off.called)
        mpage_remote_call_before = m_load_off.call_count
        page_off._install_feature_remote()
        check("无远程索引时手动调 _install_feature_remote 不拉取",
              m_load_off.call_count == mpage_remote_call_before)
        page_off.deleteLater()

    with mock.patch.object(F, "DEFAULT_FEATURE_INDEX_URL",
                           "https://example.invalid/index.json"), \
            mock.patch.object(MP.ModulesPage, "_load_remote_features",
                              autospec=True) as m_load_on:
        page_on = MP.ModulesPage()
        btn_texts_on = [b.text() for b in page_on.findChildren(QPushButton)]
        check("配置远程索引后显示「远程安装」按钮（对照）",
              t("features.install_remote") in btn_texts_on, repr(btn_texts_on))
        check("配置远程索引后调用 _load_remote_features（对照）",
              m_load_on.called)
        page_on.deleteLater()

    app.processEvents()

# MainWindow / SettingsPage 共用同一个 patch 内的临时 feature_root：
# achievements 包的 create_page 会写 EXECUTED 标记文件，用于证明从未被构建。
exec_marker = os.path.join(tmp, "features", "achievements", "EXECUTED")
write_pack(os.path.join(tmp, "features", "achievements"), "achievements",
           entry_src=(
               "import os\n"
               "from PySide6.QtWidgets import QWidget\n"
               "def create_page(ctx):\n"
               "    p = os.path.join(os.path.dirname(__file__), 'EXECUTED')\n"
               "    open(p, 'w').write('1')\n"
               "    return QWidget()\n"))
write_pack(os.path.join(tmp, "features", "demo"), "demo",
           entry_src=(
               "from PySide6.QtWidgets import QWidget\n"
               "def create_page(ctx):\n"
               "    return QWidget()\n"))

check("MainWindow.FEATURE_ALIASES 不含 achievements",
      "achievements" not in MW.FEATURE_ALIASES, repr(MW.FEATURE_ALIASES))

with mock.patch.object(F, "get_data_dir", return_value=tmp), \
        mock.patch.object(F, "_ROOT_CACHE", None):
    # SettingsPage：高级分区懒构建，切到 _page_advanced 后检查按钮。
    sp = SettingsPage()
    try:
        adv_idx = next(i for i, fn in enumerate(sp._sec_builders)
                       if fn == sp._page_advanced)
        sp._show_section(adv_idx)
        app.processEvents()
        sp_texts = [b.text() for b in sp.findChildren(QPushButton)]
        check("SettingsPage 高级分区已构建出控制台按钮（对照）",
              t("settings.open_console") in sp_texts, repr(sp_texts))
        check("SettingsPage 高级分区无「成就」按钮",
              t("settings.open_achievements") not in sp_texts, repr(sp_texts))
        check("纯默认配置下 SettingsPage 初始 is_dirty() 为 False（不恒脏）",
              sp.is_dirty() is False)
    finally:
        sp.deleteLater()
        app.processEvents()

    # 真实老玩家配置残留：launcher_config.json 已含 achievement_toasts=True
    # 与 _effect_owners 归属时，未改任何控件也绝不能判为 dirty（防离开设置页
    # 无限弹「是否保存」模态框）。
    import src.settings_dialog as _sd
    legacy_cfg = dict(_sd.load_config())
    legacy_cfg["achievement_toasts"] = True
    owners = dict(legacy_cfg.get("_effect_owners") or {})
    owners["achievement_toasts"] = "effect-achievement-toast"
    legacy_cfg["_effect_owners"] = owners
    with mock.patch.object(_sd, "load_config", lambda *a, **k: dict(legacy_cfg)):
        sp_legacy = SettingsPage()
        try:
            check("含 achievement_toasts 旧配置的 SettingsPage 初始不脏",
                  sp_legacy.is_dirty() is False)
        finally:
            sp_legacy.deleteLater()
            app.processEvents()

    w = MW.MainWindow()
    try:
        check("MainWindow 不注册 achievements 功能栈",
              "achievements" not in w._feature_index
              and "feature:achievements" not in list(w._feature_keys.values()),
              repr(w._feature_index))
        check("MainWindow 仍注册正常功能扩展 demo（对照）",
              "demo" in w._feature_index, repr(w._feature_index))
        check("侧栏导航行无 feature:achievements / achievements",
              "feature:achievements" not in w._nav_row_map.values()
              and "achievements" not in w._nav_row_map.values(),
              repr(getattr(w, "_nav_row_map", {})))
        w._show_page("instances")
        app.processEvents()
        idx_inst = w.stack.currentIndex()
        check("对照：已切到 instances 页（非首页 0）",
              idx_inst == MW.STACK_INDEX["instances"] and idx_inst != 0, idx_inst)
        check("show_page('achievements') 返回 False 且留在原页",
              w.show_page("achievements") is False
              and w.stack.currentIndex() == idx_inst)
        ret_legacy = w.show_page("feature:achievements")
        app.processEvents()
        check("feature:achievements 解析回 home 并真的切回首页栈 0",
              ret_legacy is True
              and w._resolve_page_key("feature:achievements") == "home"
              and w.stack.currentIndex() == MW.STACK_INDEX["home"],
              "ret=%r idx=%r" % (ret_legacy, w.stack.currentIndex()))
        check("MainWindow 已移除 _show_achievement_toast 方法",
              not hasattr(w, "_show_achievement_toast"))
        check("成就包 entry.py 从未被执行（无 EXECUTED 文件）",
              not os.path.exists(exec_marker))
    finally:
        w.hide()
        w.deleteLater()
        app.processEvents()

print()
if FAILS:
    print("FAILED %d:" % len(FAILS))
    for _f in FAILS:
        print("  -", _f)
    sys.exit(1)
print("ALL PASS")
sys.exit(0)
