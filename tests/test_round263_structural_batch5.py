"""代码级差异第 5 批（结构性项）回归：Java zip CRC 校验落地。

其余 8 项（实例互斥锁 / Java 安装哈希 / 增量更新 / 备份 game_dir_override /
存档管理 / ETag-304 / Mojang runtime / 内容寻址去重）属结构性大改或需设计，
本批不做，见 punchlist §五十一。物理探针只碰临时目录。
"""
import os
import sys
import tempfile
import zipfile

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


# ── Java zip CRC 校验 ──────────────────────────────────────────────────
ji_src = source("core/java_install.py")
check("Java 安装解压前调用 testzip()", "bad = z.testzip()" in ji_src)
check("CRC 失败抛错（不产出残缺 java）",
      "Java zip 内容损坏（CRC 校验失败：" in ji_src)
check("testzip 在 safe_extract_zip 之前",
      ji_src.index("z.testzip()") < ji_src.index("safe_extract_zip(z, target)"))

# 物理探针：真损坏 zip → testzip 返回坏条目名；完好 zip → None
with tempfile.TemporaryDirectory() as td:
    good = os.path.join(td, "good.zip")
    with zipfile.ZipFile(good, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("bin/java.exe", b"MZ" + b"X" * 2000)
    with zipfile.ZipFile(good) as z:
        check("完好 zip 的 testzip() 返回 None", z.testzip() is None)

    bad = os.path.join(td, "bad.zip")
    with zipfile.ZipFile(bad, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("bin/java.exe", b"MZ" + b"X" * 2000)
    # 篡改压缩数据区的一个字节，制造 CRC 不匹配
    with open(bad, "r+b") as f:
        data = bytearray(f.read())
        # 跳过 PK 头，改中间的数据字节
        data[40] ^= 0xFF
        f.seek(0); f.write(data)
    with zipfile.ZipFile(bad) as z:
        check("损坏 zip 的 testzip() 检出坏条目",
              z.testzip() is not None)

# ── 结构性项未臆断（文档边界） ─────────────────────────────────────────
check("实例互斥锁未在没设计时盲加",
      "ac_install.lock" not in "".join(
          source(p) for p in ("core/install.py", "modpack_import.py")))
check("增量更新未盲目替换整包逻辑",
      "incremental" not in source("core/update_install.py").lower())
check("备份仍备份 mc_dir（game_dir_override 行为变更未做）",
      "src = inst.mc_dir" in source("core/backup.py"))

print()
print("PASS %d / FAIL %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
