"""第 2 批「导航层级」回归（功能/美术横向审查 §四）。

判据：真机扫视能一眼分出分组；展开态分组标题分隔线+字距，折叠图标态
也保持分组信号；切换语言/主题/折叠态后行映射仍正确、无分隔行占 key。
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


th = source("theme.py")
mw = source("main_window.py")

# ── 1. 展开态：分组标题分隔线 + 字距 ───────────────────────────────────
check("分组标题 QSS 有 border-top 分隔线",
      '[cls="nav-group"]' in th and
      'border-top: 1px solid $border_light;' in
      th[th.index('[cls="nav-group"]'):th.index('[cls="nav-group"]') + 400])
check("分组标题字距加大（≥2px）",
      "letter-spacing: 2px;" in
      th[th.index('[cls="nav-group"]'):th.index('[cls="nav-group"]') + 400])
check("padding 与新线/字距匹配（top 11px）",
      "padding: 11px 0 4px 18px;" in th)

# ── 2. 分组 header 高度容纳分隔线 ──────────────────────────────────────
check("分组 header sizeHint 加高到 32px",
      mw.count("hdr.setSizeHint(QSize(0, 32))") == 2)
check("没有旧的 26px 残留", "hdr.setSizeHint(QSize(0, 26))" not in mw)

# ── 3. 折叠图标态：分组分隔行 ──────────────────────────────────────────
check("折叠 delegate 定义了分隔行高度", "SEP_H = 12" in mw)
check("折叠态在带标题分组前插分隔行",
      "if icons_only and group_title is not None and gi > 0:" in mw)
check("分隔行不可选中（NoItemFlags）",
      "sep.setFlags(Qt.NoItemFlags)" in mw)
check("分隔行不占 key 映射（在 _nav_row_map 赋值前 addItem）",
      mw.index("sep.setFlags(Qt.NoItemFlags)") <
      mw.index("self._nav_row_map[nav.count() - 1] = key",
               mw.index("for gi, (group_title, items)"))
      )
check("delegate 对分隔行只画细线不画背景",
      'if opt.text == "\\u0000sep":' in mw and
      "painter.drawLine(QPointF(r.x() + 16, y)" in mw)
check("sizeHint 按角色识别分隔行",
      'index.data(Qt.DisplayRole) == "\\u0000sep"' in mw)

# ── 4. 真实 Qt 构造判据（离屏） ────────────────────────────────────────
try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import (
        QApplication, QListWidget, QListWidgetItem, QStyleOptionViewItem)
    from PySide6.QtCore import Qt
    app = QApplication.instance() or QApplication([])
    from src.main_window import (_IconNavDelegate, NAV_GROUPS,
                                 _nav_item_icon)

    # 模拟折叠态 _populate_ac_nav 的分组插入逻辑
    nav = QListWidget()
    nav.setObjectName("ac-nav")
    d = _IconNavDelegate(nav)
    nav.setItemDelegate(d)
    row_map = {}
    sep_rows = []
    for gi, (gt, items) in enumerate(NAV_GROUPS):
        if gt is not None and gi > 0:
            sep = QListWidgetItem("\u0000sep")
            sep.setFlags(Qt.NoItemFlags)
            nav.addItem(sep)
            sep_rows.append(nav.count() - 1)
        for lbl_key, key in items:
            it = QListWidgetItem(_nav_item_icon(key, 22), "")
            nav.addItem(it)
            row_map[nav.count() - 1] = key

    titled = sum(1 for g, _ in NAV_GROUPS if g is not None)
    # NAV_GROUPS[0] 是无标题的 home 主项（gi=0 不插），其余 5 个带标题组 gi 均 >0
    check("折叠态分隔行数 = 带标题分组数",
          len(sep_rows) == titled, "got %d / titled %d" % (len(sep_rows), titled))
    check("分隔行未占用 key 映射",
          all(r not in row_map for r in sep_rows))
    check("所有导航 key 仍可达",
          set(row_map.values()) ==
          {k for _, items in NAV_GROUPS for _, k in items})
    sep_h = d.sizeHint(QStyleOptionViewItem(),
                       nav.model().index(sep_rows[0], 0)).height()
    item_h = d.sizeHint(QStyleOptionViewItem(),
                        nav.model().index(0, 0)).height()
    check("分隔行高度 12、普通项 48", sep_h == 12 and item_h == 48,
          "%d/%d" % (sep_h, item_h))
except Exception as e:  # noqa: BLE001
    check("离屏导航构造判据可运行", False, repr(e))

print()
print("PASS %d / FAIL %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
