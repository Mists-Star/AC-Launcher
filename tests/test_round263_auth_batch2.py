"""代码级差异第 2 批（认证构造层）回归：离线 UUID v3 / authlib API 根 URL /
user_type 按账号类型注入。

判据用真实 profile 结构 + 真实 mll 8.0 命令行 token 断言，不碰真实账号、
不联网、不启动游戏进程。微软 token 刷新时序 / Yggdrasil clientToken 协议
属于需真机项，本测试不覆盖（见 punchlist §四十八）。
"""
import json
import os
import sys
import tempfile
import uuid as _uuid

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


def make_version(td):
    """造一个带现代 arguments 模板的最小 version json，让 mll 生成真实命令行。"""
    vid = "probe"
    d = os.path.join(td, "versions", vid)
    os.makedirs(d, exist_ok=True)
    vj = {
        "id": vid,
        "arguments": {"game": [
            "--userType", "${user_type}",
            "--versionType", "${version_type}",
            "--username", "${auth_player_name}",
            "--uuid", "${auth_uuid}",
            "--accessToken", "${auth_access_token}",
        ]},
        "libraries": [],
        "mainClass": "net.minecraft.client.main.Main",
        "type": "release",
    }
    with open(os.path.join(d, vid + ".json"), "w", encoding="utf-8") as f:
        json.dump(vj, f)
    return vid


def token_after(cmd, flag):
    for i, tok in enumerate(cmd[:-1]):
        if tok == flag:
            return cmd[i + 1]
    return None


# ── 1. 离线 UUID v3 ────────────────────────────────────────────────────
from src.accounts import offline_uuid, launch_identity  # noqa: E402

u1 = offline_uuid("Notch")
u2 = offline_uuid("Notch")
check("离线 UUID 对同一名字稳定", u1 == u2, (u1, u2))
check("离线 UUID 对不同名字不同", u1 != offline_uuid("Herobrine"))
check("离线 UUID 是合法 RFC 4122 v3",
      _uuid.UUID(u1).version == 3, u1)
check("离线 UUID 与 Java nameUUIDFromBytes 算法等价",
      u1 == str(_uuid.uuid3(_uuid.NAMESPACE_DNS, "OfflinePlayer:Notch")), u1)
check("空名字兜底 Player 不崩",
      offline_uuid("") == offline_uuid("Player"))
check("login_dialog 离线账号写规范 uuid（不再写空串）",
      '"uuid": offline_uuid(name)' in source("login_dialog.py"))
check("login_dialog 引入 offline_uuid",
      "offline_uuid" in source("login_dialog.py").split("\n")[29])

# 老存档兜底
old = launch_identity({"name": "Notch", "uuid": "", "type": "offline"})
check("launch_identity 老离线存档用名字稳定派生 UUID",
      old["uuid"] == u1, old)
ms = launch_identity({"name": "Notch", "id": "ms-id-123",
                      "access_token": "tok", "type": "microsoft"})
check("launch_identity 微软账号不改写其既有 id",
      ms["uuid"] == "ms-id-123", ms)
ygg = launch_identity({"name": "Notch", "uuid": "", "type": "yggdrasil"})
check("launch_identity 外置账号空 uuid 不伪造（交给 authlib）",
      ygg["uuid"] == "", ygg)

# 与 test_interop_p0_fixes 的契约：无 type 的三键哨兵 / None 必须原样空 uuid，
# 不能凭空造 Player 身份（"无账号"的安全降级，不是"离线账号"）。
legacy = launch_identity({"username": "Player", "uuid": "", "token": ""})
check("launch_identity 三键 OFFLINE_ACCOUNT 哨兵原样返回",
      legacy == {"username": "Player", "uuid": "", "token": ""}, legacy)
check("launch_identity 空账号安全降级不派生 uuid",
      launch_identity(None)["uuid"] == "")

# ── 2. authlib javaagent 传 API 根 URL ─────────────────────────────────
launch_src = source("launch.py")
check("build_options 不再自造 JSON 配置文件",
      "authlib-injector-config.json" not in launch_src)
check("build_options 不再传本地 cfg 路径给 javaagent",
      "cfg_path" not in launch_src)
check("javaagent 参数拼接 API 根 URL",
      'f"-javaagent:{authlib_injector}={yggdrasil_server.rstrip(\'/\')}"'
      in launch_src)

from src.launch import build_options  # noqa: E402

opts = build_options(
    "Player", str(u1), "tok", mc_dir="/tmp/mc", java="java",
    authlib_injector="/data/authlib-injector.jar",
    yggdrasil_server="https://auth.example.com/api/yggdrasil/",
)
agents = [a for a in opts["jvmArguments"] if a.startswith("-javaagent:")]
check("端到端：javaagent 参数为官方 API 根 URL 形式",
      len(agents) == 1 and agents[0] ==
      "-javaagent:/data/authlib-injector.jar=https://auth.example.com/api/yggdrasil",
      agents)

# ── 3. user_type 按账号类型注入 ────────────────────────────────────────
from src.launch import _apply_user_type, get_command  # noqa: E402

check("_apply_user_type 精确改 --userType 的下一个 token",
      token_after(_apply_user_type(["--userType", "msa", "--x", "msa"], "legacy"),
                  "--userType") == "legacy")
check("_apply_user_type 不碰命令行里其他 msa 字样",
      _apply_user_type(["--userType", "msa", "--cp", "C:/msa/x.jar"], "legacy")[3]
      == "C:/msa/x.jar")
check("_apply_user_type 无 flag 时原样返回",
      _apply_user_type(["--username", "Player"], "legacy")
      == ["--username", "Player"])
check("_apply_user_type 空 user_type 不改动",
      _apply_user_type(["--userType", "msa"], "") == ["--userType", "msa"])
check("_apply_user_type 不改原列表",
      (lambda c: (_apply_user_type(c, "legacy"), c == ["--userType", "msa"])[1])(
          ["--userType", "msa"]))

with tempfile.TemporaryDirectory() as td:
    vid = make_version(td)
    base = dict(username="Player", uuid=str(u1), token="",
                executablePath="java", gameDirectory=td)

    off_opts = dict(base, ac_user_type="legacy")
    off_cmd = get_command(vid, td, off_opts)
    check("端到端：离线账号 --userType 为 legacy",
          token_after(off_cmd, "--userType") == "legacy",
          token_after(off_cmd, "--userType"))

    ms_opts = dict(base, ac_user_type="msa")
    ms_cmd = get_command(vid, td, ms_opts)
    check("端到端：微软账号 --userType 保持 msa",
          token_after(ms_cmd, "--userType") == "msa",
          token_after(ms_cmd, "--userType"))

    no_opts = dict(base)  # 不传 ac_user_type
    no_cmd = get_command(vid, td, no_opts)
    check("端到端：未指定时沿用 mll 默认 msa",
          token_after(no_cmd, "--userType") == "msa",
          token_after(no_cmd, "--userType"))

    # 账号类型映射表（launch_instance 里的写死判据，源码断言）
    check("launch_instance 离线/无账号映射 legacy",
          'opts["ac_user_type"] = "legacy" if (' in launch_src)
    check("launch_instance 微软/外置映射 msa",
          'else "msa"' in launch_src)

# ── 4. 不在本批范围（需真机），确认未臆断改动 ──────────────────────────
check("微软 token 刷新时序未被本批盲改（launch_instance 无静默刷新调用）",
      "refresh_current_silently" not in launch_src)
check("Yggdrasil clientToken 未被本批伪造（仍是每次登录随机生成）",
      "def _client_token()" in source("core/auth.py"))

print()
print("PASS %d / FAIL %d" % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
