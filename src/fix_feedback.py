"""Unified, always-visible feedback for one-click repairs (round-209).

Three entry points used to report the same kind of action in three different
ways, which is exactly the "same feature, different page/logic" defect the
owner called out:

* ``CrashAnalyzerPanel`` — one small grey ``status`` label that the async
  worker overwrites, and which ``_on_analyzed`` can leave hidden. No dedicated
  result area at all.
* ``HealthPanel`` — a real in-page feedback bar (round-194).
* ``InstancesPage`` context menu — modal ``info()`` / ``warn()`` only. Those
  are ``QDialog``s; in a frameless window they can appear behind it, which is
  the exact "clicked, nothing happened / no hint" defect round-194 fixed for
  HealthPanel but never applied here.

One implementation: attach a :class:`FeedbackBar` to a panel (or let
:func:`report` fall back to the main window's floating toast), then always
call :func:`report`. Never blocking, never hidden behind a window.
"""
from __future__ import annotations

import weakref

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from .i18n import t
from .theme import COLORS, on_theme_change

# round-260：旧实现在 import 期把 COLORS["text_sub"] 读进模块级 dict，
# 切主题后 COLORS 原地更新但这里冻结着旧值 → 反馈条 info 色不跟随主题。
_FIXED_TONE = {
    "ok": "#16A34A",
    "warn": "#F59E0B",
    "busy": "#2563EB",
}
_LIVE_BARS = weakref.WeakSet()


def _tone_color(tone: str) -> str:
    """每次现取当前主题色；info 跟随 text_sub，其余为固定语义色。"""
    return _FIXED_TONE.get(tone, COLORS.get("text_sub", "#6B7280"))


def _on_theme_changed() -> None:
    """主题切换后重刷还在显示的反馈条（弱引用，不延长控件寿命）。"""
    for bar in list(_LIVE_BARS):
        try:
            bar._apply_tone(bar._tone)
        except Exception:  # noqa: BLE001 - 控件已销毁时忽略
            pass


try:
    on_theme_change(_on_theme_changed)
except Exception:  # noqa: BLE001 - 主题通知不可用时退化为仅新建时刷新
    pass


class FeedbackBar(QLabel):
    """A visible, non-blocking result strip. Hidden only when empty."""

    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setWordWrap(True)
        self.setTextFormat(Qt.PlainText)
        self.setVisible(False)
        self._tone = "info"
        _LIVE_BARS.add(self)
        self._apply_tone(self._tone)

    def _apply_tone(self, tone: str) -> None:
        self._tone = tone
        accent = _tone_color(tone)
        self.setStyleSheet(
            "background:%s;border:1px solid %s;border-left:3px solid %s;"
            "border-radius:8px;padding:8px 10px;font-size:12px;color:%s;"
            % (COLORS.get("bg_frost", "#F3F4F6"),
               COLORS.get("border", "#E5E7EB"), accent,
               COLORS.get("text_main", "#111827")))

    def show_message(self, text: str, tone: str = "info") -> None:
        self.setText(text or "")
        self.setVisible(bool(text))
        self._apply_tone(tone)


def attach(layout, owner) -> FeedbackBar:
    """Create the bar, add it to ``layout`` and register it on ``owner``."""
    bar = FeedbackBar(owner)
    layout.addWidget(bar)
    owner.fix_note = bar
    return bar


def report(owner, text: str, tone: str = "info") -> None:
    """Show a repair result where the player can actually see it.

    Panel with ``fix_note`` -> in-page bar; otherwise -> main window's floating
    toast (``win_rounded._find_toast_host`` walks the whole parent chain, so a
    page inside the main window works); last resort -> the themed info box.
    """
    bar = getattr(owner, "fix_note", None)
    # round-217：成功 / 失败落定时播一下设置页配的音效（sfx_success / sfx_error）。
    # 只在结论性 tone 上触发，中间步骤（info）不响，避免修复过程变成音效连发。
    if tone in ("ok", "warn"):
        try:
            from .core.sound import play_ui_sound
            from .settings_dialog import load_config
            play_ui_sound("success" if tone == "ok" else "error", load_config())
        except Exception:  # noqa: BLE001 - 音效失败绝不影响反馈
            pass
    if bar is not None and hasattr(bar, "show_message"):
        bar.show_message(text, tone)
        return
    from .win_rounded import toast
    toast(owner, t("fix.title"), text, duration=4500)


def summarize(ok: int, fail: int, manual: int = 0) -> tuple[str, str]:
    """One structured terminal state -> (text, tone).

    ``t()`` silently leaves ``{placeholders}`` in place when a kwarg is missing,
    which would leak raw source tokens into the player UI, so every argument is
    always supplied here.
    """
    text = t("fix.summary", ok=ok, fail=fail, manual=manual)
    if manual:
        text += " " + t("fix.manual_hint", n=manual)
    tone = "warn" if fail else ("ok" if ok else "info")
    return text, tone
