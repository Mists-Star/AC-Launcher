"""存档管理对话框（round-267，功能/美术审查第 4 批 A）。

一个实例一张表：每个世界一行 —— 图标、名称、版本 / 模式 / 体积 / 上次游玩，
右侧 进入 / 备份 / 还原 / 删除 / 打开目录。

为什么单独做一页而不是塞进实例编辑：``map_dialog`` 只能看地图、看不到「我有
哪些世界、玩到哪、上次什么时候玩」；而 PCL2 / HMCL 都能在启动器里直接管理。

只读原则：列表阶段绝不改世界；「备份」只写 ``backups/``；「删除」是软删
（移到 ``backups/deleted/``）；「还原」由 ``core.saves`` 先自动备份再换位。
"""
from __future__ import annotations

import os
import time

from PySide6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QMenu,
)
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QPixmap, QGuiApplication

from . import ui_kit
from .theme import COLORS
from .icons import icon
from .i18n import t
from .win_rounded import confirm, toast
from .os_open import open_local_path
from .frameless import FramelessHelper, TitleBar
from .worker import Worker
from .core import saves as sv


def _fmt_time(ts: int) -> str:
    if not ts:
        return ""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts)))
    except (OSError, ValueError, OverflowError):
        return ""


def _fmt_size(n: int) -> str:
    return sv.human_size(n)


class _WorldRow(QWidget):
    """单个世界一行：图标 + 两行文字 + 操作按钮。"""

    def __init__(self, meta: dict, dlg: "SavesDialog"):
        super().__init__()
        self.meta = meta
        self.dlg = dlg
        card = ui_kit.card(radius=12, min_h=78)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(card)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(12)

        pic = QLabel()
        pic.setFixedSize(54, 54)
        pic.setAlignment(Qt.AlignCenter)
        src = meta.get("icon") or ""
        pm = QPixmap(src) if src else QPixmap()
        if pm.isNull():
            pic.setPixmap(icon("map").pixmap(QSize(30, 30)))
        else:
            pic.setPixmap(pm.scaled(54, 54, Qt.KeepAspectRatio,
                                    Qt.SmoothTransformation))
        lay.addWidget(pic)

        col = QVBoxLayout()
        col.setSpacing(3)
        name = QLabel(meta.get("name") or meta.get("folder") or "")
        name.setStyleSheet(
            f"font-size:14px; font-weight:700; color:{COLORS['text_main']};")
        col.addWidget(name)

        bits = []
        if meta.get("version"):
            bits.append(meta["version"])
        gtype = meta.get("game_type", -1)
        if meta.get("hardcore"):
            bits.append(t("saves.mode.hardcore"))
        elif gtype in sv.GAME_TYPE_KEYS:
            bits.append(t("saves.mode." + sv.GAME_TYPE_KEYS[gtype]))
        bits.append(_fmt_size(meta.get("size") or 0))
        meta_lbl = QLabel(" · ".join(bits))
        meta_lbl.setStyleSheet(f"font-size:12px; color:{COLORS['text_sub']};")
        col.addWidget(meta_lbl)

        last = _fmt_time(meta.get("last_played") or 0)
        when = t("saves.last_played", when=last) if last else t("saves.never_played")
        when_lbl = QLabel(when)
        when_lbl.setStyleSheet(f"font-size:11px; color:{COLORS['text_sub']};")
        col.addWidget(when_lbl)
        lay.addLayout(col, stretch=1)

        btns = QHBoxLayout()
        btns.setSpacing(6)

        def _btn(key: str, ico: str, slot, tip: str = ""):
            b = QPushButton(t(key))
            b.setMinimumHeight(30)
            b.setIcon(icon(ico))
            b.setIconSize(QSize(14, 14))
            b.setCursor(Qt.PointingHandCursor)
            if tip:
                b.setToolTip(tip)
            b.clicked.connect(lambda _c=False: slot())
            btns.addWidget(b)
            return b

        self.enter_btn = _btn("saves.enter", "play",
                              lambda: dlg.enter_world(self.meta))
        # 每行只有一个主操作：进游戏。accent 只落在这里，备份/还原/删除都是
        # 次级按钮，避免一行五个同权重色块把视线拉平。
        self.enter_btn.setProperty("cls", "accent")
        # 动态属性是在构造后才设的：Qt 不会自动重新匹配 QSS 的 [cls=...]
        # 选择器，必须手动 unpolish/polish，否则按钮还是默认底色。
        self.enter_btn.style().unpolish(self.enter_btn)
        self.enter_btn.style().polish(self.enter_btn)
        self.backup_btn = _btn("saves.backup", "export",
                               lambda: dlg.backup_world(self.meta, self))
        self.restore_btn = _btn("saves.restore", "refresh",
                                lambda: dlg.restore_world(self.meta, self))
        self.delete_btn = _btn("saves.delete", "delete",
                               lambda: dlg.delete_world(self.meta, self))
        self.delete_btn.setProperty("cls", "danger")
        _btn("saves.open_folder", "folder",
             lambda: open_local_path(self, self.meta.get("path") or ""))
        lay.addLayout(btns)


