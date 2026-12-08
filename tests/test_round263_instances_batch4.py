"""代码级差异第 4 批（实例/模组口径）回归：mrpack 来源登记接 UI /
import_mrpack 死代码对齐契约 / 模组添加拒绝覆盖 / 安装失败原因落盘。

需真实样本项（MMC patches / needs_convert / NeoForge 1.20.5+ toml）不在本批，
见 punchlist §五十。物理探针只碰临时目录。
"""
import dataclasses
import json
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


# ── 1. mrpack UI 导入接来源登记 ────────────────────────────────────────
pi_src = source("pages_instances.py")
check("mrpack 对话框完成后登记来源",
      "_record_pack_sources(self._inst, source=\"modpack\"" in pi_src)
check("来源登记失败不影响导入（try 包裹）",
      "except Exception:  # noqa: BLE001 - 来源登记失败不影响导入本身" in pi_src)

# ── 2. import_mrpack 死代码对齐 mll 契约 ───────────────────────────────
mi_src = source("modpack_import.py")
check("import_mrpack 不再读 raw['dependencies'] 列表",
      'deps = raw.get("dependencies") or []' not in mi_src)
check("import_mrpack 复用 _parse_mrpack_info",
      "parsed = _parse_mrpack_info(raw, path)" in mi_src)
check("import_mrpack 用解析后的 mc_version/loader",
      'parsed["mc_version"]' in mi_src and 'parsed["loader"]' in mi_src)
check("import_mrpack 传 loader_version（此前漏传）",
      'loader_version=parsed["loader_version"]' in mi_src)

# 真实 _parse_mrpack_info 对 mll 扁平结构 + zip index 的解析
from src.modpack_import import _parse_mrpack_info  # noqa: E402

with tempfile.TemporaryDirectory() as td:
    pack = os.path.join(td, "mods.mrpack")
    index = {
        "name": "TestPack", "versionId": "1.0", "formatVersion": 1,
        "minecraftVersion": "1.20.1",
        "dependencies": {"minecraft": "1.20.1", "forge": "47.2.0"},
        "files": [{"path": "mods/a.jar"}, {"path": "mods/b.jar"}],
    }
    with zipfile.ZipFile(pack, "w") as z:
        z.writestr("modrinth.index.json", json.dumps(index))
    raw = {"name": "TestPack", "summary": "", "versionId": "1.0",
           "formatVersion": 1, "minecraftVersion": "1.20.1",
           "optionalFiles": []}
    parsed = _parse_mrpack_info(raw, pack)
    check("扁平 raw + zip index → mc_version 正确",
          parsed["mc_version"] == "1.20.1", parsed)
    check("扁平 raw + zip index → loader 正确（forge）",
          parsed["loader"] == "forge", parsed)
    check("扁平 raw + zip index → loader_version 正确",
          parsed["loader_version"] == "47.2.0", parsed)
    check("扁平 raw + zip index → mods 计数正确",
          parsed["mods"] == 2, parsed)

# ── 3. 模组添加拒绝覆盖同名 jar ────────────────────────────────────────
ml_src = source("mod_list.py")
check("添加文件有同名存在检查",
      "if os.path.exists(dst):" in ml_src and "skipped.append" in ml_src)
check("同名跳过时不覆盖写入",
      "skipped.append(os.path.basename(dst))\n                    continue" in ml_src)
check("跳过有汇总提示",
      't("mods.add_skipped"' in ml_src)
check("i18n 跳过文案中英齐",
      source("i18n.py").count('"mods.add_skipped"') == 2)

# 物理探针：模拟添加逻辑的同名判定
with tempfile.TemporaryDirectory() as td:
    srcdir = os.path.join(td, "src")
    modsdir = os.path.join(td, "mods")
    os.makedirs(srcdir); os.makedirs(modsdir)
    with open(os.path.join(srcdir, "a.jar"), "wb") as f:
        f.write(b"NEW")
    with open(os.path.join(modsdir, "a.jar"), "wb") as f:
        f.write(b"OLD")
    with open(os.path.join(srcdir, "b.jar"), "wb") as f:
        f.write(b"NEW-B")

    n, skipped = 0, []
    for name in ("a.jar", "b.jar"):
        s = os.path.join(srcdir, name)
        d = os.path.join(modsdir, name)
        if os.path.abspath(s) == os.path.abspath(d):
            continue
        if os.path.exists(d):
            skipped.append(name)
            continue
        with open(s, "rb") as fh, open(d, "wb") as out:
            out.write(fh.read())
        n += 1
    check("同名 jar 被跳过（旧内容未被覆盖）",
          open(os.path.join(modsdir, "a.jar"), "rb").read() == b"OLD")
    check("不同名 jar 正常添加",
          open(os.path.join(modsdir, "b.jar"), "rb").read() == b"NEW-B")
    check("跳过与新增计数正确", n == 1 and skipped == ["a.jar"], (n, skipped))

# ── 4. 安装失败原因落盘 ────────────────────────────────────────────────
from src.instances import Instance  # noqa: E402

fields = {f.name for f in dataclasses.fields(Instance)}
check("Instance 新增 loader_install_error 字段",
      "loader_install_error" in fields)

inst = Instance(id="x", name="X", game_version="1.20.1")
inst.loader_install_error = "maven timeout"[:500]
check("asdict 含 loader_install_error（随实例落盘）",
      dataclasses.asdict(inst).get("loader_install_error") == "maven timeout")
check("老存档缺字段时默认空串",
      Instance(id="y", name="Y", game_version="1.20.1").loader_install_error == "")
check("安装失败写入截断到 500 字",
      "str(e)[:500]" in mi_src)
check("消费端 getattr 兼容老存档",
      'getattr(inst, "loader_install_error", "")' in
      source("pages_instances.py") and
      'getattr(inst, "loader_install_error", "")' in source("pages_browse.py"))

# ── 5. 需样本项未臆断 ──────────────────────────────────────────────────
check("MMC patches 未在没样本时盲改",
      "patches" not in mi_src.lower() or "modrinth.index.json" in mi_src)
check("needs_convert 未在没样本时盲改闭环",
      'needs_convert = raw.get("needs_convert")' not in source("instances.py"))

print()
print("PASS %d / FAIL %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
