"""round-261 回归：体检判据准确度 + 状态刷新链路。

A 组（判据准确度，物理探针转正式断言）：
  A/B Forge 依赖解析三处口径统一（mod_check / crash_analysis / mod_repair）
  C   崩溃元凶 Windows 全路径提取 basename
  D/E 忽略签名辨识度 + quick_check 出口过滤忽略项
  F   首页 90s 缓存 key 覆盖设置指纹变化
  G   fixable 只统计 apply_fix 真能落地的项
  H   >60 jar 深扫跳过产出显式 finding，不再假装「全正常」
  I   Java 表外路径推断标 unverified，体检不误报

B 组（状态刷新链路）：
  B1 实例变更通道失效健康缓存
  B2 体检面板修复/忽略后发 changed 通知
  B3 资源中心下载完原地标「已安装」不动几何
  B4 DiagnosticsDialog Worker 回调关窗后不写 UI
"""
import io
import os
import sys
import tempfile
import types
import zipfile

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


TMP = tempfile.mkdtemp(prefix="r261test-")


def make_inst(**kw):
    base = dict(id="i", mc_dir=os.path.join(TMP, "mc"),
                mods_dir=os.path.join(TMP, "mc", "mods"),
                version_id="", game_version="1.20.1", loader="vanilla",
                java_path="", ram_mb=1024, jvm_preset="default",
                jvm_args="", game_args="", perf_g1gc=True,
                perf_disable_explicit_gc=False)
    base.update(kw)
    return types.SimpleNamespace(**base)


# ---------------------------------------------------------------- A 组 判据
from src.core import mod_check, mod_meta, health_ignore, home_summary  # noqa: E402
from src.core import instance_health as ih  # noqa: E402
from src.core.java import java_major_or_zero, is_java_compatible, java_plan  # noqa: E402
import src.crash_analysis as ca  # noqa: E402

TOM = '''modLoader = "javafml"
[[mods]]
modId="mainmod"
[[dependencies.mainmod]]
modId="harddep"
mandatory=true
versionRange="[1.0,)"
[[dependencies.mainmod]]
modId="softdep"
mandatory=false
'''

# A/B: Forge mandatory=true 是硬依赖；optional 不进必需集合；三处口径一致
jar = os.path.join(TMP, "a.jar")
with zipfile.ZipFile(jar, "w") as z:
    z.writestr("META-INF/mods.toml", TOM)
m = mod_check._parse_jar(jar, "a.jar")
check("A1 mod_check 只把 mandatory=true 当必需",
      sorted((m.deps or {}).keys()) == ["harddep"],
      repr(sorted((m.deps or {}).keys()) if m else None))

data = mod_meta.parse_forge_mods_toml(TOM)
check("A2 mod_meta 共享解析与 mod_check 一致",
      sorted(data["deps"].keys()) == ["harddep"],
      repr(data["deps"]))

zin = io.BytesIO()
with zipfile.ZipFile(zin, "w") as z:
    z.writestr("META-INF/mods.toml", TOM)
zin.seek(0)
with zipfile.ZipFile(zin) as z:
    man = ca._manifest_from_zip(z)
check("A3 crash_analysis 只把 mandatory=true 当必需",
      sorted(man.get("depends", [])) == ["harddep"],
      repr(man.get("depends")))
check("A4 共享内置 id 集合供三处复用",
      hasattr(mod_meta, "forge_provides") and
      not mod_meta.is_builtin("harddep") and
      mod_meta.is_builtin("forge"))

# C: Windows 全路径元凶
check("C 崩溃元凶提取 basename",
      ca.guess_culprit("Mod File: C:\\mc\\mods\\sodium.jar") == "sodium.jar",
      repr(ca.guess_culprit("Mod File: C:\\mc\\mods\\sodium.jar")))

# D: 忽略签名带 mod_id 辨识度
f1 = types.SimpleNamespace(kind="loader_mismatch",
                           meta={"loader": "fabric", "mod_id": "a"})
f2 = types.SimpleNamespace(kind="loader_mismatch",
                           meta={"loader": "fabric", "mod_id": "b"})
check("D 不同 mod_id 的忽略签名不同",
      health_ignore.signature("i", f1) != health_ignore.signature("i", f2))

# E: quick_check 出口过滤忽略项
inst = make_inst()
orig = health_ignore.is_ignored
health_ignore.is_ignored = lambda iid, f: True
try:
    q = ih.quick_check(inst, {})
finally:
    health_ignore.is_ignored = orig
check("E quick_check 尊重忽略清单", len(q) == 0,
      repr([getattr(x, "kind", "") for x in q]))

# F: 缓存 key 覆盖 perf_disable_explicit_gc
calls = []
orig_scan = ih.scan_health
home_summary._HEALTH_CACHE.clear()
ih.scan_health = lambda inst_, settings: (calls.append(1), [])[1]
try:
    inst.perf_disable_explicit_gc = False
    home_summary.scan_health_cached(inst, {})
    inst.perf_disable_explicit_gc = True
    home_summary.scan_health_cached(inst, {})
