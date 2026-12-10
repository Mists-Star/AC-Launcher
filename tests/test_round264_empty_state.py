"""第 1 批「空状态门面」回归（功能/美术横向审查 §四）。

判据（报告要求）：空页首屏不再是整片白；极简基调不变，accent 足迹 ≤5%。
覆盖：hero 空态自适应高度、版本库/资源中心空结果空态、皮肤/披风库空态、
i18n 双语对齐、空态图标走中性 token（不新增 accent 面积）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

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


def source(path):
    with open(os.path.join(ROOT, "src", path), encoding="utf-8") as f:
        return f.read()


# ── 1. hero 空态高度自适应 ─────────────────────────────────────────────
mw = source("main_window.py")
check("hero 引用已保存供 _refresh 调整", "self.hero_card = hero" in mw)
check("hero 空态 300 / 有实例 400 的自适应分支",
      "self.hero_card.setMinimumHeight(300 if inst is None else 400)" in mw)
check("空态高度调整在 _refresh 内（非一次性构造）",
      mw.index("def _refresh(self)") < mw.index(
          "self.hero_card.setMinimumHeight(300 if inst is None else 400)"))

# ── 2. 版本库空态 ──────────────────────────────────────────────────────
pb = source("pages_browse.py")
check("版本库空结果时插入 empty_state",
      '"versions", t("versions.empty_title")' in pb)
check("版本库空态带清空引导按钮", "_clear_version_filters" in pb)
check("清空引导复位搜索框与分组",
      "self.search.clear()" in pb and 'self.filter.set("all")' in pb)

# ── 3. 资源中心空态 ────────────────────────────────────────────────────
check("资源中心空结果时插入 empty_state",
      '"store", t("store.empty_title")' in pb)
check("渐进首帧不插空态（避免挡迟到卡）",
      "not partial and not swr and not self._mods" in pb)
check("cf 链接解析分支不插空态", 'empty_hint != "cf_no_key"' in pb)
check("资源中心空态只清关键词、保留侧栏筛选", "_clear_store_search" in pb)

# ── 4. 皮肤 / 披风库空态 ───────────────────────────────────────────────
sd = source("skin_dialog.py")
check("皮肤对话框复用 ui_kit.empty_state", "from . import ui_kit" in sd)
check("跨列空态助手存在", "def _grid_empty(" in sd)
check("空态跨 3 列（QGridLayout addWidget 五参）",
      "grid.addWidget(es, 0, 0, 1, 3)" in sd)
check("皮肤空态引导导入", '"skin.empty_title"' in sd and "self._import)" in sd)
check("披风空态引导导入",
      '"skin.cape_empty_title"' in sd and "self._import_cape)" in sd)
check("裸 QLabel 空态已移除", 'QLabel(t("skin.empty"))' not in sd
      and 'QLabel(t("skin.cape_empty"))' not in sd)

# ── 5. i18n 双语对齐 + 中性图标（accent ≤5% 不扩张） ───────────────────
uk = source("ui_kit.py")
check("empty_state 图标走 text_sub 中性 token",
      "COLORS['text_sub']" in uk and "opacity: 0.7" in uk)
check("空态按钮走 secondary 而非 accent（不新增 accent 面积）",
      'clear.setProperty("cls", "secondary")' in pb
      and 'btn.setProperty("cls", "secondary")' in sd)

sys.path.insert(0, os.path.join(ROOT, "src"))
from src import i18n  # noqa: E402

keys = ("versions.empty_title", "versions.empty_hint",
        "store.empty_title", "store.empty_hint",
        "skin.empty_title", "skin.empty_hint",
        "skin.cape_empty_title", "skin.cape_empty_hint",
        "common.clear_search")
for lang in ("zh-CN", "en-US"):
    i18n.set_language(lang)
    for k in keys:
        check("%s 有译文 %s" % (lang, k), i18n.t(k) != k)
i18n.set_language("zh-CN")
check("zh/en 键集合完全一致",
      set(i18n._STRINGS["zh-CN"]) == set(i18n._STRINGS["en-US"]))

# ── 6. 真实 Qt 构造判据（离屏） ────────────────────────────────────────
try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QPushButton
    app = QApplication.instance() or QApplication([])
    from src import ui_kit
    clicked = []
    btn = QPushButton(i18n.t("common.clear_search"))
    btn.clicked.connect(lambda: clicked.append(1))
    es = ui_kit.empty_state("store", i18n.t("store.empty_title"),
                            i18n.t("store.empty_hint"), actions=[btn])
    check("empty_state 构造成功且含图标+标题+引导按钮",
          es.findChildren(QPushButton) == [btn] and es.layout() is not None)
    btn.click()
    check("空态引导按钮回调可触发", clicked == [1])
    from src.icons import pixmap_large
    pm = pixmap_large("store", 56)
    check("store 空态图标渲染非 null", not pm.isNull())
except Exception as e:  # noqa: BLE001
    check("离屏 Qt 判据可运行", False, repr(e))

print()
print("PASS %d / FAIL %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
