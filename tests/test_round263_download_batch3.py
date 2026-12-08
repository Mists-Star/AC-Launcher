"""代码级差异第 3 批（下载口径统一）回归：UA / .part sha1 / 低速窗口 /
CF 取消链 / HTML 魔数 / 429 Retry-After。

物理探针用假 requests 响应对象，不联网、不碰真实用户文件。
sha512 + size 因需动核心签名且边际收益低，不在本批（见 punchlist §四十九）。
"""
import os
import sys
import tempfile
import time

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


# ── 1. UA 统一 ─────────────────────────────────────────────────────────
from src.brand import USER_AGENT  # noqa: E402

check("UA 是可识别的 AC-Launcher 串",
      USER_AGENT.startswith("AC-Launcher/") and "+" in USER_AGENT, USER_AGENT)
check("UA 含项目地址", "github.com/Mists-Star/AC-Launcher" in USER_AGENT)
check("UA 带版本号", "1.0.0-beta" in USER_AGENT)

for path in ("net_api.py", "core/auth.py", "core/install.py",
             "async_image.py", "skins.py", "core/easytier.py"):
    check("%s 不再有泛化 MC-Launcher UA" % path,
          "MC-Launcher/0.1" not in source(path))
check("brand.py 是 UA 单一来源",
      source("brand.py").count("USER_AGENT =") >= 1)
check("mcmod 浏览器 UA 保留（特例，不是 API 客户端）",
      "Mozilla/5.0" in source("net_api.py"))

# ── 2. mirror 分片下载传 expected_sha1（.part 阶段校验） ────────────────
mirror_src = source("core/mirror.py")
check("mirror 分片下载传 expected_sha1",
      "expected_sha1=sha1 or \"\"" in mirror_src)
check("mirror 仍在 replace 后保留兜底校验",
      "checksum = get_sha1_hash(path)" in mirror_src)

# ── 3. 低速窗口滚动 ────────────────────────────────────────────────────
check("低速窗口命中后重置 win_start",
      "win_start = now" in mirror_src and "win_bytes = 0" in mirror_src)
check("低速判据用当前窗口 elapsed 而非累计",
      "elapsed = now - win_start" in mirror_src)

# ── 4. CF 整合包取消链 ─────────────────────────────────────────────────
mi_src = source("modpack_import.py")
check("CF progress 返回值被消费（False 取消）",
      "is False:" in mi_src and "cancelled = True" in mi_src)
check("取消时调用 BatchDownloader.cancel()", "dl.cancel()" in mi_src)
check("取消后抛错回滚（不伪装成功）",
      "if cancelled:" in mi_src and "raise NetError" in mi_src)
check("取消文案走 i18n 不泄漏英文",
      't("modpack.import_cancelled")' in mi_src)
check("i18n 取消文案中英齐",
      '"modpack.import_cancelled"' in source("i18n.py"))

# BatchDownloader.cancel 语义（真实类）
from src.batch_download import BatchDownloader, BatchItem  # noqa: E402

ran = []
b = BatchDownloader([BatchItem(name="a", task=lambda: ran.append(1))])
b.cancel()
b.start(); b.join()
check("BatchDownloader.cancel 后任务不执行", ran == [])

# ── 5. HTML 魔数双重判据 ───────────────────────────────────────────────
from src import net_api  # noqa: E402

check("HTML 魔数 + text/html → 判 HTML",
      net_api._looks_like_html(b"<!DOCTYPE html><html>x", True))
check("HTML 魔数但非 text/html → 不误伤",
      not net_api._looks_like_html(b"<!DOCTYPE html><html>x", False))
check("text/html 但 jar 魔数 → 不误伤",
      not net_api._looks_like_html(b"PK\x03\x04xxxx", True))
check("空白前缀 HTML 也能识别",
      net_api._looks_like_html(b"  \n<html>x", True))

# 物理探针：假 200 + HTML 响应 → .part 不落盘、抛瞬时错误
class _FakeResp:
    def __init__(self, body, headers, status=200):
        self.status_code = status
        self.headers = headers
        self._body = body
        self.closed = False

    def iter_content(self, size):
        for i in range(0, len(self._body), size):
            yield self._body[i:i + size]

    def close(self):
        self.closed = True

    def raise_for_status(self):
        return None