finally:
    ih.scan_health = orig_scan
    home_summary._HEALTH_CACHE.clear()
check("F 设置指纹变化触发新鲜扫描", len(calls) == 2, "calls=%d" % len(calls))

# G: fixable 不把 install 类算成安全一键修复
fix = {"mode": "install", "action": "install_loader", "safety": "safe"}
check("G install 类修复不在一键修复范围",
      ih.apply_fix(inst, fix) is False)

# H: >60 jar 深扫跳过显式披露
mods = os.path.join(TMP, "mc", "mods")
os.makedirs(mods, exist_ok=True)
for i in range(61):
    with zipfile.ZipFile(os.path.join(mods, "m%02d.jar" % i), "w") as z:
        z.writestr("fabric.mod.json", '{"id":"m%02d","version":"1.0","depends":{}}' % i)
big = make_inst(id="big", loader="fabric")
res = ih.scan_health(big, {})
kinds = set(getattr(x, "kind", "")
            for x in (res.get("findings") if isinstance(res, dict) else []))
check("H >60 jar 产出 scan_skipped finding", "scan_skipped" in kinds,
      repr(sorted(kinds)))

# I: 表外 Java 路径推断标 major_source=path（可供 UI 标明「未验证」）
from src.core.java import java_major_with_source  # noqa: E402
major, source = java_major_with_source("D:\\tools\\java26\\bin\\java.exe")
check("I1 路径推断 major 可用", major == 26, "major=%d" % major)
check("I2 表外路径标 path 来源（非 scan）", source == "path",
      "source=%s" % source)
plan_inst = make_inst(java_path="D:\\tools\\java26\\bin\\java.exe")
plan = java_plan(plan_inst)
check("I3 java_plan 带 major_source 字段", "major_source" in plan,
      repr(plan))

# ---------------------------------------------------------------- B 组 刷新
from src.main_window import MainWindow  # noqa: E402
from src.core import home_summary as hs  # noqa: E402

# B1: _on_instance_updated 失效健康缓存
hs._HEALTH_CACHE.clear()
hs._HEALTH_CACHE["i"] = (0.0, [], [])
refreshed = []
mw = types.SimpleNamespace(home=types.SimpleNamespace(
    _refresh=lambda: refreshed.append(1)))
MainWindow._on_instance_updated(mw, "i")   # unbound 调用，不构造真实 QObject
check("B1 实例变更失效健康缓存", "i" not in hs._HEALTH_CACHE,
      repr(list(hs._HEALTH_CACHE)))
check("B1 顺带刷新首页", len(refreshed) == 1)

# B2: 体检面板 changed 通知（源码级 + 构造签名）
import src.mod_check_dialog as mcd  # noqa: E402
src = open(os.path.join(ROOT, "src", "mod_check_dialog.py"),
           encoding="utf-8").read()
check("B2 体检面板有 changed 信号", "changed = Signal" in src)
check("B2 修复/忽略后通知父窗",
      src.count("self._notify_parent()") >= 4,
      "count=%d" % src.count("self._notify_parent()"))

# B3: 资源中心下载完原地标已安装，不改几何
import src.pages_browse as pb  # noqa: E402
from PySide6.QtWidgets import QVBoxLayout, QPushButton, QWidget  # noqa: E402
host = QWidget()
page = types.SimpleNamespace(_vbox=QVBoxLayout(host))
card = QWidget()
card._store_pid = "pid1"
btn = QPushButton("下载")
card.setLayout(QVBoxLayout())
card.layout().addWidget(btn)
page._vbox.addWidget(card)
before = card.sizeHint()
pb.StorePage._mark_card_installed(page, "pid1")
check("B3 下载完按钮变已安装", btn.text() == "已安装", btn.text())
check("B3 按钮被禁用", not btn.isEnabled())
check("B3 几何未变", card.sizeHint() == before)

# B4: 诊断对话框关窗后回调不写 UI
import src.diagnostics_dialog as dd  # noqa: E402
from shiboken6 import isValid  # noqa: E402

# 用 unbound 调用验证门禁：传入 fake self（_status 是有效控件 → alive）
fake_dlg = types.SimpleNamespace(_status=host)
check("B4 存活门禁认有效控件",
      dd.DiagnosticsDialog._alive(fake_dlg) is True)
host.deleteLater()
fake_dlg2 = types.SimpleNamespace(_status=None)
check("B4 空控件按降级路径处理",
      dd.DiagnosticsDialog._alive(fake_dlg2) is True)
ddsrc = open(os.path.join(ROOT, "src", "diagnostics_dialog.py"),
             encoding="utf-8").read()
check("B4 回调都有门禁",
      ddsrc.count("if not self._alive():") >= 6,
      "count=%d" % ddsrc.count("if not self._alive():"))

print("\n%d PASS / %d FAIL" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
