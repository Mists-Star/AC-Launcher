"""P1 复扫回归：degraded 启动结果从「死记录」到首页可见。

写入侧（main_window）、存储侧（last_session）、消费侧（home_summary）
三段都测，避免再出现「写入有测试、读取没人接」的假闭环。
物理探针只碰临时目录，不碰真实实例 / 网络 / 游戏进程。
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from src.core import home_summary as HS  # noqa: E402
from src.core import last_session  # noqa: E402
from src.core.mod_check import SEV_WARNING  # noqa: E402
from src.i18n import _STRINGS  # noqa: E402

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
    """粗略截出 def 正文（到下一个同缩进 def 为止），同名取最后一个。"""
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


class Inst:
    def __init__(self, root):
        self.id = "inst-degraded"
        self.name = "Test Instance"
        self.mc_dir = root
        self.root = root
        self.last_played = 0


# ── [1] 写入侧：reason 必须是本地化人读文案，不是机器枚举 ──────────
_done = func_body("main_window.py", "_on_launch_done")
# 判据只打在 record 调用块上：注释里提到旧实现、以及字典查找的
# `.get(str(degraded), ...)` 都是合法的，不能一刀切禁掉 str(degraded)。
_done_lines = [l for l in _done.splitlines()
               if not l.lstrip().startswith("#")]
_start = next((i for i, l in enumerate(_done_lines)
               if "last_session.record(" in l), len(_done_lines))
_record_block = "\n".join(_done_lines[_start:_start + 3])
check("1 写入侧不再把 str(degraded) 塞进 reason",
      "str(degraded)" not in _record_block
      and "_degraded_reason" in _record_block, _record_block)
check("1 两种已知降级原因各自映射文案",
      "_reason_key" in _done
      and "status.degraded.missing_libs" in _done
      and "status.degraded.repair_failed" in _done)
check("1 未知降级值有兜底文案", "status.degraded.generic" in _done)
check("1 仍按 degraded 写 outcome", '"degraded" if degraded else "ok"' in _done)

# ── [2] 存储契约：文档登记 + 真的能读写 ────────────────────────────
_ls_src = source("core/last_session.py")
check("2 last_session 文档登记 degraded 枚举",
      '"degraded"' in _ls_src.split('"""')[1])
check("2 文档明确禁止机器枚举 reason", "不得塞机器枚举" in _ls_src)

with tempfile.TemporaryDirectory(prefix="ac_degraded_") as td:
    _orig_dir = last_session.get_data_dir
    last_session.get_data_dir = lambda: td
    try:
        last_session.record("i-1", "degraded", "有游戏库未补齐")
        rec = last_session.load("i-1")
        check("2 degraded 写入后可读回",
              isinstance(rec, dict) and rec.get("outcome") == "degraded",
              str(rec))
        check("2 本地化 reason 原样保留",
              isinstance(rec, dict) and rec.get("reason") == "有游戏库未补齐",
              str(rec))
        check("2 记录带时间戳", isinstance(rec, dict) and rec.get("t", 0) > 0)

        last_session.record("i-2", "ok")
        check("2 正常启动仍记 ok",
              last_session.load("i-2").get("outcome") == "ok")
        check("2 无 reason 时为空串",
              last_session.load("i-2").get("reason") == "")

        # ── [3] 端到端：落盘 → 读回 → 首页产出一条提醒 ────────────
        inst = Inst(td)
        probs = HS.diagnose_instance(
            inst, findings=[], session=last_session.load("i-1"))
        check("3 degraded 产出首页问题", len(probs) == 1, str(probs))
        if probs:
            p = probs[0]
            check("3 kind 独立（不混进 failed）",
                  p.kind == "last_session_degraded", p.kind)
            check("3 文案 key 独立",
                  p.title_key == "home.attn.last_session_degraded",
                  p.title_key)
            check("3 严重级 = Warning", p.severity == SEV_WARNING, p.severity)
            check("3 reason 进 meta 供 t(**meta) 渲染",
                  p.meta.get("reason") == "有游戏库未补齐", str(p.meta))
            check("3 动作指向实例页", p.action == "instances", p.action)

        # meta 的 key 必须和文案占位符匹配，否则首页渲染会 KeyError / 漏字
        check("3 首页渲染用 meta 展开文案",
              "t(item.title_key, **(item.meta or {}))" in source("main_window.py"))
        check("3 带 reason 文案含 {reason} 占位符",
              "{reason}" in _STRINGS["zh-CN"]["home.attn.last_session_degraded"]
              and "{reason}" in _STRINGS["en-US"]["home.attn.last_session_degraded"])

        # summarize 纯函数：这条要真进 needs_attention
        summary = HS.summarize([inst], {"inst-degraded": probs})
        check("3 degraded 进入首页 needs_attention",
              any(a.kind == "last_session_degraded"
                  for a in summary.needs_attention),
              str(summary.needs_attention))
    finally:
        last_session.get_data_dir = _orig_dir

# ── [4] 无 reason / 老 outcome 不回归 ──────────────────────────────
with tempfile.TemporaryDirectory(prefix="ac_degraded_") as td:
    inst = Inst(td)

    def _prob(session):
        return HS.diagnose_instance(inst, findings=[], session=session)

    p = _prob({"outcome": "degraded"})
    check("4 无 reason 用 generic 文案",
          len(p) == 1 and p[0].title_key == "home.attn.last_session_degraded_generic",
          str(p))
    check("4 generic 无 reason meta",
          not p[0].meta.get("reason") if p else False)

    for outcome in ("failed", "crashed"):
        p = _prob({"outcome": outcome, "reason": "exit 1"})
        check("4 %s 仍走原 failed 文案" % outcome,
              len(p) == 1 and p[0].kind == "last_session_failed"
              and p[0].title_key == "home.attn.last_session_failed", str(p))

    for outcome in ("ok", "starting", "", None):
        p = _prob({"outcome": outcome})
        check("4 %r 不产出会话问题" % outcome,
              not any(x.kind.startswith("last_session") for x in p), str(p))

# ── [5] i18n 中英齐备 ─────────────────────────────────────────────
_KEYS = (
    "home.attn.last_session_degraded",
    "home.attn.last_session_degraded_generic",
    "status.degraded.missing_libs",
    "status.degraded.repair_failed",
    "status.degraded.generic",
)
for _k in _KEYS:
    check("5 zh 有 %s" % _k,
          bool(_STRINGS["zh-CN"].get(_k)))
    check("5 en 有 %s" % _k,
          bool(_STRINGS["en-US"].get(_k)))
check("5 中英文案不相同（不是漏翻译）",
      all(_STRINGS["zh-CN"][k] != _STRINGS["en-US"][k] for k in _KEYS))

print("-" * 60)
print("通过 %d / 失败 %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
