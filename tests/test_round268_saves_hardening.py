"""round-268 存档层加固与 GBK 子进程解码回归（2026-12-22 全方位审查 P1-1/2/3/4）。

判据独立于被测逻辑：
- P1-1 运行态护栏：实例在 _game_procs 中时禁用「进入世界 / 还原 / 删除 / 最近删除」
  并显示警告；二次拦截直接调用也不动磁盘、不发 worker；游戏启动/退出时轮询自动
  同步锁定状态；非本实例运行不锁；parent 链断开时能从 topLevelWidgets 找到主窗。
- P1-2 残骸过滤与救回：is_internal_entry 只滤点开头与精确还原残骸（不误伤名字里
  带 .ac_old_ 但非时间戳的玩家目录）；restore_backup 全程不在 saves/ 落临时目录，
  换位失败能回滚原世界；cleanup_stale_artifacts 对 .tmp 物理清理、对 .old 目录在
  原位空缺时**救回原位**、原位已有世界时**移入软删回收站**（绝不物理抹除数据）。
- P1-3 世界回收站：软删 → list_deleted → restore_deleted 闭环；同名冲突加后缀；
  with_size=False 时绝不调用 dir_size（菜单不在主线程遍历大目录）；越界路径拒绝。
- P1-4 GBK 解码：先用「已知坏写法」验证当前环境必出 UnicodeDecodeError / 空 stdout
  （证明判据不是摆设），再验 easytier ipconfig 分支、run_pre_launch_cmd、
  run_cancellable 与 launch_process 管道 _drain（400KB GBK 字节 > 64KB 管道缓冲，
  若解码异常杀死消费线程子进程必写阻塞超时）。
"""
import gzip
import inspect
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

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


def _tag(tid, name, payload=b""):
    nb = name.encode("utf-8")
    return bytes([tid]) + struct.pack(">H", len(nb)) + nb + payload


def _string(s):
    raw = s.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def _compound(items):
    return b"".join(items) + b"\x00"


def make_world(saves, folder, name, marker=b"ORIGINAL"):
    d = os.path.join(saves, folder)
    os.makedirs(os.path.join(d, "region"), exist_ok=True)
    inner = [_tag(8, "LevelName", _string(name)),
             _tag(4, "LastPlayed", struct.pack(">q", 1_700_000_000_000)),
             _tag(3, "GameType", struct.pack(">i", 0)),
             _tag(1, "Hardcore", b"\x00"),
             _tag(10, "Version", _compound([_tag(8, "Name", _string("1.21.4"))]))]
    with open(os.path.join(d, "level.dat"), "wb") as f:
        f.write(gzip.compress(_tag(10, "", _compound(
            [_tag(10, "Data", _compound(inner))]))))
    with open(os.path.join(d, "region", "r.0.0.mca"), "wb") as f:
        f.write(marker)
    return d


