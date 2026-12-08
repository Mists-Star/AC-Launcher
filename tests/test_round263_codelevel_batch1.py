"""代码级差异审查第 1 批回归：错位 206 / AC 切语言回首页 / UI 机器枚举。

P0 用假 206 响应的物理探针（真的走 _resume_mll_download 落盘），
其余用源码判据 + i18n 真值检查。不碰真实实例 / 网络 / 游戏进程。
"""
import os
import sys
import tempfile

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


def func_body(path, name):
    """粗略截出最后一个同名 def 的正文（main_window 有两个 retranslate_ui）。"""
    lines = source(path).splitlines()
    starts = [i for i, l in enumerate(lines) if l.strip().startswith("def " + name)]
    start = starts[-1]
    indent = len(lines[start]) - len(lines[start].lstrip())
    out = []
    for l in lines[start + 1:]:
        if l.strip() and not l.startswith(" " * (indent + 1)):
            break
        out.append(l)
    return "\n".join(out)


# ── P0：假 206 错位拼接物理探针 ──────────────────────────────────────────
class _FakeResp:
    def __init__(self, body: bytes, headers: dict, status: int = 206):
        self.status_code = status
        self.headers = headers
        self._body = body
        self.closed = False

    def iter_content(self, chunk_size):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i:i + chunk_size]

    def close(self):
        self.closed = True


class _FakeSession:
    def __init__(self, resp):
        self.resp = resp
        self.req_headers = None

    def get(self, url, stream=True, headers=None):
        self.req_headers = headers
        return self.resp


def probe_fake_206():
    from src.core import mirror
    td = tempfile.mkdtemp(prefix="ac206_")
    path = os.path.join(td, "fake.jar")
    part = path + ".part"
    # 本地已有 50 字节陈旧 .part（上次断点残留）
    stale = b"A" * 50
    with open(part, "wb") as f:
        f.write(stale)
    # 服务器无视 Range，回从 0 开始的 100 字节，但谎称 206
    body = bytes(range(100))
    sess = _FakeSession(_FakeResp(body, {"Content-Range": "bytes 0-99/200"}))
    old_ctx = mirror.active_context
    mirror.active_context = lambda: None
    try:
        mirror._resume_mll_download(
            "https://example.invalid/fake.jar", path,
            callback={}, sha1=None, session=sess,
            minecraft_directory=None, overwrite=False)
    finally:
        mirror.active_context = old_ctx
    with open(path, "rb") as f:
        landed = f.read()
    return stale, body, landed


stale, body, landed = probe_fake_206()
check("P0 假206 落盘不是「陈旧.part + 完整body」的错位拼接（长度）",
      len(landed) == len(body),
      "landed=%d body=%d stale=%d" % (len(landed), len(body), len(stale)))
check("P0 假206 落盘内容等于服务器从头返回的 body",
      landed == body,
      "landed[:8]=%r body[:8]=%r" % (landed[:8], body[:8]))
check("P0 起点校验复用 net_api._parse_content_range",
      "_parse_content_range" in func_body("core/mirror.py", "_resume_mll_download"))

# 真 206（起点吻合）仍应正常续传：本地 50 字节 + 服务器 bytes 50-99 → 100 字节
def probe_real_206():
    from src.core import mirror
    td = tempfile.mkdtemp(prefix="ac206ok_")
    path = os.path.join(td, "ok.jar")
    part = path + ".part"
    head = bytes(range(50))
    with open(part, "wb") as f:
        f.write(head)
    tail = bytes(range(50, 100))
    sess = _FakeSession(_FakeResp(
        tail, {"Content-Range": "bytes 50-99/100"}))
    old_ctx = mirror.active_context
    mirror.active_context = lambda: None
    try:
        mirror._resume_mll_download(
            "https://example.invalid/ok.jar", path,
            callback={}, sha1=None, session=sess,
            minecraft_directory=None, overwrite=False)
    finally:
        mirror.active_context = old_ctx
    with open(path, "rb") as f:
        return f.read()


check("P0 真206（起点吻合）仍正常续传拼成完整 100 字节",
      probe_real_206() == bytes(range(100)))

# ── AC 布局切语言回首页 ──────────────────────────────────────────────────
retranslate = func_body("main_window.py", "retranslate_ui")
check("AC 切语言：不再无条件 setCurrentIndex(0)",
      "self.stack.setCurrentIndex(0)" not in retranslate)
check("AC 切语言：重建前保存当前页 key",
      "saved_key = self._nav_row_map.get(self.nav.currentRow())" in retranslate)
check("AC 切语言：重建后按 key 恢复 nav row",
      "self.nav.setCurrentRow(self._nav_row(saved_key))" in retranslate)
check("AC 切语言：重建后按 key 恢复 stack",
      "self.stack.setCurrentIndex(idx if idx is not None else 0)" in retranslate)

# ── UI 机器枚举清除 ─────────────────────────────────────────────────────
dd_source = source("diagnostics_dialog.py")
check("体检错误条不再硬编码英文",
      '"Diagnostics error: "' not in dd_source)
check("体检错误条走 t() 文案键",
      't("diag.error_banner", err=err)' in dd_source)

mw_source = source("main_window.py")
check("崩溃详情不再原样输出 kind 枚举",
      '"kind: %s" % _diag["kind"]' not in mw_source)
check("崩溃详情用 crash.kind.<kind> 文案键",
      '"crash.kind." + _kind' in mw_source)
check("崩溃详情未知 kind 兜底本地化结论",
      't("crash.kind.fatal_exception")' in mw_source)

# ── i18n：中英对称 + 新键真实存在 ───────────────────────────────────────
from src.i18n import _STRINGS, set_language, t  # noqa: E402

zh = _STRINGS["zh-CN"]
en = _STRINGS["en-US"]
for k in ("diag.error_banner", "exit.diag_kind"):
    check("i18n 中英均有 %s" % k,
          k in zh and k in en and bool(zh[k]) and bool(en[k]))
check("i18n diag.error_banner 含 {err} 占位符",
      "{err}" in zh["diag.error_banner"] and "{err}" in en["diag.error_banner"])

set_language("zh-CN")
check("中文模式崩溃结论为非英文源码名",
      t("exit.diag_kind") == "诊断结论"
      and t("crash.kind.mod_dep_missing") == "缺少模组依赖")
set_language("en-US")
check("英文模式崩溃结论为英文文案",
      t("exit.diag_kind") == "Diagnosis"
      and t("crash.kind.mod_dep_missing") == "Missing mod dependency")
set_language("zh-CN")

print()
print("PASS %d / FAIL %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
