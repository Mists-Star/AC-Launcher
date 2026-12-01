"""round-258：全库穷举复查的落地回归。

上两轮（254/256）各修了一处生命周期 bug，用户要求「查全部类似地方」。
穷举 src/ 全部 123 个 .py 后确认并修掉：

1. **18 处 takeAt→deleteLater 缺 setParent(None)**：与 round-256 同形态
   （实测：takeAt 后不 detach，5 个旧卡仍挂在 content 下，addWidget 新卡后
   变 10 个 → 叠影）。统一在 deleteLater 前插 setParent(None)。
2. **store 计数口径**：hide_installed 客户端过滤后，`store.results` 文案
   仍报未过滤的 `_store_results` 数 → 与 round-256「剩余数按全集算」同构。
3. **store_detail 异步化**：详情页 by Worker 完成回调触发 `_refresh_deps`，
   但里面同步跑 1~N+1 次网络查询（含 cf_project_title 逐条）→ 主线程冻结。
4. **java_manager 异步化**：打开面板同步 `available_majors()`（网络 10s +
   os.walk JDK 目录）→ 冻结。改静态表先上屏、Worker 补网络 major。
5. **确认不动**：COLORS from-import（dict 原地 update，安全）、
   ModCard 孤儿信号（mod_list 已重写）、store_detail 行缓存复用。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication.instance() or QApplication([])

FAILS: list[str] = []
COUNT = 0


def check(label, ok, extra=""):
    global COUNT
    COUNT += 1
    print("  %s %-58s %s" % ("OK  " if ok else "FAIL", label, extra))
    if not ok:
        FAILS.append(label)


def read(rel):
    with open(os.path.join(HERE, rel), encoding="utf-8") as f:
        return f.read()


print("== 1. takeAt 循环统一 detach（17 处，商店 reset 例外） ==")
# 精确判据：取每个 takeAt 后 6 行的片段，deleteLater 前必须有 setParent(None)
files = [
    "diagnostics_dialog.py", "crash_dialog.py", "enhance_dialog.py",
    "java_manager_dialog.py", "login_dialog.py", "modules_page.py",
    "mod_check_dialog.py", "onboarding.py", "pages_instances.py",
    "settings_dialog.py", "skin_dialog.py", "task_panel.py",
    "pages_browse.py",
]
total_loops = 0
bad = []
for fn in files:
    src = read("src/" + fn)
    lines = src.splitlines()
    for i, line in enumerate(lines):
        if "takeAt(" not in line:
            continue
        block = "\n".join(lines[i:i + 8])
        if "deleteLater()" not in block:
            continue
        # 商店 reset 路径例外：给卡片加 setParent(None) 会让 ElidedLabel 在
        # 同步构建期拿到错误宽度（round-218 实测 3 处回归），故保持原样。
        if fn == "pages_browse.py" and "self._vbox.takeAt(0)" in line \
                and "wdg" in block:
            continue
        total_loops += 1
        # 找 deleteLater 行，前面必须有 setParent(None)（允许 shiboken 分支）
        for j in range(i, min(i + 8, len(lines))):
            stripped = lines[j].strip()
            if "deleteLater()" in stripped and not stripped.startswith("#"):
                prior = "\n".join(lines[i:j + 1])
                if ("setParent(None)" not in prior and "shiboken" not in prior
                        and "hide()" not in prior):
                    bad.append("%s:%d" % (fn, j + 1))
                break
check("穷举 %d 个 takeAt+deleteLater 块全部 detach/hide" % total_loops,
      total_loops >= 15 and not bad, "bad=%r" % bad[:8])

print("== 2. 商店计数按过滤后可见集合 ==")
pb = read("src/pages_browse.py")
check("n_total 改用 _mods（已过滤）",
      "n_total = len(self._mods)" in pb
      and "n_total = len(self._store_results)" not in pb)
check("hide_installed 过滤仍在",
      "if self._filters.get(\"hide_installed\")" in pb)

print("== 3. store_detail 依赖查询异步化 ==")
sd = read("src/store_detail.py")
refresh = sd[sd.index("def _refresh_deps("):sd.index("def _on_deps_ready(")]
# 去掉 docstring 和注释再判（docstring 里描述了旧行为）
code_only = "\n".join(
    ln for ln in refresh.splitlines()
    if not ln.strip().startswith("#") and "旧实现直接在 GUI" not in ln)
# 网络调用应位于 `_fetch` 闭包内（由 Worker 执行），而不是 _refresh_deps 顶层。
fetch_body = code_only.split("def _fetch():", 1)
check("_refresh_deps 不再同步网络调用",
      "Worker(" in refresh and len(fetch_body) == 2
      and "cf_version_dependencies(pid" in fetch_body[1]
      and "cf_version_dependencies(pid" not in fetch_body[0])
check("_on_deps_ready 有 gen 守卫",
      "gen != getattr(self, \"_deps_gen\", 0)" in sd)
check("回填逻辑保留（deps_lbl / deps_box）",
      "self.deps_lbl.setText" in sd and "self.deps_box.setVisible(True)" in sd)

print("== 4. java_manager 版本下拉异步化 ==")
jm = read("src/java_manager_dialog.py")
pop = jm[jm.index("def _populate_majors("):jm.index("def _on_majors_ready(")]
check("_populate_majors 不再同步 available_majors",
      "Worker(java_install.available_majors)" in pop
      and "majors = java_install.available_majors()" not in pop)
check("静态表先上屏（下拉不空）",
      "for m in sorted({m for m, _ in java_install.JAVA_CHOICES})" in pop)
check("_on_majors_ready 保留当前选择",
      "cur = self.major_combo.currentData()" in jm
      and "setCurrentIndex(i)" in jm)

print("== 5. 确认不动（防误修） ==")
th = read("src/theme.py")
check("COLORS 原地 update（from-import 安全）",
      "COLORS.update(" in th and "COLORS = dict(THEME_LIGHT)" in th)
pi = read("src/pages_instances.py")
check("ModCard 遗留信号保留",
      "open_folder = Signal(str)" in pi and "copy_name = Signal(str)" in pi)
check("store_detail 行缓存复用保留",
      "w.hide()" in sd and "_row_cache" in sd)
ef = read("src/effects.py")
check("effects WeakSet + destroyed 三层兜底保留",
      "_ACTIVE_CARDS: weakref.WeakSet" in ef
      and "self.destroyed.connect(" in ef and "_prune_dead()" in ef)

print("\nround-258 exhaustive: %d checks, %d failed" % (COUNT, len(FAILS)))
if FAILS:
    for f in FAILS:
        print("  FAILED:", f)
    sys.stdout.flush()
    sys.exit(1)
print("ALL CHECKS PASSED（批量 detach / 计数口径 / 两处异步化 / 误判防护）")
sys.stdout.flush()
os._exit(0)
