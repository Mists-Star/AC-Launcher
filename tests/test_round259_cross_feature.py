"""round-259 回归：功能交叉组合 bug（视觉×主题×壁纸×账号×异步×设置）。

覆盖本轮 9 处低风险高置信修复：
1. 壁纸×游戏退出×切页：非首页不被 set_game_running(False) 唤醒
2. 主题包×明暗切换：包 token 不丢
3. 主题包 mode×全局模式：回写防标题栏极性反转
4. 主题切换胶囊内联样式刷新
5. 设置取消不回滚 topmost/opacity → 已修
6. 设置取消按钮不再触发「保存」
7. 账号静默刷新不复活已删账号
8. 加载器版本缓存命中递增 gen
9. 扩展安装防重入 + i18n 键
10. 联机窗玩家名动态取（切账号不残留）
"""
import ast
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


def src(rel):
    with open(os.path.join(ROOT, "src", rel), encoding="utf-8") as f:
        return f.read()


def func(rel, name):
    s = src(rel)
    tree = ast.parse(s)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(s, node) or ""
    return ""


print("== 1. 壁纸×游戏×切页 ==")
wp = src("wallpaper.py")
check("壁纸有 _page_active 状态", "_page_active = True" in wp)
sp = func("wallpaper.py", "_set_playing")
check("_set_playing 同时守 game/page",
      "_game_paused or not self._page_active" in sp)
sgr = func("wallpaper.py", "set_game_running")
check("游戏退出仍走统一 _set_playing", "_set_playing(" in sgr)
mw = src("main_window.py")
sw = func("main_window.py", "_switch_stack")
check("切页写回 _page_active", "_page_active = on_home" in sw)

print("== 2-3. 主题包×明暗切换×mode ==")
stm = func("theme.py", "set_theme_mode")
check("明暗切换重套包 colors", "_pack_overrides(pack, \"colors\")" in stm)
code_stm = "\n".join(l for l in stm.splitlines()
                     if not l.strip().startswith("#"))
check("重套时不递归调 apply_theme_pack",
      "apply_theme_pack(" not in code_stm)
ap = func("theme.py", "apply_theme_pack")
check("包 mode 回写全局 _theme_mode", "_theme_mode = pack[\"mode\"]" in ap)

print("== 4. 主题胶囊内联样式 ==")
rt = func("main_window.py", "_refresh_theme_toggle")
check("刷新胶囊调 _style_theme_toggle", "self._style_theme_toggle(b)" in rt)
tb = func("main_window.py", "_refresh_titlebar_brand")
check("标题栏品牌刷新 accent 文字色", "COLORS['accent']" in tb)

print("== 5-6. 设置取消 ==")
disc = func("settings_dialog.py", "discard_changes")
check("discard 回滚 topmost", "apply_topmost(bool(disk.get(\"topmost\"" in disc)
check("discard 回滚 opacity", "set_window_opacity(win, float(disk.get(\"window_opacity\"" in disc)
bset = src("main_window.py")
check("取消按钮显式 discard", "sp.discard_changes()" in bset and
      "_skip_settings_prompt = True" in bset)
msp = func("main_window.py", "_maybe_save_settings")
check("跳过询问守卫存在", "_skip_settings_prompt" in msp)

print("== 7. 账号静默刷新 ==")
sr = func("accounts.py", "refresh_current_silently")
check("写回前复核账号仍存在",
      "if acct[\"id\"] not in self._accounts:" in sr and
      sr.index("not in self._accounts") < sr.index("= refreshed"))

print("== 8. 加载器 gen ==")
pl = src("pages_instances.py")
check("缓存命中递增 _ldver_gen",
      "_ldver_gen = getattr(self, \"_ldver_gen\", 0) + 1" in pl)

print("== 9. 扩展防重入 + i18n ==")
mp = src("modules_page.py")
check("_begin_install 守卫", "def _begin_install" in mp and
      "if getattr(self, \"_install_busy\", False)" in mp)
check("三个安装入口都调守卫", mp.count("self._begin_install()") == 3)
check("成功后清 busy", "_install_busy = False" in func("modules_page.py", "_after_feature_install"))
check("失败回调清 busy", "_install_busy = False" in func("modules_page.py", "_install_failed"))
i18n = src("i18n.py")
check("features.busy 中英键齐", i18n.count("\"features.busy\"") == 2)

print("== 10. 联机玩家名动态取 ==")
ld = src("lobby_dialog.py")
check("有 _current_player_name 方法", "def _current_player_name" in ld)
check("join/create/hostname 全走动态 getter",
      "join_lobby(code, self._current_player_name())" in ld and
      "create_lobby(name, inst_id, self._current_player_name())" in ld and
      "hostname=self._current_player_name()" in ld)
check("无残留的旧快照读取点",
      ld.count("self._player_name)") == 0 and
      "if name == self._player_name" not in ld)

print("== 11. 运行期验证：i18n 键 ==")
from src.i18n import t, _STRINGS
check("中文 busy 文案无英文源码名",
      _STRINGS["zh-CN"]["features.busy"] == "已有扩展正在安装，请等待完成")
check("英文 busy 文案非中文",
      not any("\u4e00" <= c <= "\u9fff"
              for c in _STRINGS["en-US"]["features.busy"]))

print("\n%d PASS / %d FAIL" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
