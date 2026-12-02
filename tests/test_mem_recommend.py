"""round-262 回归：内存自动推荐（方案 A+B）。

核心是 :mod:`src.core.mem_recommend` 的纯函数档位 + 两处 UI 接入。
只验证「推荐值合理 + 不碰启动逻辑」，不测真实 JVM 启动。
"""
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from src.core import mem_recommend as M  # noqa: E402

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


def src(name):
    with open(os.path.join(ROOT, "src", name), encoding="utf-8") as f:
        return f.read()


# ── [1] 16 GB 核显机四档基线 ────────────────────────────────────────
want = {"vanilla": 3072, "light": 4096, "pack": 6144, "shader": 7168}
for _scene, _mb in want.items():
    p = M.recommend(16384, scene=_scene)
    check("16GB %s 推荐 %d MB" % (_scene, _mb), p.mb == _mb, str(p))
    check("16GB %s 未被钳制" % _scene, not p.capped, str(p))

# ── [2] auto 按模组数 / 光影推断 ────────────────────────────────────
check("auto 0 mod = vanilla",
      M.recommend(16384, mod_count=0).scene == "vanilla")
check("auto 25 mod = light",
      M.recommend(16384, mod_count=25).scene == "light")
check("auto 40 mod 仍是 light",
      M.recommend(16384, mod_count=40).scene == "light")
check("auto 41 mod = pack",
      M.recommend(16384, mod_count=41).scene == "pack")
check("auto shaderpacks = shader",
      M.recommend(16384, mod_count=3, shaderpacks=True).scene == "shader")
check("非法 scene 回退 vanilla",
      M.recommend(16384, scene="nonsense").scene == "vanilla")

# ── [3] 小内存机钳制 ────────────────────────────────────────────────
p8 = M.recommend(8192, scene="shader")
check("8GB 大档被钳制", p8.capped and p8.mb < 7168, str(p8))
check("8GB 保留 headroom", p8.mb <= 3584, str(p8))
p4 = M.recommend(4096, scene="pack")
check("4GB 不低于下限", p4.mb >= 1024, str(p4))
p0 = M.recommend(0, scene="pack")
check("探测失败走保守 8GB 估算", p0.mb == 3584, str(p0))
check("所有档位 512 对齐",
      all(M.recommend(t, scene=s).mb % 512 == 0
          for t in (16384, 8192, 4096, 0) for s in want))

# ── [4] 实时可用内存温和降级 ────────────────────────────────────────
low = M.recommend(16384, avail_mb=5000, scene="pack")
check("avail 不足降一档以上", low.mb < 6144 and low.low_avail, str(low))
check("avail 降级保底 2048",
      M.recommend(16384, avail_mb=1, scene="shader").mb == 2048)
ok_avail = M.recommend(16384, avail_mb=15000, scene="pack")
check("avail 充足不降级", ok_avail.mb == 6144 and not ok_avail.low_avail)
check("avail=0 表示不启用实时降级",
      M.recommend(16384, avail_mb=0, scene="pack").mb == 6144)

# ── [5] 展示与翻译拼装 ──────────────────────────────────────────────
check("gb_label 整数不带 .0", M.recommend(16384, scene="light").gb_label == "4 GB")
check("gb_label 半档显示 3.5", M.recommend(8192, scene="pack").gb_label == "3.5 GB")
check("reason_keys 含场景与钳制提示",
      M.recommend(8192, scene="pack").reason_keys ==
      ("mem.reason_pack", "mem.reason_capped"))
check("describe 逐条翻译",
      M.describe(M.recommend(16384, scene="vanilla"), lambda k: "[" + k + "]")
      == "[mem.reason_vanilla]")

# ── [6] 真实临时目录：数模组 + 探光影 ───────────────────────────────
tmp = tempfile.mkdtemp(prefix="ac_memrec_")
try:
    mods = os.path.join(tmp, "mods")
    os.makedirs(mods)
    for n in ("a.jar", "B.JAR", "readme.txt"):
        with open(os.path.join(mods, n), "w", encoding="utf-8") as f:
            f.write("x")
    shaders = os.path.join(tmp, "shaderpacks")
    os.makedirs(shaders)

    class _Inst:
        mods_dir = mods
        game_dir = tmp
        mc_dir = tmp

    check("count_mods 数大小写 jar", M.count_mods(_Inst()) == 2)
    check("非空光影目录未生效", not M.has_shaderpacks(_Inst()))
    with open(os.path.join(shaders, "pack.zip"), "w", encoding="utf-8") as f:
        f.write("x")
    check("has_shaderpacks 检出 zip", M.has_shaderpacks(_Inst()))
    plan = M.recommend_for_instance(_Inst(), total_mb=16384)
    check("实例入口按光影给 7GB", plan.mb == 7168 and plan.scene == "shader",
          str(plan))

    # 移走光影，留 2 个 mod → light
    os.remove(os.path.join(shaders, "pack.zip"))
    plan2 = M.recommend_for_instance(_Inst(), total_mb=16384)
    check("实例入口按 2 个 mod 给 4GB",
          plan2.mb == 4096 and plan2.scene == "light", str(plan2))
finally:
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

# ── [7] UI 接入：只填值，不碰启动逻辑 ───────────────────────────────
sd = src("settings_dialog.py")
ie = src("instance_editor.py")
check("设置页有场景下拉", "self.ram_scene_combo = QComboBox()" in sd)
check("设置页有推荐按钮", "_apply_ram_recommend" in sd)
check("设置页记忆场景", 'target["ram_scene"]' in sd)
check("实例页有场景下拉", "self.mem_scene_combo = QComboBox()" in ie)
check("实例页有推荐按钮", "_apply_mem_recommend" in ie)
check("实例页按模组数算", "recommend_for_instance(" in ie)

launch = src("launch.py")
check("启动逻辑 Xmx 未被改写", '-Xmx{ram_mb}M' in launch)
check("启动逻辑 ram_mb 兜底未被改写",
      'settings.get("ram_mb", 4096)' in launch)

# ── [8] i18n 中英键对齐 ─────────────────────────────────────────────
i18n = src("i18n.py")
for _key in ("settings.ram_scene", "settings.ram_recommend",
             "inst.mem_scene", "inst.mem_recommend", "inst.mem_plan",
             "mem.scene_auto", "mem.scene_vanilla", "mem.scene_light",
             "mem.scene_pack", "mem.scene_shader", "mem.reason_vanilla",
             "mem.reason_light", "mem.reason_pack", "mem.reason_shader",
             "mem.reason_capped", "mem.reason_low_avail"):
    check("i18n 中英齐备 %s" % _key, i18n.count('"%s"' % _key) >= 2)

print("\n%d PASS / %d FAIL" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
