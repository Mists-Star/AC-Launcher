"""round-256：版本库标签筛选 + 加载更多 + 切页残留回归。

用户实测两 symptom：
1. 点「远古」标签 → 页面空，却提示「加载更多（还有 807 个）」。
2. 点加载后切页 → 卡片重叠；数量与「全部」不符。

根因（探针复现）：
* 旧 ``_load_more`` 用 ``while _vbox.count(): takeAt()`` 掏空布局，却只对
  ``_more_btn`` 调 deleteLater —— 其余卡片脱离布局但仍挂在 content 上，
  切页回来叠在原地（实测 120 卡 → 61 个游离控件）。
* 过滤只隐藏已渲染卡片，而渲染按分组顺序（release/snapshot/legacy），
  远古排末尾 → 选中时前 60 张全是 release，可见 0 张却提示还有 N 个。

本测试用真实 Qt widget + 同步 worker，覆盖：
* 按筛选结果渲染第一页（远古立即可见）、按钮剩余数按筛选后计数
* 加载更多对称增删，零游离控件
* 反复切标签 12 次 + 搜索 → 零残留
* 切页 hide/show 后无叠影
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

app = QApplication.instance() or QApplication([])

FAILS: list[str] = []
COUNT = 0


def check(label, ok, extra=""):
    global COUNT
    COUNT += 1
    print("  %s %-58s %s" % ("OK  " if ok else "FAIL", label, extra))
    if not ok:
        FAILS.append(label)


# ── 离线假数据：50 release + 50 snapshot + 100 old_beta（= 远古） ──────
ALL = [
    {"id": "v%03d" % i,
     "type": "release" if i < 50 else ("snapshot" if i < 100 else "old_beta"),
     "releaseTime": "2026-01-01", "april": False}
    for i in range(200)
]

import src.net_api as na  # noqa: E402
na.fetch_versions = lambda: (None, ALL)

import src.pages_browse as pb  # noqa: E402


class _Sig:
    def __init__(self):
        self.slots = []

    def connect(self, fn):
        self.slots.append(fn)

    def emit(self, value):
        for fn in list(self.slots):
            fn(value)


class SyncWorker:
    """把异步 Worker 换同步，避免测试里等网络/线程。"""

    def __init__(self, fn, *a, **k):
        self.fn = fn
        self.finished = _Sig()
        self.error = _Sig()

    def start(self):
        try:
            self.finished.emit(self.fn())
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))


pb.Worker = SyncWorker
page = pb.VersionsPage()
page.show()
app.processEvents()
QTest.qWait(30)


def stats():
    in_layout = {
        w for w in (page._vbox.itemAt(i).widget()
                    for i in range(page._vbox.count())) if w
    }
    children = {c for c in page._content.children() if isinstance(c, QWidget)}
    visible = [w for w, _, _ in page._cards if w.isVisible()]
    more = page._more_btn.text() if getattr(page, "_more_btn", None) else None
    return len(page._cards), len(visible), len(children - in_layout), more


print("== 1. 初始渲染：只建第一页，计数正确 ==")
n, vis, orphan, more = stats()
check("首屏 60 张", n == 60, "cards=%d" % n)
check("无游离控件", orphan == 0, "orphan=%d" % orphan)
check("状态栏显示全部版本数", "200" in page.status.text(), page.status.text())
check("按钮剩余数 = 200-60", "140" in (more or ""), str(more))

print("== 2. 加载更多：卡片保留、只补增量、零游离 ==")
page._load_more()
app.processEvents()
n, vis, orphan, more = stats()
check("加载到 120 张", n == 120, "cards=%d" % n)
check("布局内控件数匹配（无叠影）", orphan == 0, "orphan=%d" % orphan)
check("按钮剩余数 = 200-120", "80" in (more or ""), str(more))

print("== 3. 选远古：直接渲染远古卡（不再空白） ==")
page._filter_key = "legacy"
page._apply_filter()
app.processEvents()
n, vis, orphan, more = stats()
check("远古第一页 60 张（不是 0）", n == 60 and vis == 60,
      "cards=%d visible=%d" % (n, vis))
check("渲染的确实都是远古分组",
      all(g == "legacy" for _, g, _ in page._cards))
check("剩余数按远古计数 = 100-60", "40" in (more or ""), str(more))
check("选远古后无游离控件", orphan == 0, "orphan=%d" % orphan)

print("== 4. 切页 hide/show 不重叠 ==")
page.hide()
app.processEvents()
page.show()
app.processEvents()
n, vis, orphan, more = stats()
check("hide/show 后仍 60 张可见", n == 60 and vis == 60,
      "cards=%d visible=%d" % (n, vis))
check("hide/show 后零游离控件", orphan == 0, "orphan=%d" % orphan)

print("== 5. 反复切标签 + 搜索：不泄漏、计数随筛选变化 ==")
for i in range(12):
    key = ["all", "release", "snapshot", "legacy"][i % 4]
    page._filter_key = key
    page._apply_filter()
    app.processEvents()
    if i % 3 == 0:
        page._load_more()
        app.processEvents()
n, vis, orphan, more = stats()
check("12 次切换后零游离控件", orphan == 0, "orphan=%d" % orphan)
check("12 次切换后卡片数受控", n <= 120, "cards=%d" % n)

page.search.setText("v19")
app.processEvents()
check("搜索防抖：立即输入尚未重建（不卡打字）", len(page._cards) == 60,
      "cards=%d" % len(page._cards))
QTest.qWait(150)  # 等 120ms 防抖到期
app.processEvents()
n, vis, orphan, more = stats()
check("搜索命中数正确（v190-v199 = 10）", n == 10 and vis == 10,
      "cards=%d visible=%d" % (n, vis))
check("搜索结果无需加载更多", more is None, str(more))
check("搜索后零游离控件", orphan == 0, "orphan=%d" % orphan)

print("== 6. 回到全部：数量恢复 ==")
page.search.clear()
page._version_search_timer.stop()  # 绕过防抖，直接重建
page._filter_key = "all"
page._apply_filter()
app.processEvents()
n, vis, orphan, more = stats()
check("全部恢复 60 张", n == 60 and vis == 60, "cards=%d visible=%d" % (n, vis))
check("按钮剩余数恢复 140", "140" in (more or ""), str(more))
check("全程零游离控件", orphan == 0, "orphan=%d" % orphan)

print("\nround-256 versions filter: %d checks, %d failed" % (COUNT, len(FAILS)))
if FAILS:
    for f in FAILS:
        print("  FAILED:", f)
    sys.stdout.flush()
    sys.exit(1)
print("ALL CHECKS PASSED（筛选可见 / 加载计数 / 切页零残留）")
sys.stdout.flush()
os._exit(0)
