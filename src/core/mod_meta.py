# -*- coding: utf-8 -*-
"""Shared mod metadata parsing (round-261).

Forge / NeoForge ``META-INF/mods.toml`` has two ways to declare a hard
dependency: ``type = "required"`` and the official ``mandatory = true`` flag.
Historically ``core.mod_check`` only read ``type`` (so real hard deps were
missed) while ``crash_analysis`` read *every* ``modId`` (so optional deps were
reported as missing and auto-downloaded).  This module is the single source of
truth for both, plus the "provided by the game/loader" id set.
"""
from __future__ import annotations

import re

try:  # Python 3.11+ (project runs 3.13)
    import tomllib
except ImportError:  # pragma: no cover - defensive
    tomllib = None  # type: ignore[assignment]

# ids supplied by the game / loader itself.  Keys are in canonical form
# (underscore -> dash) and both raw and namespace forms are kept so callers can
# compare either ``canonical_id(dep)`` or the original declaration.
BUILTIN_IDS = frozenset({
    "minecraft", "java", "minecraft:java", "minecraft-java",
    "fabricloader", "fabric-loader", "fabric", "mixin",
    "quilt-loader", "quilt_loader", "quilt",
    "forge", "fml", "neoforge", "cleanroom", "fabric-api-base",
    "minecraft:nether", "minecraft-nether",
    "minecraft:end", "minecraft-end",
    "minecraft:overworld", "minecraft-overworld",
})

_REQUIRED_TYPES = frozenset({"required", "depends", "require", "hard"})
_OPTIONAL_TYPES = frozenset({"optional", "suggests", "recommends",
                             "discouraged", "incompatible"})


def norm_id(value) -> str:
    """mod id / slug normalisation shared by every consumer."""
    return re.sub(r"[\s_]+", "-", str(value or "").strip().lower())


def canonical_id(dep: str) -> str:
    """Project-level alias mapping; imported lazily to avoid import cycles."""
    from .mod_repair import canonical_id as _canonical_id
    return _canonical_id(dep)


def is_builtin(dep: str) -> bool:
    """True when the dep is supplied by the game/loader, not a downloadable mod."""
    raw = str(dep or "").strip()
    return (raw in BUILTIN_IDS or norm_id(raw) in BUILTIN_IDS
            or canonical_id(raw) in BUILTIN_IDS)


def _hard_required(mandatory, typ: str) -> bool:
    """Forge/NeoForge required semantics (``mandatory`` defaults to true)."""
    if mandatory is False:
        return False
    if mandatory is True:
        return True
    t = str(typ or "").strip().lower()
    if t in _OPTIONAL_TYPES:
        return False
    if t in _REQUIRED_TYPES:
        return True
    return True  # Forge default when neither flag is present


def forge_main_mod(data: dict) -> tuple[str, str]:
    """First ``[[mods]]`` id/version, used as the jar's primary identity."""
    mods = (data or {}).get("mods") or []
    if not isinstance(mods, list) or not mods:
        return "", ""
    first = mods[0] if isinstance(mods[0], dict) else {}
    return str(first.get("modId") or ""), str(first.get("version") or "")


def forge_provides(data: dict) -> tuple[str, ...]:
    """Extra ids this jar supplies (NeoForge ``[[mods]] provides = [...]``)."""
    out: list[str] = []
    for mod in ((data or {}).get("mods") or []):
        if not isinstance(mod, dict):
            continue
        for p in (mod.get("provides") or []):
            if isinstance(p, str) and p.strip() and p not in out:
                out.append(p.strip())
    for p in ((data or {}).get("provides") or []):
        if isinstance(p, str) and p.strip() and p not in out:
            out.append(p.strip())
    return tuple(out)


def forge_required_deps(data: dict, self_id: str = "") -> dict[str, str]:
    """Required-only deps from ``[[dependencies.<modid>]]``.

    Both ``mandatory=true`` and ``type="required"`` count; ``mandatory=false``
    and ``type="optional"/"recommends"`` never do.  Self / game / loader ids
    are skipped here so all three consumers share one口径.
    """
    deps: dict[str, str] = {}
    sections = (data or {}).get("dependencies") or {}
    for entries in sections.values():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            dep = str(entry.get("modId") or "").strip()
            if not dep or dep == self_id or is_builtin(dep):
                continue
            if not _hard_required(entry.get("mandatory"), entry.get("type", "")):
                continue
            deps.setdefault(dep, str(entry.get("versionRange") or ""))
    return deps


_DEP_BLOCK = re.compile(
    r"^\s*\[\[dependencies\.[^\]]+\]\]\s*$(.*?)(?=^\s*\[\[|^\s*\[[^\n]*\]\s*$|\Z)",
    re.MULTILINE | re.DOTALL,
)


def parse_forge_mods_toml(text: str) -> dict:
    """Tolerant ``mods.toml`` parse -> {mod_id, version, deps, provides}.

    ``tomllib`` is used when the file is valid TOML; the regex fallback keeps
    hand-written / slightly malformed files readable, while applying the same
    required/optional rules as the TOML path.
    """
    mod_id = version = ""
    deps: dict[str, str] = {}
    provides: tuple[str, ...] = ()

    if tomllib is not None:
        try:
            data = tomllib.loads(text or "")
            mod_id, version = forge_main_mod(data)
            deps = forge_required_deps(data, mod_id)
            provides = forge_provides(data)
            return {"mod_id": mod_id, "version": version,
                    "deps": deps, "provides": list(provides)}
        except Exception:  # noqa: BLE001 - fall through to tolerant regex
            pass

    m = re.search(r"^\s*modId\s*=\s*\"([^\"]+)\"", text or "", re.MULTILINE)
    mod_id = m.group(1).strip() if m else ""
    m = re.search(r"^\s*version\s*=\s*\"([^\"]+)\"", text or "", re.MULTILINE)
    version = m.group(1).strip() if m else ""
    for block in _DEP_BLOCK.finditer(text or ""):
        body = block.group(1)
        dm = re.search(r"^\s*modId\s*=\s*\"([^\"]+)\"", body, re.MULTILINE)
        if not dm:
            continue
        dep = dm.group(1).strip()
        if not dep or dep == mod_id or is_builtin(dep):
            continue
        mm = re.search(r"^\s*mandatory\s*=\s*(true|false)\b", body,
                       re.MULTILINE | re.IGNORECASE)
        tm = re.search(r"^\s*type\s*=\s*\"([^\"]+)\"", body, re.MULTILINE)
        mandatory = (mm.group(1).lower() == "true") if mm else None
        if not _hard_required(mandatory, tm.group(1) if tm else ""):
            continue
        vm = re.search(r"^\s*versionRange\s*=\s*\"([^\"]+)\"", body, re.MULTILINE)
        deps.setdefault(dep, vm.group(1).strip() if vm else "")
    return {"mod_id": mod_id, "version": version,
            "deps": deps, "provides": []}
