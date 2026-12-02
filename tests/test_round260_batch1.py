"""round-260 批次1 回归：竞态四连 + 主题快照残留。

1. store_detail 分页请求 gen 守卫（迟到响应不覆盖新筛选列表）
2. pages_browse 下载元数据 per-worker 快照（A/B 并发不串台）
3. downloader.shutdown 覆盖在途任务（线程中断请求也进 cancel 判据）
4. _guard_running 拦截正在下载/安装的实例删除
5. fix_feedback 主题色运行时读取 + 现存反馈条随主题重刷
"""
import ast
import os
import queue
import sys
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


def code_lines(text):
    return "\n".join(l for l in text.splitlines()
                     if not l.strip().startswith("#"))


class _FakeWidget:
    def setVisible(self, _on):
        pass

    def setEnabled(self, _on):
        pass

    def setText(self, _text):
        pass


print("== 1. store_detail 分页 gen ==")
sd_src = src("store_detail.py")
check("初始化 _versions_gen", "self._versions_gen = 0" in sd_src)
fetch = code_lines(func("store_detail.py", "_fetch_page"))
check("每次请求递增代次", "self._versions_gen += 1" in fetch)
check("on_ok/on_err 都按 gen 丢弃",
      fetch.count("if g != self._versions_gen:") == 2)

import src.store_detail as sdmod  # noqa: E402

created = []


class _Signal:
    def __init__(self):
        self.cbs = []

    def connect(self, cb):
        self.cbs.append(cb)


class _FakeWorker:
    def __init__(self, *_a, **_k):
        self.finished = _Signal()
        self.error = _Signal()
        created.append(self)

    def start(self):
        pass


_old_worker = sdmod.Worker
_old_read = sdmod._cache_read
_old_write = sdmod._cache_write
ready = []
fake = types.SimpleNamespace(
    _card={"source": "modrinth", "project_id": "p1"},
    _ck="cache-key", _versions=[], _versions_gen=0, _deps=[], _workers=[],
    _offset=0, _has_more=False, more_btn=_FakeWidget(),
    _track=lambda w: None, _server_filters=lambda: ("", ""),
    _on_versions_ready=lambda appending: ready.append(appending),
)
try:
    sdmod.Worker = _FakeWorker
    sdmod._cache_read = lambda *_a: None
    sdmod._cache_write = lambda *_a: None
    sdmod.StoreDetailPanel._fetch_page(fake, 0, False)
    cb_old = created[-1].finished.cbs[0]
    sdmod.StoreDetailPanel._fetch_page(fake, 0, False)
    cb_new = created[-1].finished.cbs[0]
    cb_new([{"id": "new"}])
    cb_old([{"id": "old"}])
    check("迟到分页响应不覆盖新列表",
          [v["id"] for v in fake._versions] == ["new"], str(fake._versions))
    check("迟到响应不触发二次 ready", len(ready) == 1, str(ready))
finally:
    sdmod.Worker = _old_worker
    sdmod._cache_read = _old_read
    sdmod._cache_write = _old_write

print("== 2. pages_browse 下载元数据快照 ==")
pb_src = src("pages_browse.py")
check("finished 回调按闭包捕获快照",
      "lambda p, m=meta, mf=manifest" in pb_src)
check("_on_mod_downloaded 接受快照参数",
      "def _on_mod_downloaded(self, p, meta=None, manifest=None)" in pb_src)
check("只清属于本次下载的槽位",
      "is meta" in func("pages_browse.py", "_on_mod_downloaded")
      and "is manifest" in func("pages_browse.py", "_on_mod_downloaded"))

import src.pages_browse as pbmod  # noqa: E402
import src.core.mod_sources as msmod  # noqa: E402

meta_a = {"inst": "I_A", "slug": "slug-a", "project_id": "pid-a",
          "title": "A", "source": "curseforge"}
meta_b = {"inst": "I_B", "slug": "slug-b", "project_id": "pid-b",
          "title": "B", "source": "modrinth"}