class SavesDialog(QDialog):
    def __init__(self, inst, parent=None, on_enter=None):
        super().__init__(parent)
        self._inst = inst
        self._on_enter = on_enter
        self._worker = None
        self._rows: list[_WorldRow] = []
        game_dir = getattr(inst, "game_dir", "") or getattr(inst, "mc_dir", "")
        self._game_dir = game_dir

        self.setWindowTitle(t("saves.title"))
        scr = QGuiApplication.primaryScreen()
        avail = scr.availableGeometry().height() if scr is not None else 900
        self.resize(880, max(520, min(760, avail - 100)))

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.titlebar = TitleBar(self, title=t("saves.title"), height=38)
        root.addWidget(self.titlebar)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(18, 14, 18, 16)
        bl.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel(getattr(inst, "name", "") or t("saves.title"))
        title.setStyleSheet(
            f"font-size:16px; font-weight:700; color:{COLORS['text_main']};")
        head.addWidget(title)
        self.count_lbl = QLabel("")
        self.count_lbl.setStyleSheet(
            f"font-size:12px; color:{COLORS['text_sub']};")
        head.addWidget(self.count_lbl)
        head.addStretch(1)
        self.refresh_btn = QPushButton(t("saves.refresh"))
        self.refresh_btn.setMinimumHeight(30)
        self.refresh_btn.setIcon(icon("refresh"))
        self.refresh_btn.setIconSize(QSize(14, 14))
        self.refresh_btn.clicked.connect(self.reload)
        head.addWidget(self.refresh_btn)
        folder_btn = QPushButton(t("saves.open_folder"))
        folder_btn.setMinimumHeight(30)
        folder_btn.setIcon(icon("folder"))
        folder_btn.setIconSize(QSize(14, 14))
        folder_btn.clicked.connect(
            lambda: open_local_path(self, self._game_dir, create=True))
        head.addWidget(folder_btn)
        bl.addLayout(head)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.host = QWidget()
        self.host_lay = QVBoxLayout(self.host)
        self.host_lay.setContentsMargins(0, 0, 6, 0)
        self.host_lay.setSpacing(8)
        self.scroll.setWidget(self.host)
        bl.addWidget(self.scroll, stretch=1)

        self.status = QLabel(t("saves.loading"))
        self.status.setStyleSheet(f"font-size:11px; color:{COLORS['text_sub']};")
        bl.addWidget(self.status)

        root.addWidget(body, stretch=1)
        self._frameless = FramelessHelper(self)
        self._frameless.set_titlebar(self.titlebar)
        from .win_rounded import enable_win11_round_corners
        enable_win11_round_corners(self)
        self.reload()

    # ── 数据加载 ────────────────────────────────────────────────────
    def reload(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._clear_host()
        self.status.setText(t("saves.loading"))
        self.count_lbl.setText("")
        w = Worker(sv.all_worlds, self._game_dir)
        w.finished.connect(self._on_worlds)
        w.error.connect(self._on_error)
        self._worker = w
        w.start()

    def _clear_host(self) -> None:
        self._rows = []
        while self.host_lay.count():
            item = self.host_lay.takeAt(0)
            wid = item.widget()
            if wid is not None:
                wid.deleteLater()

    def _on_error(self, err: str) -> None:
        self.status.setText(t("saves.load_failed", err=err))

    def _on_worlds(self, worlds) -> None:
        self._clear_host()
        worlds = list(worlds or [])
        self.count_lbl.setText(t("saves.count", n=len(worlds)))
        if not worlds:
            open_btn = QPushButton(t("saves.open_folder"))
            open_btn.setMinimumHeight(32)
            open_btn.setIcon(icon("folder"))
            open_btn.clicked.connect(
                lambda: open_local_path(self, self._game_dir, create=True))
            self.host_lay.addWidget(
                ui_kit.empty_state("map", t("saves.empty_title"),
                                   t("saves.empty_hint"), actions=[open_btn]))
            self.status.setText("")
            return
        for meta in worlds:
            row = _WorldRow(meta, self)
            self._rows.append(row)
            self.host_lay.addWidget(row)
        self.host_lay.addStretch(1)
        self.status.setText("")

    # ── 操作 ────────────────────────────────────────────────────────
    def enter_world(self, meta: dict) -> None:
        """交给主窗按正常启动流程走（体检 / Java / 日志都在那边）。"""
        path = meta.get("path") or ""
        if not path:
            return
        if self._on_enter is None:
            toast(self, t("saves.enter_unsupported"))
            return
        self.accept()
        self._on_enter(path)

    def backup_world(self, meta: dict, row: _WorldRow) -> None:
        row.backup_btn.setEnabled(False)
        self.status.setText(t("saves.backing_up", name=meta.get("name", "")))
        w = Worker(sv.backup_world, meta.get("path"), self._game_dir)
        w.finished.connect(lambda p: self._on_backup_done(p, meta, row))
        w.error.connect(lambda e: self._on_op_failed(e, row, "saves.backup_failed"))
        self._worker = w
        w.start()

    def _on_backup_done(self, path, meta: dict, row: _WorldRow) -> None:
        row.backup_btn.setEnabled(True)
        self.status.setText("")
        toast(self, t("saves.backup_done", name=meta.get("name", ""),
                      path=os.path.basename(str(path))))

    def restore_world(self, meta: dict, row: _WorldRow) -> None:
        backups = sv.list_backups(meta.get("path") or "", self._game_dir)
        if not backups:
            toast(self, t("saves.no_backup"))
            return
        menu = QMenu(self)
        for b in backups[:12]:
            when = _fmt_time(b["mtime"])
            label = t("saves.backup_item", when=when, size=_fmt_size(b["size"]))
            act = menu.addAction(icon("refresh"), label)
            act.triggered.connect(
                lambda _c=False, bb=b: self._do_restore(meta, row, bb))
        menu.exec(row.restore_btn.mapToGlobal(
            row.restore_btn.rect().bottomLeft()))

    def _do_restore(self, meta: dict, row: _WorldRow, backup: dict) -> None:
        if not confirm(self, t("saves.restore"), t(
                "saves.restore_confirm",
                name=backup.get("name", ""), world=meta.get("name", ""))):
            return
        row.restore_btn.setEnabled(False)
        self.status.setText(t("saves.restoring"))
        path = meta.get("path") or ""
        w = Worker(sv.restore_backup, backup["path"], path, self._game_dir)
        w.finished.connect(lambda safety: self._on_restore_done(safety, row))
        w.error.connect(lambda e: self._on_op_failed(e, row, "saves.restore_failed"))
        self._worker = w
        w.start()

    def _on_restore_done(self, safety, row: _WorldRow) -> None:
        row.restore_btn.setEnabled(True)
        self.status.setText("")
        toast(self, t("saves.restore_done",
                      path=os.path.basename(str(safety or "")) or "-"))
        self.reload()

    def delete_world(self, meta: dict, row: _WorldRow) -> None:
        if not confirm(self, t("saves.delete"), t(
                "saves.delete_confirm", name=meta.get("name", ""))):
            return
        row.delete_btn.setEnabled(False)
        try:
            dest = sv.trash_world(meta.get("path") or "", self._game_dir)
        except sv.SaveError as exc:
            self._on_op_failed(str(exc), row, "saves.delete_failed")
            return
        toast(self, t("saves.delete_done", path=os.path.basename(dest)))
        self.reload()

    def _on_op_failed(self, err, row: _WorldRow, key: str) -> None:
        for b in (getattr(row, "backup_btn", None),
                  getattr(row, "restore_btn", None),
                  getattr(row, "delete_btn", None)):
            if b is not None:
                b.setEnabled(True)
        self.status.setText("")
        toast(self, t(key, err=err))
