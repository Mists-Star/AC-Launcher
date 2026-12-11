# AC Launcher 致命缺陷与设计问题审查（2026-12-11）

范围：`src/` 全 127 个 .py（约 7.9 万行）+ 启动入口 `main.py`。
方式：静态走查高危模式（UI 线程阻塞 / 用户数据删除 / 跨线程 UI / 异常吞噬 /
强制退出 / 原子写）+ 针对怀疑点写物理探针实测，不引用既有台账结论。
本报告只审不改。

## 一、结论摘要

| 级别 | 数量 | 内容 |
|---|---|---|
| **P0** | 0 | 未发现「一次普通点击就丢档 / 起不来 / 必崩」的缺陷 |
| **P1** | 3 | 存档页缺运行态护栏、还原中断留幻影世界、世界删除无恢复入口 |
| **P2** | 6 | 并发操作、空态最小宽、配置损坏静默回落、切语言滚回顶部、Quick Play 旧版本无效、内容删除路径拼接 |

P0 为空的判定标准：**能由单次常规操作触发的数据丢失或启动失败**。本轮未命中；
下面三条 P1 都满足「后果严重」但需要额外的前置条件（游戏正在运行 / 中途被杀 /
玩家删错），因此不列 P0。这是我自己的分级判断，若你认为「丢存档」一律按 P0 处理，
P1-1 与 P1-2 应升为 P0。

## 二、P1 问题

### P1-1 存档页对「实例正在运行」无任何护栏

- 位置：`src/saves_dialog.py:284`（还原）、`:320`（删除）、`:299`（真正执行还原）；
  对照 `src/pages_instances.py:2406` `_guard_running` —— 实例删除有护栏，存档页没有。
- 触发：游戏运行中 → 实例页「存档管理」→ 对当前正在玩的世界点还原或删除。
- 影响：
  - **还原**：`core.saves.restore_backup` 会解压写一份新目录，再把 `saves/<世界>`
    目录整体换位。游戏进程仍持有原目录的文件句柄与内存中的 region 引用 →
    存档分叉（游戏继续写旧 inode，启动器那边已是新世界），最坏是整个世界损坏。
  - **删除**：`shutil.move` 在 Windows 上对含打开句柄的目录可能成功（目录改名语义）
    → 游戏后续写入进了 `backups/deleted/`，玩家看到「世界卡住/回档」。
- 建议：对话框打开时与执行前各查一次 `MainWindow._game_procs`（按 `inst.id`），
  运行中禁用还原/删除，并在页头明示「先退出游戏」。

### P1-2 还原中断会在 `saves/` 里留下「幻影世界」

- 位置：`src/core/saves.py:289`（`tmp = world_dir + ".ac_restore_tmp"`）、
  `:300`（`old = world_dir + ".ac_old_<ts>"`）；判定侧 `src/core/world_map.py:100`
  `list_worlds` 只看「目录里有 level.dat」。
- 实测（本轮探针）：造 `RealWorld` + `RealWorld.ac_restore_tmp` +
  `RealWorld.ac_old_20260101-000000`，三个目录都带 level.dat →
  `list_worlds` 返回 3 个、`all_worlds` 也返回 3 个。
- 影响：断电 / 强杀进程发生在解压或换位之间时，残留目录会被启动器和游戏**都当成
  一个真实世界**列出（名字还一模一样）。玩家极可能删掉真世界、留下残骸；
  后续备份/还原也会把残骸当世界处理。
- 建议：把临时目录与旧目录移出 `saves/`（例如 `<game_dir>/backups/.restore/`），
  同卷内 `os.replace` 依旧是原子的；同时在 `list_worlds` 过滤 `.ac_` 前缀，
  并在打开存档页时清理陈旧残留。

### P1-3 世界「删除」只做软删，但界面上没有恢复入口

- 位置：`src/core/saves.py:326` `trash_world` 只把目录移到 `backups/deleted/`；
  `src/saves_dialog.py` 全文无任何读取 `backups/deleted/` 的入口（grep 确认）。