mf_a = [{"filename": "a.jar", "project_id": "pid-a"}]
mf_b = [{"filename": "b.jar", "project_id": "pid-b"}]
page = types.SimpleNamespace(
    _dl_bar=_FakeWidget(), _dl_speed=_FakeWidget(), status=_FakeWidget(),
    _dl_meta=meta_b, _dl_manifest=mf_b,
)
records = []
_old_record = msmod.record
try:
    msmod.record = lambda inst, entries: records.append((inst, entries))
    pbmod.StorePage._on_mod_downloaded(page, "a.jar", meta_a, mf_a)
    check("A 迟到完成用自己的 slug/source",
          records and records[0][1][0]["slug"] == "slug-a"
          and records[0][1][0]["source"] == "curseforge", str(records))
    check("A 完成不清掉在途 B 的快照",
          page._dl_meta is meta_b and page._dl_manifest is mf_b)
finally:
    msmod.record = _old_record

print("== 3. downloader 在途取消 ==")
import src.downloader as dlmod  # noqa: E402

worker = dlmod._QueueWorker(queue.Queue())
task = dlmod.DownloadTask("https://example.invalid/a", "a.jar")
worker._active.append(task)
worker.cancel_active()
check("cancel_active 置位在途任务", task.cancelled)
shutdown = code_lines(func("downloader.py", "shutdown"))
check("shutdown 调用 cancel_active", "w.cancel_active()" in shutdown)
run_code = code_lines(func("downloader.py", "run"))
check("cancel 判据含线程中断请求",
      "w.isInterruptionRequested()" in run_code)

print("== 4. 删除下载中实例拦截 ==")
pi_src = src("pages_instances.py")
guard = func("pages_instances.py", "_guard_running")
check("守卫查 _dl_workers", "_dl_workers" in guard)
check("守卫查 _dl_stopping", "_dl_stopping" in guard)

import src.pages_instances as pimod  # noqa: E402
from src.i18n import t, _STRINGS  # noqa: E402

check("下载中删除文案中英齐",
      _STRINGS["zh-CN"].get("instances.delete_while_downloading")
      and _STRINGS["en-US"].get("instances.delete_while_downloading"))


class _Owner:
    def __init__(self, win):
        self._win = win

    def window(self):
        return self._win


warned = []
_old_warn = pimod.warn
try:
    pimod.warn = lambda *_a, **_k: warned.append(_a)
    win = types.SimpleNamespace(_game_procs={}, _dl_workers={"i1": object()},
                                _dl_stopping={})
    owner = _Owner(win)
    check("下载中被拦",
          pimod.InstancesPage._guard_running(owner, "i1") is True
          and "下载" in warned[-1][2], str(warned))
    win._dl_workers = {}
    win._dl_stopping = {"i1": object()}
    check("停止收尾中也被拦",
          pimod.InstancesPage._guard_running(owner, "i1") is True)
    win._dl_stopping = {}
    check("无下载无游戏不误拦",
          pimod.InstancesPage._guard_running(owner, "i1") is False)
finally:
    pimod.warn = _old_warn

print("== 5. fix_feedback 主题快照 ==")
ff_src = src("fix_feedback.py")
check("模块级快照已移除", "_TONE_COLOR = {" not in ff_src)
check("提供运行时取色函数", "def _tone_color" in ff_src)

import src.fix_feedback as ffmod  # noqa: E402
from src.theme import COLORS, _theme_mode, set_theme_mode  # noqa: E402

orig_mode = _theme_mode
try:
    set_theme_mode("light")
    light_info = ffmod._tone_color("info")
    check("info 色取自当前 COLORS", light_info == COLORS.get("text_sub"))
    bar = ffmod.FeedbackBar(None)
    bar.show_message("test", "info")
    before = bar.styleSheet()
    set_theme_mode("dark")
    dark_info = ffmod._tone_color("info")
    check("切主题后取色变化",
          dark_info != light_info and dark_info == COLORS.get("text_sub"))
    check("现存反馈条随主题重刷", bar.styleSheet() != before)
    check("固定语义色不随主题漂移", ffmod._tone_color("warn") == "#F59E0B")
finally:
    set_theme_mode(orig_mode)
    try:
        bar.deleteLater()
    except Exception:
        pass

print("\n%d PASS / %d FAIL" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
