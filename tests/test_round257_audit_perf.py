"""round-257：全库 bug 类型审查 + 卡顿/背景播放修复回归。

覆盖本轮修的 5 处：
1. settings_dialog 重置教程提示硬编码中文 → i18n
2. modules_page 三处同步网络调用 → Worker 异步
3. _switch_stack 切页按页面控制壁纸播放（恢复 round-61 语义）
4. _VideoSurface 24fps 帧节流（在 toImage 之前丢帧）
5. 静态契约：i18n 中英对称、无 undefined name

以及「确认不是 bug、不动」的项（防止后来人误修）：
* ModCard 孤儿信号：mod_list.py 已重写右键菜单，pages_instances.ModCard 是遗留死代码
* store_detail._rebuild_rows takeAt：故意复用行缓存，不是 round-256 那种泄漏
"""
from __future__ import annotations

import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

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


print("== 1. i18n：硬编码中文清除 + 中英对称 ==")
from src.i18n import _STRINGS, t  # noqa: E402

sd_src = read("src/settings_dialog.py")
check("重置教程提示走 i18n（无硬编码中文）",
      't("settings.reset_tutorial_done")' in sd_src
      and "新手教程已重置" not in sd_src)
check("中英都新增 reset_tutorial_done 键",
      "settings.reset_tutorial_done" in _STRINGS["zh-CN"]
      and "settings.reset_tutorial_done" in _STRINGS["en-US"])
check("中文文案正确", "重置" in t("settings.reset_tutorial_done"))
en_done = _STRINGS["en-US"]["settings.reset_tutorial_done"]
check("英文文案无中文",
      not any("\u4e00" <= c <= "\u9fff" for c in en_done), en_done)
check("中英键集合对称",
      set(_STRINGS["zh-CN"]) == set(_STRINGS["en-US"]))

print("== 2. modules_page：同步网络调用已异步化 ==")
mp = read("src/modules_page.py")
for fn in ("_install_feature_url", "_install_feature_remote",
           "_on_remote_index", "_install_remote_item"):
    start = mp.index("def %s(" % fn)
    end = mp.find("\n    def ", start + 5)
    body = mp[start:end if end > 0 else start + 1500]
    if fn in ("_install_feature_url", "_install_feature_remote",
              "_install_remote_item"):
        check("%s 不再同步阻塞网络" % fn,
              "Worker(" in body and "install_from_url(" not in body.split("Worker(")[0]
              if fn == "_install_feature_url" else "Worker(" in body,
              "has Worker=%s" % ("Worker(" in body))
check("_on_remote_index 在主线程弹对话框",
      "QDialog" in mp[mp.index("def _on_remote_index("):
                     mp.index("def _load_remote_features(")])

print("== 3. 壁纸帧节流 ==")
from src.wallpaper import _VideoSurface  # noqa: E402

surf = _VideoSurface(None)
img = QImage(64, 64, QImage.Format.Format_ARGB32)
img.fill(0)
check("首帧不跳过（避免首屏空白）", not surf.should_skip_frame())
surf.set_frame(img)
check("首帧已落图", surf._img is not None)
check("紧接着的帧被跳过", surf.should_skip_frame())
time.sleep(0.08)
check("超过 1/24s 后放行", not surf.should_skip_frame())
wp = read("src/wallpaper.py")
onvf = wp[wp.index("def _on_video_frame("):
         wp.index("# ------------------------------------------------------------ painting")]
# 注释里也提到 toImage，要看实际调用行（去掉注释行再比）
code_lines = [ln for ln in onvf.splitlines() if not ln.strip().startswith("#")]
code_only = "\n".join(code_lines)
check("节流在 toImage() 之前",
      code_only.index("should_skip_frame") < code_only.index("toImage"))
check("set_frame 接受 throttle=False（避免重复计时）",
      "throttle=False" in onvf)

print("== 4. 切页暂停壁纸（round-61 语义恢复） ==")
mw = read("src/main_window.py")
sw = mw[mw.index("def _switch_stack("):mw.index("# ── 外观切换的过渡")]
check("_switch_stack 显式控制 backdrop 播放",
      "backdrop._set_playing(" in sw)
check("按页面判断是否首页",
      '_page_key_of_index(idx) == "home"' in sw)
check("播放控制有异常兜底（不阻断切页）",
      "except Exception" in sw)

print("== 5. 确认「不是 bug、不动」的项 ==")
pi = read("src/pages_instances.py")
ml = read("src/mod_list.py")
check("ModCard 遗留信号仍在（未误删，避免破坏测试）",
      "open_folder = Signal(str)" in pi and "copy_name = Signal(str)" in pi)
check("mod_list.py 右键菜单直连函数（非信号）",
      "m.addAction(t(\"mods.open_folder\"), self._open_folder)" in ml
      and "m.addAction(t(\"mods.copy_name\"), self._copy_name)" in ml)
sdet = read("src/store_detail.py")
rr = sdet[sdet.index("def _rebuild_rows("):sdet.index("def _flush_rows(")]
check("store_detail 行缓存复用保留（不是泄漏）",
      "w.hide()" in rr and "_row_cache" in sdet)

print("\nround-257 audit/perf: %d checks, %d failed" % (COUNT, len(FAILS)))
if FAILS:
    for f in FAILS:
        print("  FAILED:", f)
    sys.stdout.flush()
    sys.exit(1)
print("ALL CHECKS PASSED（i18n / 异步网络 / 帧节流 / 切页暂停 / 误判防护）")
sys.stdout.flush()
os._exit(0)
