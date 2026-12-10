"""第 3 批「本地化表现」回归（功能/美术横向审查 §四）。

判据：英文模式下实例卡/版本卡/新建向导无中文残留（原版/快照/正式版），
i18n zh/en parity 保持；切语言立即生效（不重启、不缓存 import 期值）。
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


i18n_src = source("i18n.py")

# ── 1. 写死中文已从常量表移除 ──────────────────────────────────────────
check("LOADER_NAMES 不再写死「原版」",
      '"vanilla": "原版"' not in i18n_src)
check("VERSION_TYPE_NAMES 不再写死「正式版/快照」",
      '"release": "正式版"' not in i18n_src and
      '"snapshot": "快照"' not in i18n_src)
check("品牌名（Fabric/Forge/Beta）仍保留兜底",
      '"fabric": "Fabric"' in i18n_src and
      '"old_beta": "Beta"' in i18n_src)

# ── 2. 需翻译项走 t() 键、调用期查表 ───────────────────────────────────
check("loader/version 映射表存在",
      "_LOADER_T_KEYS = {\"vanilla\": \"loader.name.vanilla\"}" in i18n_src
      and '"release": "version_type.release"' in i18n_src)
check("loader_name 调用期查 t()（非 import 期）",
      "def loader_name" in i18n_src and "return t(key)" in i18n_src)
check("version_type_name 调用期查 t()",
      "def version_type_name" in i18n_src and
      i18n_src.count("return t(key)") >= 2)

# ── 3. 双语对齐 + 即时切换 ─────────────────────────────────────────────
sys.path.insert(0, os.path.join(ROOT, "src"))
from src import i18n  # noqa: E402

z = set(i18n._STRINGS["zh-CN"])
e = set(i18n._STRINGS["en-US"])
check("zh/en 键集合完全一致", z == e,
      "zh-only %s en-only %s" % (sorted(z - e)[:3], sorted(e - z)[:3]))

for k in ("loader.name.vanilla", "version_type.release",
          "version_type.snapshot"):
    for lang in ("zh-CN", "en-US"):
        i18n.set_language(lang)
        check("%s 有译文 %s" % (lang, k), i18n.t(k) != k)

i18n.set_language("zh-CN")
zh_vals = (i18n.loader_name("vanilla"), i18n.version_type_name("release"),
           i18n.version_type_name("snapshot"))
i18n.set_language("en-US")
en_vals = (i18n.loader_name("vanilla"), i18n.version_type_name("release"),
           i18n.version_type_name("snapshot"))
check("切语言即时生效：原版/正式版/快照 → Vanilla/Release/Snapshot",
      zh_vals == ("原版", "正式版", "快照")
      and en_vals == ("Vanilla", "Release", "Snapshot"),
      "%s -> %s" % (zh_vals, en_vals))
check("品牌名不受语言影响",
      i18n.loader_name("fabric") == "Fabric"
      and i18n.version_type_name("old_beta") == "Beta")
check("未知 id 原样返回（不抛错）",
      i18n.loader_name("custom_mod") == "custom_mod"
      and i18n.version_type_name("unknown") == "unknown")

# ── 4. 英文模式无中文残留（走真实函数而非硬编码比对） ──────────────────
i18n.set_language("en-US")
all_loader_names = [i18n.loader_name(x) for x in (
    "vanilla", "fabric", "forge", "quilt", "neoforge", "liteloader",
    "legacyfabric", "cleanroom", "optifine", "labymod")]
all_type_names = [i18n.version_type_name(x) for x in (
    "release", "snapshot", "old_beta", "old_alpha")]


def has_cjk(s):
    return any("\u4e00" <= ch <= "\u9fff" for ch in s)


check("英文模式 10 个 loader 名无中文",
      not any(has_cjk(x) for x in all_loader_names), str(all_loader_names))
check("英文模式 4 个版本类型名无中文",
      not any(has_cjk(x) for x in all_type_names), str(all_type_names))

# ── 5. UI 层：切语言后版本卡 tag 真重渲染（不是只改函数） ──────────────
pb_src = source("pages_browse.py")
check("版本页 retranslate 会重建卡片（_apply_filter 而非增量 _render_slice）",
      "if getattr(self, \"_all_members\", None):" in pb_src and
      pb_src.index("self._apply_filter()", pb_src.index("def retranslate_ui")) >
      pb_src.index("def retranslate_ui"))

try:
    from PySide6.QtWidgets import QApplication, QLabel
    app = QApplication.instance() or QApplication([])
    from src.pages_browse import VersionsPage
    vp = VersionsPage()
    vp._versions = [
        {"id": "v1", "type": "release", "releaseTime": "2024-01-01",
         "url": "x", "sha1": "y"},
        {"id": "v2", "type": "snapshot", "releaseTime": "2024-01-02",
         "url": "x", "sha1": "y"},
    ]
    vp._on_loaded((None, vp._versions))

    def tag_texts():
        return [w.text() for w in vp._content.findChildren(QLabel)
                if w.text() in ("正式版", "快照", "Release", "Snapshot")]

    i18n.set_language("zh-CN")
    vp.retranslate_ui()
    zh_tags = tag_texts()
    i18n.set_language("en-US")
    vp.retranslate_ui()
    en_tags = tag_texts()
    check("版本卡 tag 随语言切换：正式版/快照 → Release/Snapshot",
          zh_tags == ["正式版", "正式版", "快照"]
          and en_tags == ["Release", "Snapshot"],
          "%s -> %s" % (zh_tags, en_tags))
    check("切英文后版本卡无中文残留",
          not any(has_cjk(x) for x in en_tags), str(en_tags))
except Exception as e:  # noqa: BLE001
    check("版本卡 UI 切语言判据可运行", False, repr(e))

i18n.set_language("zh-CN")

print()
print("PASS %d / FAIL %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
