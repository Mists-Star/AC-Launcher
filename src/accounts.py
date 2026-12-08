"""Account store: persist multiple login identities (Microsoft / offline /
third-party Yggdrasil) and remember the currently-selected one.

Accounts are kept in data/accounts.json beside the exe (portable). Each account
is a dict produced by core.auth: {id, name, access_token, type, ...}. Offline
accounts need no token; third-party accounts carry a ``server`` field used by
the launcher to inject the authlib-injector javaagent.
"""
from __future__ import annotations

import json
import os
import uuid

from .paths import get_data_dir
from .win_dpapi import dpapi_encrypt, dpapi_decrypt

_TYPE_KEYS = {"microsoft": "account.type_microsoft",
              "offline": "account.type_offline",
              "yggdrasil": "account.type_yggdrasil"}


def type_label(t: str) -> str:
    """round-44：账户类型显示走 i18n（之前硬编码中文，英文界面仍中文）。"""
    from .i18n import t as _t
    return _t(_TYPE_KEYS.get(t, "account.type_" + t), default=t)


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def offline_uuid(name: str) -> str:
    """Stable offline-player UUID, same algorithm as mainstream launchers.

    离线账号进正版/离线混合服时，服务端用名字派生的 UUID 做白名单/OP/存档
    归属。主流启动器（Mojang 官方 / HMCL / PCL2）统一用
    ``UUID.nameUUIDFromBytes("OfflinePlayer:<name>")`` —— 即 RFC 4122 v3
    (MD5) 以 DNS 命名空间对 ``OfflinePlayer:<name>`` 派生。此前离线账号写
    ``uuid: ""``、由 :func:`_new_id` 随机生成 12 位内部 id，导致同一个名字
    每次登录身份漂移、离线服白名单失效。此函数纯计算，不依赖账号存储。
    """
    return str(uuid.uuid3(uuid.NAMESPACE_DNS, "OfflinePlayer:" + (name or "Player")))


def launch_identity(account: dict | None) -> dict:
    """Normalize any stored account into the three launch credentials.

    AccountsManager stores Mojang/Microsoft profile-shaped dicts
    ``{id, name, access_token, type, ...}`` (see ``core.auth``), while
    minecraft-launcher-lib's MinecraftOptions expects ``username`` / ``uuid`` /
    ``token``. Reading the latter three directly made every signed-in account
    launch as ``Player`` with an empty UUID and empty access token; the
    no-account fallback (``OFFLINE_ACCOUNT``) happens to use the legacy keys,
    which masked the bug for a long time.

    Accept both shapes so old ``accounts.json`` files keep working. Empty
    values stay empty (offline accounts legitimately have no token).
    """
    acct = account or {}
    name = str(acct.get("name") or acct.get("username") or "Player")
    _type = str(acct.get("type") or "")
    _uuid = str(acct.get("id") or acct.get("uuid") or "")
    if not _uuid and _type == "offline":
        # 老存档的离线账号 uuid 为空 → 用名字稳定派生，避免每次启动身份漂移。
        # 只对明确 type=offline 的账号兜底；三键 legacy 形态（OFFLINE_ACCOUNT
        # 哨兵，无 type）与 None 必须原样返回空 uuid——那是"无账号"的安全
        # 降级契约，凭空造一个 Player 身份反而是错的（test_interop_p0_fixes）。
        _uuid = offline_uuid(name)
    return {
        "username": name,
        "uuid": _uuid,
        "token": str(acct.get("access_token") or acct.get("token") or ""),
    }