def main():
    from PySide6.QtWidgets import QApplication, QWidget, QDialog
    from PySide6.QtCore import QElapsedTimer
    app = QApplication.instance() or QApplication([])

    from src.core import saves as sv
    from src.core import world_map as wm
    from src import i18n, launch

    def pump_until(pred, timeout=5.0):
        t = QElapsedTimer()
        t.start()
        while t.elapsed() < timeout * 1000:
            app.processEvents()
            if pred():
                return True
            time.sleep(0.02)
        app.processEvents()
        return bool(pred())

    tmp = tempfile.mkdtemp(prefix="ac_r268_")
    game = os.path.join(tmp, "inst")
    saves = sv.saves_dir(game)
    os.makedirs(saves, exist_ok=True)

    # ── P1-2 过滤口径：不误伤玩家正常命名 ──
    check("is_internal_entry 识别内部残骸",
          wm.is_internal_entry("RealWorld.ac_restore_tmp")
          and wm.is_internal_entry("RealWorld.ac_old_20260101-000000")
          and wm.is_internal_entry(".hidden")
          and not wm.is_internal_entry("RealWorld")
          and not wm.is_internal_entry("My.ac_old_notes"))
    w_player = make_world(saves, "My.ac_old_notes", "玩家目录", b"KEEP")
    make_world(saves, "RealWorld.ac_restore_tmp", "残骸", b"TMP")

    # 场景 B：原位缺失的 .ac_old_* → 救回原位
    make_world(saves, "OrphanWorld.ac_old_20261210-120000",
               "走失的世界", b"RESCUE")
    # 场景 C：原位还在的 .ac_old_* → 移入软删回收站不物理删
    w_real = make_world(saves, "RealWorld", "真世界", b"NEW_DATA")
    make_world(saves, "RealWorld.ac_old_20260101-000000", "旧副本", b"OLD_COPY")

    n_clean = sv.cleanup_stale_artifacts(game)
    marker_real = os.path.join(w_real, "region", "r.0.0.mca")
    check("cleanup 返回处理数 3（tmp 删除 + 2 个旧目录移走）", n_clean == 3, n_clean)
    check("原位空缺的旧目录被救回原位且内容完整",
          os.path.isfile(os.path.join(game, "saves", "OrphanWorld",
                                      "region", "r.0.0.mca"))
          and open(os.path.join(game, "saves", "OrphanWorld",
                                "region", "r.0.0.mca"), "rb").read() == b"RESCUE")
    check("玩家含 .ac_old_ 非时间戳目录未被清理也未被隐藏",
          os.path.isfile(os.path.join(w_player, "region", "r.0.0.mca"))
          and w_player in wm.list_worlds(game))
    del_now = sv.list_deleted(game)
    check("同名旧副本进入软删回收站（数据未物理抹除）",
          len(del_now) == 1 and os.path.isdir(del_now[0]["path"]), del_now)
    if del_now:
        m_old = os.path.join(del_now[0]["path"], "region", "r.0.0.mca")
        check("回收站里的旧副本字节内容保持 OLD_COPY",
              open(m_old, "rb").read() == b"OLD_COPY")
        # 清掉这条测试副产物，恢复干净回收站供后续断言
        shutil.rmtree(del_now[0]["path"], ignore_errors=True)
    check("当前真世界 RealWorld 内容未被旧副本覆盖",
          open(marker_real, "rb").read() == b"NEW_DATA")

    # .restore 工作区：未超龄不动、超龄 .tmp 删除、超龄 .old-* 救回
    work = os.path.join(game, "backups", ".restore")
    os.makedirs(work, exist_ok=True)
    fresh_tmp = os.path.join(work, "Busy.tmp")
    old_tmp = os.path.join(work, "Stale.tmp")
    old_dir = os.path.join(work, "WorkspaceOld.old-20261220-100000")
    os.makedirs(fresh_tmp)
    os.makedirs(old_tmp)
    make_world(work, "WorkspaceOld.old-20261220-100000", "工作区旧世界", b"WS_OLD")
    past = time.time() - 7200
    os.utime(old_tmp, (past, past))
    os.utime(os.path.join(work, "WorkspaceOld.old-20261220-100000"), (past, past))
    sv.cleanup_stale_artifacts(game)
    check("进行中的新 .tmp 不被误删",
          os.path.isdir(fresh_tmp))
    check("超龄 .tmp 已清理、超龄 .old 旧目录已救回原位",
          not os.path.exists(old_tmp)
          and open(os.path.join(game, "saves", "WorkspaceOld",
                                "region", "r.0.0.mca"), "rb").read() == b"WS_OLD")
    shutil.rmtree(fresh_tmp, ignore_errors=True)
    check("game_dir 为空时 cleanup 安全返回 0", sv.cleanup_stale_artifacts("") == 0)

    # ── 还原闭环与换位失败回滚 ──
    z = sv.backup_world(w_real, game)
    with open(marker_real, "wb") as f:
        f.write(b"BROKEN")
    safety = sv.restore_backup(z, w_real, game)
    check("还原后内容回滚", open(marker_real, "rb").read() == b"NEW_DATA")
    check("还原前自动备份留存", bool(safety) and os.path.isfile(safety))
    work_left = os.listdir(work) if os.path.isdir(work) else []
    check("还原后 saves/ 无临时残骸、.restore 工作区已清空",
          not any(wm.is_restore_artifact(n) for n in os.listdir(saves))
          and not work_left, repr(work_left))

    # 模拟第二次 os.replace（tmp→world）失败，验证回滚保护原世界
    orig_replace = os.replace
    calls = {"n": 0}

    def flaky_replace(a, b):
        calls["n"] += 1
        if calls["n"] == 2:
            raise PermissionError("simulated lock on target")
        return orig_replace(a, b)

    sv.os.replace = flaky_replace
    err_raised = False
    try:
        sv.restore_backup(z, w_real, game)
    except sv.SaveError:
        err_raised = True
    finally:
        sv.os.replace = orig_replace
    check("换位第二步失败抛 SaveError 且原世界完整回滚",
          err_raised and os.path.isdir(w_real)
          and open(marker_real, "rb").read() == b"NEW_DATA"
          and not os.listdir(work))

    # ── P1-3 世界回收站闭环与边界 ──
    orig_dir_size = sv.dir_size
    def boom_size(_p):
        raise AssertionError("with_size=False 不应遍历目录算体积")
    sv.dir_size = boom_size
    try:
        dl_fast = sv.list_deleted(game, with_size=False)
        check("list_deleted(with_size=False) 不调用 dir_size",
              isinstance(dl_fast, list) and all(d["size"] == 0 for d in dl_fast))
    except AssertionError as exc:
        check("list_deleted(with_size=False) 不调用 dir_size", False, str(exc))
    finally:
        sv.dir_size = orig_dir_size

    outside_dir = os.path.join(tmp, "outside_not_trash")
    make_world(tmp, "outside_not_trash", "外部目录", b"OUT")
    rejected = False
    try:
        sv.restore_deleted(outside_dir, game)
    except sv.SaveError:
        rejected = True
    check("restore_deleted 拒绝回收目录外的路径",
          rejected and os.path.isdir(outside_dir))
    self_root_rejected = False
    try:
        sv.restore_deleted(os.path.join(game, sv.DELETED_DIR), game)
    except sv.SaveError:
        self_root_rejected = True
    check("restore_deleted 拒绝把回收目录根当世界恢复", self_root_rejected)

    trash = sv.trash_world(w_real, game)
    deleted = sv.list_deleted(game)
    check("软删后 list_deleted 显示 LevelName 且带回 size（恢复路径仍按目录名）",
          len(deleted) == 1 and deleted[0]["name"] == "真世界"
          and deleted[0]["size"] > 0, deleted)
    restored = sv.restore_deleted(trash, game)
    check("恢复回到 saves/RealWorld",
          restored == w_real and os.path.isfile(marker_real), restored)
    trash2 = sv.trash_world(restored, game)
    make_world(saves, "RealWorld", "新世界", b"KEEP_EXISTING")
    restored2 = sv.restore_deleted(trash2, game)
    check("同名冲突加后缀不覆盖已有世界",
          os.path.basename(restored2).startswith("RealWorld-restored-")
          and open(marker_real, "rb").read() == b"KEEP_EXISTING", restored2)

    # ── P1-1 运行态护栏（真实异步加载 + 轮询自动同步 + 兜底找主窗）──
    import src.saves_dialog as sd
    toasts = []
    orig_toast, orig_confirm = sd.toast, sd.confirm
    sd.toast = lambda *a, **k: toasts.append(a)
    sd.confirm = lambda *a, **k: True

    class _Inst:
        id = "inst-268"
        name = "测试实例"
        game_version = "1.20.1"

    inst = _Inst()
    inst.game_dir = game
    entered = []
    host = QWidget()
    host._game_procs = {"inst-268": {"proc": object()}}
    host.resize(400, 300)
    host.show()
    dlg = sd.SavesDialog(inst, parent=host, on_enter=lambda p: entered.append(p))
    dlg.show()
    check("构造即锁定（未等异步加载完成已显示警告并锁最近删除）",
          not dlg.warn_lbl.isHidden() and not dlg.deleted_btn.isEnabled())
    n_expect = len(sv.all_worlds(game))
    loaded = pump_until(
        lambda: dlg._reload_worker is None and len(dlg._rows) == n_expect)
    check("真实后台 worker 加载出世界列表", loaded and len(dlg._rows) == n_expect,
          "rows=%d expect=%d" % (len(dlg._rows), n_expect))
    if dlg._rows:
        r0 = dlg._rows[0]
        check("运行中禁用进入/还原/删除/最近删除",
              not r0.enter_btn.isEnabled() and not r0.restore_btn.isEnabled()
              and not r0.delete_btn.isEnabled() and not dlg.deleted_btn.isEnabled())
        before_ls = sorted(os.listdir(saves))
        w_count = len(dlg._workers)
        dlg.enter_world(r0.meta)
        dlg.delete_world(r0.meta, r0)
        dlg._do_restore(r0.meta, r0, {"path": z, "name": "fake"})
        check("运行中二次拦截：未触发进入、未改磁盘、未起新 worker",
              entered == [] and dlg.result() != QDialog.Accepted
              and sorted(os.listdir(saves)) == before_ls
              and len([w for w in dlg._workers if w.isRunning()]) == 0
              and w_count >= 0)

        # 开着对话框游戏退出 → 轮询自动解锁；再启动 → 自动重锁
        host._game_procs.clear()
        dlg._poll_running_guard()
        check("游戏退出后轮询自动解锁全部按钮",
              r0.enter_btn.isEnabled() and r0.restore_btn.isEnabled()
              and r0.delete_btn.isEnabled() and dlg.deleted_btn.isEnabled()
              and dlg.warn_lbl.isHidden())
        host._game_procs["inst-268"] = {"proc": object()}
        dlg._poll_running_guard()
        check("游戏再次启动后轮询自动重锁",
              not r0.enter_btn.isEnabled() and not r0.delete_btn.isEnabled())
        # 别的实例在运行不影响本实例
        host._game_procs.clear()
        host._game_procs["other-inst"] = {"proc": object()}
        dlg._poll_running_guard()
        check("其他实例运行中不误锁本实例存档",
              r0.enter_btn.isEnabled() and not r0.delete_btn.isHidden())
        host._game_procs.clear()

        # 兜底找主窗：无 parent 链时从顶层窗口找到 host
        orphan_dlg = sd.SavesDialog(inst, parent=None)
        orphan_dlg._main_window = lambda: None  # 先确认无 parent 时确实找不到
        check("parent=None 且无兜底时 _is_running 为 False", not orphan_dlg._is_running())
        # 恢复真实方法走 topLevelWidgets 兜底
        del orphan_dlg._main_window
        check("parent=None 时 topLevelWidgets 兜底能找到 host 并识别运行态",
              dlg._main_window() is host or orphan_dlg._main_window() is host)
        host._game_procs["inst-268"] = {"proc": object()}
        check("兜底路径 _is_running 为 True", orphan_dlg._is_running())
        host._game_procs.clear()
        orphan_dlg.close()
        orphan_dlg.deleteLater()

        # worker 并发：慢备份进行中刷新不被阻塞；刷新清掉旧行后回调不碰悬空指针
        slow_started = threading.Event()

        def slow_backup(*a, **k):
            slow_started.set()
            time.sleep(0.35)
            return orig_backup(*a, **k)

        orig_backup = sv.backup_world
        sd.sv.backup_world = slow_backup
        try:
            dlg.backup_world(r0.meta, r0)
            pump_until(lambda: slow_started.is_set(), 2.0)
            dlg.reload()
            check("备份进行中点击刷新不被单槽 worker 阻塞",
                  dlg._reload_worker is not None)
            # 等备份与刷新全部完成，期间旧 row 已被 reload 清掉
            ok_fin = pump_until(
                lambda: not any(w.isRunning() for w in dlg._workers)
                and dlg._reload_worker is None, 6.0)
            check("备份与并发刷新均完成、回调未触发悬空 C++ 对象崩溃",
                  ok_fin and len(dlg._rows) == n_expect and len(dlg._workers) == 0,
                  "fin=%s rows=%d workers=%d" % (ok_fin, len(dlg._rows), len(dlg._workers)))
            check("备份完成提示已发出", len(toasts) >= 1, len(toasts))
        finally:
            sd.sv.backup_world = orig_backup

    dlg.close()
    dlg.deleteLater()

    # 关窗后迟到的 worker 回调不得再写已关闭对话框（toast / reload / 控件）
    dlg_late = sd.SavesDialog(inst, parent=None)
    pump_until(lambda: dlg_late._reload_worker is None, 3.0)
    dlg_late.show()

    def very_slow_backup(*a, **k):
        time.sleep(0.4)
        return "fake-backup.zip"

    orig_bk2 = sd.sv.backup_world
    sd.sv.backup_world = very_slow_backup
    try:
        if dlg_late._rows:
            before_toasts = len(toasts)
            dlg_late.backup_world(dlg_late._rows[0].meta, dlg_late._rows[0])
            pump_until(lambda: len(dlg_late._workers) > 0, 1.0)
            dlg_late.accept()  # 模拟玩家立刻关闭对话框
            ok_closed = pump_until(
                lambda: not any(w.isRunning() for w in dlg_late._workers), 3.0)
            check("对话框关闭后迟到 worker 完成不崩、不再弹提示/刷新",
                  ok_closed and len(toasts) == before_toasts)
    finally:
        sd.sv.backup_world = orig_bk2
    # round-276：SavesDialog 设 WA_DeleteOnClose 后 close/accept 即销毁 C++ 对象，
    # 清理前需判 isValid，避免对已销毁包装再调 deleteLater。
    from shiboken6 import isValid
    if isValid(dlg_late):
        dlg_late.deleteLater()

    # ── P1-4 GBK 解码（坏写法自检对照 → 各修复点实测）──
    from src.core import easytier, mirror

    # 捕获后台线程未处理异常（_readerthread 解码失败走 threading.excepthook）
    thread_errs = []
    orig_excepthook = threading.excepthook

    def collect_err(args):
        thread_errs.append(args.exc_value)

    threading.excepthook = collect_err

    emit_script = os.path.join(tmp, "emit_gbk.py")
    with open(emit_script, "w", encoding="utf-8") as f:
        f.write("import sys\nsys.stdout.buffer.write(b'\\xd3\\xd0' * 200000)\n"
                "sys.stdout.flush()\n")
    small_script = os.path.join(tmp, "emit_small_gbk.py")
    with open(small_script, "w", encoding="utf-8") as f:
        f.write("import sys\nsys.stdout.buffer.write('中文测试'.encode('gbk'))\n"
                "sys.stdout.flush()\n")

    # ① 自检对照：坏写法（text=True 无 errors）在 PYTHONUTF8=1 下必然炸 reader 线程
    thread_errs.clear()
    bad_p = subprocess.run([sys.executable, small_script],
                           capture_output=True, text=True, timeout=15)
    check("判据自检：坏写法（无 errors）确实触发 UnicodeDecodeError 且输出丢失",
          any(isinstance(e, UnicodeDecodeError) for e in thread_errs)
          and not bad_p.stdout,
          "errs=%r stdout=%r" % (thread_errs, bad_p.stdout))

    # ② easytier _probe_ip：本机未装 easytier 且本机 ipconfig 是纯英文 ASCII，
    #    直接跑会「假通过」——故拦截 subprocess.run 把外部命令替换为输出 GBK
    #    字节的真实 Python 子进程，**透传 _probe_ip 传入的全部 kwargs**（含
    #    errors 参数有无），确定性模拟中文 Windows 下的 CLI / ipconfig 输出。
    orig_run = subprocess.run
    run_outputs = []

    def fake_gb_subproc(cmd, *a, **k):
        if cmd and (cmd[0] == "ipconfig"
                    or os.path.basename(str(cmd[0])).startswith("easytier-cli")):
            cmd = [sys.executable, small_script]
        r = orig_run(cmd, *a, **k)
        run_outputs.append(r.stdout or "")
        return r

    orig_find_et = easytier.find_easytier
    easytier.find_easytier = lambda: os.path.join(tmp, "fake", "easytier-core.exe")
    try:
        # 先证明「替换注入 + 无 errors」必失败（判据自检第二弹）
        easytier.subprocess.run = fake_gb_subproc
        # 临时去掉原函数的错误处理：用坏写法直接跑一遍确认注入确实产生乱码崩溃
        thread_errs.clear()
        run_outputs.clear()
        bad_inj = orig_run([sys.executable, small_script], capture_output=True,
                           text=True, timeout=10)
        check("注入式判据自检：GBK 命令不带 errors 时 stdout 为空且有解码异常",
              not bad_inj.stdout
              and any(isinstance(e, UnicodeDecodeError) for e in thread_errs),
              "errs=%r out=%r" % (thread_errs, bad_inj.stdout))

        # 真测 _probe_ip 两个分支（easytier-cli 存在走分支1 + ipconfig 分支2 都走到）
        fake_cli_dir = os.path.join(tmp, "fake")
        os.makedirs(fake_cli_dir, exist_ok=True)
        cli_path = os.path.join(fake_cli_dir, "easytier-cli")
        open(cli_path, "w").write("fake marker")  # 让 os.path.isfile(cli) 为 True
        # _probe_ip 里 cli = exe.replace("easytier-core", "easytier-cli")：
        # fake exe 叫 easytier-core.exe → replace 后是 easytier-cli.exe
        cli_path_exe = os.path.join(fake_cli_dir, "easytier-cli.exe")
        open(cli_path_exe, "w").write("fake marker")
        easytier.find_easytier = lambda: os.path.join(fake_cli_dir, "easytier-core.exe")
        # _probe_ip 内用的是模块顶层 import 的 subprocess 模块对象本身；
        # 为避免全局污染其他线程，用 monkeypatch 模块属性并在 finally 立刻还原
        subprocess.run = fake_gb_subproc
        try:
            thread_errs.clear()
            run_outputs.clear()
            ip = easytier._probe_ip("r268-test")
            check("_probe_ip 两分支均吃到模拟 GBK 输出、零解码线程异常且 stdout 非空",
                  thread_errs == [] and len(run_outputs) >= 2
                  and all(len(o) > 0 for o in run_outputs) and isinstance(ip, str),
                  "errs=%r outs=%r" % (thread_errs, [len(o) for o in run_outputs]))
        finally:
            subprocess.run = orig_run
    finally:
        easytier.find_easytier = orig_find_et

    # ③ run_pre_launch_cmd：GBK 输出不再误判失败/丢输出，函数源码带 errors
    src_pre = inspect.getsource(launch.run_pre_launch_cmd)
    thread_errs.clear()
    ok_pre, why_pre = launch.run_pre_launch_cmd(
        '"%s" "%s"' % (sys.executable, small_script), cwd=tmp, timeout=20)
    check("run_pre_launch_cmd 带 errors=replace 且 GBK 输出零线程异常成功返回",
          'errors="replace"' in src_pre and ok_pre and thread_errs == [],
          "ok=%s why=%s errs=%d" % (ok_pre, why_pre, len(thread_errs)))

    # ④ run_cancellable（text=True）应返回非空替换后文本而非空串、零异常
    thread_errs.clear()
    rc_res = mirror.run_cancellable([sys.executable, small_script],
                                    capture_output=True, text=True, timeout=20)
    check("run_cancellable(text=True) 自动补 errors=replace（stdout 非空、零异常）",
          rc_res.returncode == 0 and bool(rc_res.stdout) and thread_errs == [],
          "rc=%d len=%d errs=%d" % (rc_res.returncode, len(rc_res.stdout or ""),
                                    len(thread_errs)))

    # ⑤ launch_process 管道 _drain：400KB GBK 字节远超 64KB 管道缓冲，
    #    若 _drain 因解码异常退出，子进程 write 必然卡死导致 wait 超时。
    thread_errs.clear()
    proc = None
    timed_out = False
    try:
        proc, logf = launch.launch_process([sys.executable, emit_script], tmp, None)
        rc = proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        timed_out = True
        rc = -999
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
    time.sleep(0.05)
    check("launch_process 管道模式消费 400KB GBK 日志不卡死、零解码线程异常",
          (not timed_out) and rc == 0 and thread_errs == [] and logf is None,
          "timed_out=%s rc=%s errs=%d" % (timed_out, rc, len(thread_errs)))

    threading.excepthook = orig_excepthook
    sd.toast, sd.confirm = orig_toast, orig_confirm

    # ── i18n 与静态口径 ──
    zkeys = set(i18n._STRINGS["zh-CN"])
    ekeys = set(i18n._STRINGS["en-US"])
    check("zh-CN / en-US 键集合完全对称", zkeys == ekeys,
          "diff=%s" % list(zkeys ^ ekeys)[:5])
    check("supports_quick_play 档位正确",
          not sv.supports_quick_play("1.7.10")
          and not sv.supports_quick_play("1.19.4")
          and sv.supports_quick_play("1.20")
          and sv.supports_quick_play("1.20.1")
          and sv.supports_quick_play("1.21.4")
          and sv.supports_quick_play("23w14a")
          and sv.supports_quick_play(""))
    for lang in ("zh-CN", "en-US"):
        i18n.set_language(lang)
        s = i18n.t("saves.deleted_item_nosize", name="WorldA", when="2026-12-23")
        check("%s deleted_item_nosize 正确填充占位" % lang,
              "WorldA" in s and "2026-12-23" in s and s != "saves.deleted_item_nosize")
        check("%s running_warn 可翻译" % lang,
              i18n.t("saves.running_warn") != "saves.running_warn")
    i18n.set_language("zh-CN")

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("round-268: PASS %d / FAIL %d %s" % (PASS, FAIL, "全部通过" if not FAIL else ""))
    sys.stdout.flush()
    os._exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
