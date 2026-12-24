"""HealthDialog — 实例体检报告（在「启动前模组冲突预检」之上扩展）。

对实例做一次静态体检（``core.instance_health.scan_health``），把发现按分区
（模组冲突 / 性能模组 / JVM 与内存 / Java / 启动参数）渲染成可读报告：每条带
严重度色标、发生了什么、涉及哪些 .jar、怎么修，以及——当该项是本地安全修复
时——一个「修复」按钮。底部支持「重新体检」与「一键修复安全项」。

修复只改实例字段并保存，不联网、不动用户游戏文件。

保留 ``ModCheckDialog`` / ``open_check_dialog`` 作为兼容别名，避免遗漏调用点。
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QScrollArea, QWidget, QFrame,
)
from .theme import COLORS
from .i18n import t, loader_name
from . import ui_kit
from .core import mod_check
from .frameless import TitleBar, enable_panel_window_chrome
from .fix_feedback import FeedbackBar, report
from .panel_shell import PanelCloseMixin, PanelShellMixin

_SEV_COLOR = {
    mod_check.SEV_CRITICAL: "#EF4444",
    mod_check.SEV_WARNING: "#F59E0B",
    mod_check.SEV_INFO: COLORS.get("text_sub", "#6B7280"),
}


def _family_name(family: str) -> str:
    """把 family 值（fabric/quilt/forge）转成可读加载器名。"""
    try:
        return loader_name(family)
    except Exception:  # noqa: BLE001
        return family or "?"


def _localize(f) -> tuple[str, str, str]:
    """返回 (title, reason, suggestion) 的本地化文案。"""
    meta = dict(f.meta or {})
    if f.kind == "loader_mismatch":
        meta["family"] = _family_name(meta.get("family", ""))
        meta["inst_loader"] = _family_name(meta.get("inst_loader", ""))
    title = t(f.title, default=f.kind)
    reason = t(f.reason, default="", **meta)
    suggestion = t(f.suggestion, default="", **meta)
    return title, reason, suggestion


class HealthPanel(PanelCloseMixin, QWidget):
    """实例体检面板（**页内**）。

    round-195：原来是 QDialog 弹窗，现改为页内换页 ——
    体检是与实例强相关的信息，放进实例页里能一直看到"在给哪个实例体检"。
    窗口壳 :class:`HealthDialog` 保留给历史调用点。
    """

    closed = Signal()      # 页内：请求返回
    # round-261：修复 / 忽略 / 补装成功后通知宿主失效缓存并刷首页摘要。
    # 和皮肤窗同一套模式：changed 只发一次，模态壳关闭后再做兜底补刷。
    changed = Signal(str)

    def __init__(self, inst, result: dict, mgr=None, parent=None):
        super().__init__(parent)
        self.inst = inst
        self.mgr = mgr
        self._result = result or {}
        self._first_render = True
        self._as_window = False
        self._parent_notified = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── 标题栏：页内模式用普通标题（返回按钮由外层提供）；窗口模式用
        #    frameless TitleBar。两者共用同一份内容。
        self.titlebar = TitleBar(self, title=t("health.dialog_title"), height=38)
        root.addWidget(self.titlebar)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 12, 20, 16)
        bl.setSpacing(12)
        root.addWidget(body, stretch=1)

        # ── frameless + DWM shadow + win11 rounded corners（仅窗口模式）──
        self._frameless = None

        # header（desc 随体检结果刷新）
        self.header = ui_kit.page_header(t("health.title"), "")
        bl.addWidget(self.header)

        # scrollable finding cards（按分区）
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._inner = QWidget()
        self._list = QVBoxLayout(self._inner)
        self._list.setContentsMargins(0, 0, 8, 0)
        self._list.setSpacing(10)
        self._scroll.setWidget(self._inner)
        bl.addWidget(self._scroll, stretch=1)

        # bottom actions
        row = QHBoxLayout()
        self.rescan_btn = ui_kit.make_button(
            t("health.rescan"), on_click=self._rescan, min_h=36)
        self.fixall_btn = ui_kit.make_button(
            t("health.fix_all"), kind="accent", on_click=self._fix_all, min_h=36)
        # round-248：恢复被忽略的误报（默认隐藏，有忽略项时显示）
        self.restore_ignored_btn = ui_kit.make_button(
            t("health.ignore_restore"), on_click=self._restore_ignored, min_h=36)
        self.restore_ignored_btn.setVisible(False)
        self.close_btn = ui_kit.make_button(
            t("common.close"), on_click=self._on_close, min_h=36)
        row.addWidget(self.rescan_btn)
        row.addStretch(1)
        row.addWidget(self.restore_ignored_btn)
        row.addWidget(self.fixall_btn)
        row.addWidget(self.close_btn)
        bl.addLayout(row)

        # round-163 建了反馈条；round-209 换成三条一键修复入口共用的
        # fix_feedback.FeedbackBar —— 同一套控件 / 样式 / 上报逻辑，不再各写一份。
        self.note_lbl = FeedbackBar(self)
        self.fix_note = self.note_lbl
        bl.addWidget(self.note_lbl)

        self._render(self._result)

    def _notify_parent(self) -> None:
        """修复/忽略/补装后只通知一次宿主，避免模态兜底再刷一遍。"""
        if self._parent_notified:
            return
        self._parent_notified = True
        self.changed.emit(str(getattr(self.inst, "id", "") or ""))

    def enable_window_chrome(self) -> None:
        """窗口模式：补上 frameless 标题栏与圆角（页内模式不需要）。"""
        if self._frameless is not None:
            return
        self._frameless = enable_panel_window_chrome(self)

    # ── 渲染 ──────────────────────────────────────────────────────────────
    def _clear_list(self) -> None:
        while self._list.count():
            item = self._list.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _render(self, result: dict) -> None:
        self._clear_list()
        findings = result.get("findings") or []
        groups = result.get("groups") or []
        n_fix = int(result.get("fixable", 0) or 0)
        n_ignored = int(result.get("ignored", 0) or 0)

        from .core import health_ignore
        has_ignored = health_ignore.ignored_count(
            str(getattr(self.inst, "id", "") or "")) > 0
        self.restore_ignored_btn.setVisible(has_ignored)

        try:
            _desc = (t("health.summary", n=len(findings), f=n_fix) if findings
                     else t("health.ok_desc"))
            if n_ignored:
                _desc += "  ·  " + t("health.ignored_suffix", n=n_ignored)
            self.header.desc_lbl.setText(_desc)
        except Exception:  # noqa: BLE001 - desc 刷新失败不影响报告
            pass

        if not findings:
            self.fixall_btn.setEnabled(False)
            self.fixall_btn.setToolTip(t("health.fix_all_none_hint"))
            if n_ignored:
                hint = QLabel(t("health.all_ignored_hint", n=n_ignored))
                hint.setProperty("cls", "sub")
                hint.setWordWrap(True)
                self._list.addWidget(hint)
            self._list.addStretch(1)
            return

        for g in groups:
            head = ui_kit.group_label(t(f"health.groups.{g['key']}"))
            self._list.addWidget(head)
            for f in g["findings"]:
                self._list.addWidget(self._build_card(f))

        self._list.addStretch(1)
        self.fixall_btn.setEnabled(n_fix > 0)
        self.fixall_btn.setToolTip(
            t("health.fix_all_hint") if n_fix > 0
            else t("health.fix_all_none_hint"))

        if self._first_render:
            self._first_render = False
            try:
                from . import effects
                effects.fade_in_widget(self._inner)
            except Exception:  # noqa: BLE001 - 动效失败不影响展示
                pass

    def _build_card(self, f) -> "_FindingCard":
        color = _SEV_COLOR.get(f.severity, COLORS["text_sub"])
        title, reason, suggestion = _localize(f)
        actions: list[tuple[str, object]] = []
        for fx in [getattr(f, "fix", None)] + list(getattr(f, "extra_fixes", []) or []):
            if not isinstance(fx, dict):
                continue
            try:
                label = t(fx.get("label") or "health.fix",
                          **(fx.get("label_kwargs") or {}))
            except Exception:  # noqa: BLE001
                label = t("health.fix")
            actions.append((
                label,
                (lambda _checked=False, ff=f, fxx=fx: self._apply(ff, fxx)),
            ))
        # round-248：每条发现都能「忽略」——扫描判据是启发式的，玩家实例
        # 明明能玩却被误报时要能压掉，避免每次体检都被同一条假阳性淹没。
        actions.append((
            t("health.ignore"),
            (lambda _checked=False, ff=f: self._ignore(ff)),
        ))
        return _FindingCard(
            color, t(f"health.sev.{f.severity}"), title, reason, suggestion,
            list(f.filenames or []), actions)

    def _ignore(self, f) -> None:
        """忽略这条发现（持久化到 data/health_ignored.json），随后重扫。"""
        from .core import health_ignore
        inst_id = str(getattr(self.inst, "id", "") or "")
        if not inst_id:
            self._note(t("health.ignore_no_instance"), "warning")
            return
        try:
            health_ignore.add(inst_id, f, _localize(f)[0])
        except Exception as e:  # noqa: BLE001
            self._note(t("health.ignore_failed", e=str(e)), "warning")
            return
        self._note(t("health.ignored_done"))
        self._notify_parent()
        self._rescan()

    def _restore_ignored(self) -> None:
        """恢复本实例所有被忽略项（底部按钮）。"""
        from .core import health_ignore
        inst_id = str(getattr(self.inst, "id", "") or "")
        n = health_ignore.clear_instance(inst_id)
        self._note(t("health.ignore_restored", n=n) if n
                   else t("health.ignore_none"))
        self._notify_parent()
        self._rescan()

    # ── 动作 ──────────────────────────────────────────────────────────────
    def _apply(self, f, fix: dict | None = None) -> None:
        fx = fix if fix is not None else getattr(f, "fix", None)
        # 网络补装：apply_fix 只改实例字段，绝不能在这里联网。
        if isinstance(fx, dict) and fx.get("mode") == "install":
            self._run_install()
            return
        from .core import instance_health
        try:
            label = t((fx or {}).get("label") or "health.fix",
                      **((fx or {}).get("label_kwargs") or {}))
        except Exception:  # noqa: BLE001
            label = t("health.fix")
        changed = bool(instance_health.apply_fix(self.inst, fx))
        if changed and self.mgr:
            self.mgr.save(self.inst)
        self._note(t("health.applied", label=label) if changed
                   else t("health.no_change"))
        if changed:
            self._notify_parent()
        self._rescan()

    def _note(self, text: str, tone: str = "info") -> None:
        report(self, text, tone)

    # ── 网络补装（round-163）─────────────────────────────────────────────
    # ── 补装进度框的暂停 / 继续 / 重试 / 取消（round-271 F-029）───────────
    # 旧实现只连了 status/progress/step/speed + finished/error，进度框四个按钮
    # 的信号全部悬空；失败还直接关框弹裸 QMessageBox，玩家无法重试。
    # 这里按主窗 _dl_workers 的协作式中断口径复用同一个对话框。
    def _run_install(self) -> None:
        """体检里点「补装」→ 复用启动进度对话框 + 安装 Worker。"""
        if getattr(self, "_installing", False):
            return
        from PySide6.QtCore import QTimer
        from .launch_dialog import LaunchProgressDialog

        dlg = getattr(self, "_install_dlg", None)
        if dlg is not None:
            try:
                dlg.isVisible()  # 已销毁的 C++ 对象会抛 RuntimeError
            except RuntimeError:
                dlg = None
        if dlg is None:
            dlg = LaunchProgressDialog(self.inst, self, mode="download")
            # 四信号只在建框时连一次；暂停/恢复/重试复用同一对象不会重复触发。
            dlg.cancel_requested.connect(self._cancel_install)
            dlg.pause_requested.connect(self._pause_install)
            dlg.resume_requested.connect(self._resume_install)
            dlg.retry_requested.connect(self._retry_install)
            self._install_dlg = dlg
        self._installing = True
        self._install_cancel_mode = ""
        self._install_stopping = None
        self.close_btn.setEnabled(False)
        self._note(t("health.installing"))
        if not dlg.isVisible():
            dlg.show()
        self._start_install_worker(dlg)

    def _start_install_worker(self, dlg) -> None:
        """创建并接线一个 install_instance Worker（暂停/重试复用同一 dlg）。"""
        try:
            from .settings_dialog import load_config
            cfg = load_config()
        except Exception:  # noqa: BLE001 - 无配置就按默认
            cfg = {}
        from .core.install import install_instance
        from .worker import ProgressWorker
        worker = ProgressWorker(
            install_instance, self.inst,
            java_auto=bool(cfg.get("java_auto", True)),
            java_path=(cfg.get("java_path") or ""),
            mirror=cfg.get("download_mirror", "official"),
            proxy=cfg.get("download_proxy", ""),
        )
        worker.status.connect(dlg.set_status_text)
        worker.progress.connect(dlg.set_progress)
        worker.step.connect(dlg.set_step)
        worker.speed.connect(dlg.set_speed)
        worker.finished.connect(self._on_install_finished)
        worker.error.connect(self._on_install_error)
        # 线程对象必须持有引用，否则可能被回收导致信号丢失。
        self._install_worker = worker
        worker.start()

    def _on_install_finished(self, _result=None) -> None:
        self._installing = False
        self._install_worker = None
        self._install_stopping = None
        self.close_btn.setEnabled(True)
        dlg = getattr(self, "_install_dlg", None)
        if dlg is not None:
            try:
                dlg.mark_done(t("health.install_done"))
                from PySide6.QtCore import QTimer
                QTimer.singleShot(600, dlg.accept)
            except Exception:  # noqa: BLE001 - 对话框已关闭
                pass
        if self.mgr:
            self.mgr.save(self.inst)
        self._note(t("health.install_done"))
        self._notify_parent()
        self._rescan()

    def _on_install_error(self, msg: str) -> None:
        # 保留对话框 + mark_failed → 玩家能点「重试下载」，不再弹裸 QMessageBox。
        self._installing = False
        self._install_worker = None
        self.close_btn.setEnabled(True)
        dlg = getattr(self, "_install_dlg", None)
        if dlg is not None:
            try:
                # 失败原因已由 mark_failed 以醒目红字显示在保留的进度框里，
                # 不再额外弹 toast / QMessageBox（避免窗口套窗口与离屏模态）。
                dlg.mark_failed(msg or "—")
            except RuntimeError:  # C++ 对象已删除
                pass

    def _pause_install(self) -> None:
        w = getattr(self, "_install_worker", None)
        dlg = getattr(self, "_install_dlg", None)
        if dlg is None or w is None:
            return
        try:
            running = bool(w.isRunning())
        except RuntimeError:
            running = False
        if not running:
            dlg.mark_paused(t("launch.dl_paused"))
            return
        from PySide6.QtCore import QTimer
        self._install_cancel_mode = "pause"
        self._install_stopping = w
        self._install_worker = None
        w.abort()
        QTimer.singleShot(300, self._poll_install_stopping)

    def _cancel_install(self) -> None:
        from PySide6.QtCore import QTimer
        dlg = getattr(self, "_install_dlg", None)
        w = getattr(self, "_install_worker", None)
        running = False
        if w is not None:
            try:
                running = bool(w.isRunning())
            except RuntimeError:
                running = False
        if w is None or not running:
            # 暂停中的任务没有活跃 Worker，直接给终态并收框。
            self._installing = False
            self._install_cancel_mode = ""
            self.close_btn.setEnabled(True)
            if dlg is not None:
                try:
                    dlg.mark_cancelled(t("launch.dl_cancelled"))
                    QTimer.singleShot(600, dlg.close)
                except RuntimeError:
                    pass
            self._note(t("launch.cancelled"))
            return
        self._install_cancel_mode = "cancel"
        self._install_stopping = w
        self._install_worker = None
        w.abort()
        QTimer.singleShot(300, self._poll_install_stopping)

    def _poll_install_stopping(self) -> None:
        from PySide6.QtCore import QTimer
        w = getattr(self, "_install_stopping", None)
        if w is not None:
            try:
                still = bool(w.isRunning())
            except RuntimeError:
                still = False
            if still:
                QTimer.singleShot(300, self._poll_install_stopping)
                return
        self._install_stopping = None
        mode = getattr(self, "_install_cancel_mode", "")
        self._install_cancel_mode = ""
        self._installing = False
        self.close_btn.setEnabled(True)
        dlg = getattr(self, "_install_dlg", None)
        if dlg is None:
            return
        try:
            if mode == "pause":
                dlg.mark_paused(t("launch.dl_paused"))
                self._note(t("launch.dl_paused"))
            else:
                dlg.mark_cancelled(t("launch.dl_cancelled"))
                QTimer.singleShot(1200, dlg.close)
                self._note(t("launch.cancelled"))
        except RuntimeError:
            pass

    def _resume_install(self) -> None:
        self._restart_install(after_failure=False)

    def _retry_install(self) -> None:
        self._restart_install(after_failure=True)

    def _restart_install(self, *, after_failure: bool) -> None:
        from PySide6.QtCore import QTimer
        dlg = getattr(self, "_install_dlg", None)
        if dlg is None or getattr(self, "_installing", False):
            return
        stopping = getattr(self, "_install_stopping", None)
        if stopping is not None:
            try:
                still = bool(stopping.isRunning())
            except RuntimeError:
                still = False
            if still:
                # 线程尚未停下：按钮回到原态并提示稍候，防止重复建 Worker。
                if after_failure:
                    dlg.mark_failed(t("launch.retry_wait"))
                else:
                    dlg.mark_paused(t("launch.resume_wait"))
                return
        self._install_stopping = None
        self._install_cancel_mode = ""
        self._installing = True
        self.close_btn.setEnabled(False)
        self._note(t("health.installing"))
        dlg.mark_resumed(t("launch.resuming"))
        QTimer.singleShot(0, lambda: self._start_install_worker(dlg))

    def _fix_all(self) -> None:
        """一键修复安全项。

        round-194 修：原来这里调 ``toast(self, ...)`` —— 体检对话框没有主窗口
        的浮层能力，``toast`` 会**回落到模态 QMessageBox**，在 frameless 对话框
        后面弹出来，玩家看不到 → 「点了没反应」「一点提示都没有」。
        现在改成**对话框内的那条反馈行**（永远可见、不打断、不阻塞）。

        同时逐条应用并捕获异常：任何一条修复失败都不该让整批静默。
        """
        from .core import instance_health
        # round-209：点击瞬间就给可见反馈，批量修复期间不再像「卡住没反应」。
        report(self, t("fix.progress"), "busy")
        findings = self._result.get("findings") or []
        applied: list[str] = []
        failed: list[str] = []
        for f in findings:
            fx = getattr(f, "fix", None)
            if not isinstance(fx, dict):
                continue
            if fx.get("safety", instance_health.FIX_SAFE) != \
                    instance_health.FIX_SAFE:
                continue
            # round-261：补装类走对话框的专门安装入口，不在「本地一键修」里
            # 计次也不假装执行（apply_fix 对它们恒返回 False）。
            if fx.get("mode") == "install":
                continue
            try:
                label = t(fx.get("label") or "health.fix",
                          **(fx.get("label_kwargs") or {}))
                # t() 缺参数会原样留下 {advised} 之类占位符 —— 不能漏进玩家 UI。
                if "{" in label:
                    label = t("health.fix")
            except Exception:  # noqa: BLE001
                label = t("health.fix")
            try:
                if instance_health.apply_fix(self.inst, fx):
                    applied.append(label)
            except Exception as exc:  # noqa: BLE001 - 单条失败不吞整批
                failed.append("%s(%s)" % (label, exc))
        if applied and self.mgr:
            self.mgr.save(self.inst)
        if applied:
            self._notify_parent()
        self._rescan()
        if applied:
            msg = t("health.fixed_toast", n=len(applied)) + "\n" + \
                "、".join(applied)
            if failed:
                msg += "\n" + t("health.fix_partial", e="、".join(failed))
            self._note(msg, "warn" if failed else "ok")
        elif failed:
            self._note(t("health.fix_failed", e="、".join(failed)), "warn")
        else:
            self._note(t("health.fix_none"), "info")

    def _rescan(self) -> None:
        from .core import instance_health
        try:
            from .settings_dialog import load_config
            cfg = load_config()
        except Exception:  # noqa: BLE001 - 无全局配置就只看实例字段
            cfg = None
        self._result = instance_health.scan_health(self.inst, cfg)
        self._render(self._result)


class _FindingCard(QFrame):
    def __init__(self, color: str, sev_text: str, title: str, reason: str,
                 suggestion: str, filenames: list[str],
                 actions: list | None = None):
        super().__init__()
        # 走主题 QSS 的 QFrame[cls="card"]，随明暗主题自动切换，避免内联硬编码色。
        self.setProperty("cls", "card")
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(6)

        # 标题行：标题 + 右侧严重度徽标
        head = QHBoxLayout()
        head.setSpacing(8)
        title_lbl = QLabel(title)
        title_lbl.setStyleSheet(
            f"font-size: 15px; font-weight: 800; color: {color};")
        head.addWidget(title_lbl)
        head.addStretch(1)
        sev_lbl = QLabel(sev_text)
        sev_lbl.setStyleSheet(
            f"font-size: 11px; font-weight: 700; color: {color};")
        head.addWidget(sev_lbl)
        v.addLayout(head)

        if reason:
            r_lbl = QLabel(reason)
            r_lbl.setWordWrap(True)
            r_lbl.setStyleSheet(f"color: {COLORS['text_main']}; font-size: 13px;")
            v.addWidget(r_lbl)

        if filenames:
            fnlbl = QLabel("  ·  ".join(filenames))
            fnlbl.setWordWrap(True)
            fnlbl.setStyleSheet(
                f"color: {COLORS.get('text_sub', '#6B7280')};"
                "font-family: Consolas, monospace; font-size: 12px;")
            v.addWidget(fnlbl)

        if suggestion:
            s_lbl = QLabel("→ " + suggestion)
            s_lbl.setWordWrap(True)
            s_lbl.setStyleSheet(f"color: {COLORS.get('text_sub', '#6B7280')}; font-size: 12px;")
            v.addWidget(s_lbl)

        if actions:
            brow = QHBoxLayout()
            brow.addStretch(1)
            for fix_label, on_fix in actions:
                brow.addWidget(ui_kit.make_button(
                    fix_label, kind="surface", on_click=on_fix, min_h=30))
            v.addLayout(brow)


# 兼容别名：既有调用点继续可用。


class HealthDialog(PanelShellMixin, QDialog):
    """**兼容壳**：窗口模式（历史调用点）。内部就是 :class:`HealthPanel`。"""

    changed = Signal(str)

    def __init__(self, inst, result: dict, mgr=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("health.dialog_title"))
        self.setMinimumSize(600, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.panel = HealthPanel(inst, result, mgr=mgr, parent=self)
        self.panel.enable_window_chrome()
        lay.addWidget(self.panel)
        self.panel.closed.connect(self.accept)
        self.panel.changed.connect(self.changed)



# 兼容别名（放在壳类之后，避免前向引用）
ModCheckDialog = HealthDialog


def open_health_dialog(parent, inst, mgr=None) -> None:
    """便捷入口：扫描一次并弹体检报告（UI 线程，静态读取，毫秒级）。

    ``mgr`` 为实例管理器；传入时「修复」会落盘保存，不传则只读展示。
    """
    from .core import instance_health
    try:
        from .settings_dialog import load_config
        cfg = load_config()
    except Exception:  # noqa: BLE001
        cfg = None
    result = instance_health.scan_health(inst, cfg)
    dlg = HealthDialog(inst, result, mgr=mgr, parent=parent)

    def _parent_refresh(iid: str) -> None:
        from .core import home_summary
        home_summary.invalidate(iid)
        win = parent.window() if hasattr(parent, "window") else None
        home = getattr(parent, "home", None) or getattr(win, "home", None)
        if home is not None and hasattr(home, "_refresh"):
            try:
                home._refresh()
            except Exception:  # noqa: BLE001
                pass

    dlg.changed.connect(_parent_refresh)
    dlg.exec()
    # 模态路径兜底：面板没发过 changed 但宿主需要刷新时补一次。
    if not getattr(dlg.panel, "_parent_notified", False):
        _parent_refresh(str(getattr(inst, "id", "") or ""))


def open_check_dialog(parent, inst) -> None:
    """旧入口（模组冲突预检）保留：转调体检对话框，只诊断不保存。"""
    open_health_dialog(parent, inst, mgr=None)