- 对照：实例删除有完整回收站 UI（`src/pages_instances.py:1493` 顶部按钮、
  `:1601` 回收站页，含恢复与永久删除）。
- 影响：确认框文案写着「需要时可以手动搬回来」，但玩家没有可点的入口，
  删错后只能去资源管理器翻目录。功能闭环缺一半，属于设计不一致。
- 建议：存档页加「最近删除」入口（列 `backups/deleted/` 下的目录，一键搬回
  `saves/`），或把删除改成真删并把文案改为不可恢复——两者择一，别停在半路。

## 三、P2 问题

1. **存档页操作可并发**（`src/saves_dialog.py:218/272/307`）：`self._worker` 是单槽，
   刷新、备份、还原各自 new 一个 Worker 并覆盖引用，前一个仍在跑。
   同一世界「备份 + 还原」同时进行时结果不可预期。建议操作期间禁用整页而非单按钮。
2. **空态最小宽 362px**（`src/ui_kit.py:354`）：实测容器 <376px 时出现横向滚动条
   （260px → 116px 溢出，320px → 56px）。当前所有使用点都 ≥376px，属潜在约束，
   将来放进窄栏会复现。
3. **配置损坏静默回落**（`src/settings_dialog.py` `load_config`）：实测坏 JSON 与
   非 dict 都返回 91 键默认值，不报错（这点是好的）；但坏文件不会另存，
   下次 `save_config` 直接覆盖 → 无法事后取证或恢复玩家原设置。
   建议回落前把坏文件改名 `.corrupt-<时间戳>`。
4. **切语言后版本列表滚回顶部**（`src/pages_browse.py:526`，round-266 引入）：
   `_apply_filter()` 会清空重建卡片，长列表下切语言等于「跳回第一条 + 重放淡入」。
   建议重渲染后恢复 `scroll.value()`。
5. **Quick Play 对 1.20 以下无效**（`src/core/saves.py` `quick_play_args`）：
   `--quickPlaySingleplayer` 是 1.20+ 参数，旧版本直接忽略 → 玩家点「进入游戏」
   进了主菜单，界面无任何解释。建议按实例版本 gate，旧版本提示原因。
6. **内容删除的路径拼接**（`src/instance_editor.py:1096` `_delete_content`）：
   `os.path.join(self._content_dir(key), item.data(UserRole) or text)` —— 若该值
   是绝对路径，`join` 会丢弃根目录前缀。当前列表值应为相对名，属防御性缺口。

## 四、已排除的怀疑（记录方法，避免下次重复排查）

- **「还原后列表不刷新」**：怀疑 `finished` 回调里 `self._worker.isRunning()` 仍为
  True 导致 `reload()` 被 false-skip。实测两次，回调内 `isRunning()` 均为 `False`
  （`Worker.run()` 发完信号后线程已停止），不成立。
- **UI 线程阻塞**：全库 `.wait()` 0 处；`QApplication.processEvents()` 仅 2 处，
  均在模态进度循环内（`main_window.py:6771`、`scan_dialog.py:772`）。
- **单实例锁 / 配置损坏导致起不来**：`main.py:223` 起 `QLockFile` 30s 陈旧判定 +
  已有窗口提升；配置坏 JSON、非 dict、缺失文件三种情况实测均回落默认值，不抛。
- **库内强制退出**：`sys.exit(` / `os._exit(` 在 `src/` 下 0 处。
- **生命周期**：`tests/test_round258_exhaustive.py` 13 checks 全过
  （批量 detach / 计数口径 / 两处异步化），未发现 takeAt→deleteLater 残留。

## 五、建议施工顺序

1. P1-1 运行态护栏（改动最小、风险最高，先做）；
2. P1-2 临时目录移出 `saves/` + 过滤 + 启动清理（防止把残骸当真世界）；
3. P1-3 回收站入口（补齐删除闭环，与实例一致）；
4. P2-3 配置坏文件留档 → P2-4 滚动位置 → P2-5 版本 gate；
5. P2-1/P2-2/P2-6 视排期处理（均为潜在问题，当前无实害）。