class AccountsManager:
    def __init__(self):
        self._path = os.path.join(get_data_dir(), "accounts.json")
        self._accounts: dict[str, dict] = {}
        self._current: str | None = None
        self._load()

    # ---- persistence ----
    # round-35 加固：token 加密字段（DPAPI）。_TOKEN_KEYS 是敏感字段集合：
    # 微软 access_token / refresh_token / ms_access_token（明文不落盘）。
    _TOKEN_KEYS = ("access_token", "refresh_token", "ms_access_token")

    def _load(self) -> None:
        if not os.path.exists(self._path):
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError):
            return
        _migrated = False
        for raw in data.get("accounts", []):
            # round-34 加固：缺 id / 非 dict 的脏数据跳过，避免 KeyError 崩溃
            if isinstance(raw, dict) and raw.get("id"):
                # round-35：解密 token；旧明文数据（dpapi_decrypt 失败且值
                # 是普通 token 字符串）兼容读取，并顺手迁移为密文
                if self._decrypt_tokens(raw):
                    _migrated = True
                self._accounts[raw["id"]] = raw
        self._current = data.get("current")
        if _migrated:
            self._save()

    @staticmethod
    def _decrypt_tokens(acct: dict) -> bool:
        """Decrypt in-place the DPAPI-encrypted token fields of *acct*.

        返回 True 表示检测到旧明文数据（已标记迁移——_save 写盘时加密重写）。
        内存始终保留明文（launcher 各处直接读 access_token）；磁盘加密。
        """
        changed = False
        for key in AccountsManager._TOKEN_KEYS:
            val = acct.get(key)
            if not isinstance(val, str) or not val:
                continue
            if val.startswith("dpapi:"):
                plain = dpapi_decrypt(val[len("dpapi:"):])
                acct[key] = plain if plain is not None else ""
            else:
                # 旧明文：内存保留明文，只标记 changed → _save 加密写盘
                changed = True
        return changed

    # round-211：DPAPI 不可用（非 Windows / CryptProtectData 失败）时
    # ``_save`` 会降级成「不写该 token」，绝不明文落盘。诊断与测试可读此标志。
    LAST_SAVE_DEGRADED = False

    def _save(self) -> None:
        # round-35：落盘前加密敏感 token 字段（内存保持明文，写盘加密）
        os.makedirs(os.path.dirname(self._path), exist_ok=True)
        snap = []
        degraded = False
        for acct in self._accounts.values():
            copy = dict(acct)
            for key in self._TOKEN_KEYS:
                val = copy.get(key)
                if isinstance(val, str) and val and not val.startswith("dpapi:"):
                    enc = dpapi_encrypt(val)
                    if enc:
                        copy[key] = "dpapi:" + enc
                    else:
                        # 宁可让玩家下次重新登录，也不把 refresh_token 明文写盘。
                        copy.pop(key, None)
                        degraded = True
            snap.append(copy)
        AccountsManager.LAST_SAVE_DEGRADED = degraded
        # round-211：原子写（tmp + os.replace），避免写盘途中崩溃留下半个
        # accounts.json；写失败时旧文件字节保持不变。
        payload = json.dumps(
            {"current": self._current, "accounts": snap},
            ensure_ascii=False, indent=2,
        )
        tmp = self._path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._path)

    # ---- api ----
    def add(self, profile: dict) -> dict:
        """Store a profile (from core.auth) as a saved account. Returns it."""
        acct = dict(profile)
        acct.setdefault("id", _new_id())
        if not acct.get("type"):
            acct["type"] = "offline" if not acct.get("access_token") else "microsoft"
        self._accounts[acct["id"]] = acct
        if self._current is None:
            self._current = acct["id"]
        self._save()
        return acct

    def list(self) -> list[dict]:
        return list(self._accounts.values())

    def get(self, account_id: str) -> dict | None:
        return self._accounts.get(account_id)

    def current(self) -> dict | None:
        if self._current is None:
            return None
        return self._accounts.get(self._current)

    def set_current(self, account_id: str) -> None:
        if account_id in self._accounts:
            self._current = account_id
            self._save()

    def remove(self, account_id: str) -> None:
        self._accounts.pop(account_id, None)
        if self._current == account_id:
            self._current = next(iter(self._accounts), None)
        self._save()
        # round-260 批次2：旧实现只删 accounts.json，skins.json 的
        # active[acc_id]/active_cape[acc_id] 留着。同 UUID 重新登录会继承
        # 已删账号的皮肤/披风。走皮肤库的公开方法清归属，一次原子写。
        try:
            from .skins import manager as _skins_manager
            _skins_manager().forget_account(account_id)
        except Exception:  # noqa: BLE001 - 皮肤库异常不影响账号删除
            pass

    # ---- silent refresh (round-34, P1-5) ----
    def refresh_current_silently(self) -> bool:
        """Try to silently refresh the current Microsoft account.

        在 Worker 线程调用（网络请求 + 重走 XBL 链路耗时 ~1s）。成功时更新
        存储并返回 True；无需刷新（离线/外置/无 refresh_token）或失败返回
        False——调用方不提示用户，下一次完整登录自然兜底。
        """
        acct = self.current()
        if not acct or acct.get("type") != "microsoft":
            return False
        if not (acct.get("refresh_token") or "").strip():
            return False
        try:
            from .core.auth import refresh_microsoft
            refreshed = refresh_microsoft(acct)
            if not refreshed:
                return False
            refreshed["type"] = "microsoft"
            # round-259：静默刷新在 Worker 线程跑 ~1s，期间用户可能在设置页
            # 删掉该账号。旧实现无条件写回 → 已删账号「复活」。写回前复核。
            if acct["id"] not in self._accounts:
                return False
            self._accounts[acct["id"]] = refreshed
            self._save()
            return True
        except Exception:  # noqa: BLE001 - 静默刷新失败绝不能崩
            return False


_manager = AccountsManager()


def manager() -> AccountsManager:
    return _manager