def probe_html():
    td = tempfile.mkdtemp(prefix="achtml_")
    dest = os.path.join(td, "bad.jar")
    part = dest + ".part"
    resp = _FakeResp(b"<!DOCTYPE html><html>502 Bad Gateway</html>",
                     {"Content-Type": "text/html; charset=utf-8",
                      "Content-Length": "40"})
    old = net_api.requests.get
    net_api.requests.get = lambda *a, **k: resp
    try:
        try:
            net_api._download_once("http://x/bad.jar", dest, part,
                                   resume=False)
            return "NO_ERROR", os.path.exists(part), os.path.exists(dest)
        except net_api._TransientDownloadError:
            return "TRANSIENT", os.path.exists(part), os.path.exists(dest)
    finally:
        net_api.requests.get = old


kind, part_left, dest_left = probe_html()
check("200 HTML 页抛瞬时错误（让上层换源重试）", kind == "TRANSIENT", kind)
check("200 HTML 页不落盘 .part", not part_left)
check("200 HTML 页不转正为 jar", not dest_left)

# 真二进制（PK 魔数 + 错误 Content-Type）应正常落盘
def probe_binary():
    td = tempfile.mkdtemp(prefix="acbin_")
    dest = os.path.join(td, "ok.jar")
    part = dest + ".part"
    body = b"PK\x03\x04" + b"X" * 100
    resp = _FakeResp(body, {"Content-Type": "text/html",
                            "Content-Length": str(len(body))})
    old = net_api.requests.get
    net_api.requests.get = lambda *a, **k: resp
    try:
        net_api._download_once("http://x/ok.jar", dest, part, resume=False)
        return open(dest, "rb").read()
    finally:
        net_api.requests.get = old


check("真 jar（PK 魔数）不被 HTML 检测误删",
      probe_binary() == b"PK\x03\x04" + b"X" * 100)


def probe_html_on_200_resume():
    """续传中服务器不认 Range 回 200 HTML → mode=wb 从头写，仍须检测。"""
    td = tempfile.mkdtemp(prefix="achtml2_")
    dest = os.path.join(td, "y.jar")
    part = dest + ".part"
    with open(part, "wb") as f:
        f.write(b"PK\x03\x04" + b"X" * 50)  # 已有半截 .part
    resp = _FakeResp(b"<!DOCTYPE html><html>502</html>",
                     {"Content-Type": "text/html", "Content-Length": "30"})
    old = net_api.requests.get
    net_api.requests.get = lambda *a, **k: resp
    try:
        try:
            net_api._download_once("http://x/y.jar", dest, part, resume=True)
            return "NO_ERROR", open(part, "rb").read() if os.path.exists(part) else b""
        except net_api._TransientDownloadError:
            return "TRANSIENT", open(part, "rb").read() if os.path.exists(part) else b""
    finally:
        net_api.requests.get = old


kind2, part_data2 = probe_html_on_200_resume()
check("续传遇 200 HTML 仍判瞬时错误（mode=wb 路径）",
      kind2 == "TRANSIENT", kind2)
check("续传遇 200 HTML 保留有效断点 .part（未被 HTML 覆盖）",
      part_data2 == b"PK\x03\x04" + b"X" * 50, part_data2[:20])

# ── 6. 429 Retry-After ─────────────────────────────────────────────────
check("Retry-After 秒数解析", net_api._retry_after_seconds("3") == 3.0)
check("Retry-After 上限 20s", net_api._retry_after_seconds("999") == 20.0)
check("Retry-After 非法值默认 5s", net_api._retry_after_seconds("abc") == 5.0)
check("Retry-After HTTP-date 过期钳制到 0",
      net_api._retry_after_seconds("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0)

rl = net_api._RateLimited("429", 3)
check("_RateLimited 是可重试的瞬时错误",
      isinstance(rl, net_api._TransientDownloadError) and rl.wait_seconds == 3)
check("_RateLimited 等待时间钳制",
      net_api._RateLimited("429", 999).wait_seconds == 20)


def probe_429():
    td = tempfile.mkdtemp(prefix="ac429_")
    dest = os.path.join(td, "x.jar")
    part = dest + ".part"
    resp = _FakeResp(b"", {"Retry-After": "0"}, status=429)
    old = net_api.requests.get
    net_api.requests.get = lambda *a, **k: resp
    try:
        try:
            net_api._download_once("http://x/x.jar", dest, part, resume=False)
            return "NO_ERROR"
        except net_api._RateLimited as e:
            return "RATE_LIMITED:%s" % e.wait_seconds
    finally:
        net_api.requests.get = old


check("429 抛 _RateLimited 而非确定性失败",
      probe_429() == "RATE_LIMITED:0.0", probe_429())
check("429 在自有下载器有单列分支",
      "if r.status_code == 429:" in source("net_api.py"))

print()
print("PASS %d / FAIL %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
