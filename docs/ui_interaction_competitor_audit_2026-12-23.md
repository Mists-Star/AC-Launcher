# AC Launcher 交互 × 竞品源码审查报告（2026-12-23 ~ 12-24）

> **阶段与红线**：第一阶段只读审查。全程未改 `src/` 业务代码、未做任何 git 写操作；
> 真实键鼠实测在隔离沙盒 `<sandbox>` 中运行，真实用户配置与数据零污染。
> 入库路径统一用 `<repo>` / `<sandbox>` / `<appdata_ac>` 占位，代码位置用相对路径 `src/...:line`。
> 证据分层：**E2** = 沙盒运行时数值/信号追踪；**E4** = 真窗口截图（沙盒产物，位于 `<sandbox>/ac_audit_shots/`，不入库）；
> **S** = 源码静态核实（明确标注「待运行复验」）。
> 方法：`design-vs-runtime-audit`（判据 / 文案 / 执行体三方同源）+ `design-review`（Pre-flight 惯例与豁免）。

## 一、结论速览

| 维度 | 结论 |
|---|---|
| 本轮新坐实发现 | **F-001 ~ F-033**（覆盖导航、语言、设置、首页补装、资源中心、诊断、模组、世界、弹窗、关窗、文件框语言、子进程解码） |
| 严重度 | **P0 1**（F-029 页内体检补装直接抛异常崩溃）；P1 12；P2 19；P3 0（世界还原护栏、临时目录隔离与回收站入口已在 round-268 修复） |
| 旧台账 | 58 节 2662 行原样归档 `docs/archive/quality_punchlist_legacy.md`；447 候选行号 100% 核对，475 唯一行 → 290 已修 / 108 非问题行 / 16 刻意保留 / 61 仍开；合并去重后写入新 `docs/quality_punchlist.md` 唯一现役表 |
| 竞品池 | 本地精读 6 套（Prism / HMCL / BlockHelm / PCL-CE / FMCL / amber / Portal 等）+ 18 套源码索引与元数据池 |
| 环境实测 | 物理 1920×1200 / 逻辑 1536×960 / `dpr=1.25`；默认窗口 1100×720，最小 900×600，最大化 1536×960；系统 UI 语言 `0x804` 中文(简体) |

**最该先修的三条**：**F-029（P0，页内体检点「补装加载器」直接崩溃）**、F-016（设置未保存弹「取消」锁死导航 + Enter 默认保存）、F-014/F-021（首页补装假按钮）。F-024（诊断与修复全报假绿）紧随其后。这几条都是「玩家照着提示点，结果与承诺完全相反」的裂缝。

## 二、上轮偏静态复盘：为什么「编译过、台账绿」仍漏掉这些

1. **判据 / 文案 / 执行体三方不同源**：`_on_attention_action` 文案来自 `home_summary` 的 `fix.label`，执行体却调 `instance_health.apply_fix`（对联网项硬编码 `return False`）；首页与体检面板是同一能力的两套实现，首页那条写错（F-014/021）。
2. **状态机回滚缺失**：`QListWidget` 先改 `currentRow` 再发 `currentRowChanged`，而 `_switch_stack` 在保存询问被拒时直接 `return`，不回滚行号与选择模型 → 再点同一行无信号、导航锁死（F-016）。
3. **信号接线只接一半**：`HealthPanel._run_install` 复用了 `LaunchProgressDialog` 的界面，却没接 `pause/cancel/resume/retry` 四个信号（对照主窗 `main_window.py:2833-2841` 四信号全接），进度框按钮变成死键（F-029）。
4. **`.exec()` 弹窗只盘点未实操**：旧台账列出 38 处模态调用，但键盘默认键、Esc/X 语义、是否套娃从未真机验证；本轮补出 F-005/F-020 与弹窗键盘矩阵基线（`exec_inventory.json`）。

## 三、Pre-flight 设计惯例与豁免（不误报刻意设计）

| 惯例 | 位置 | 结论 |
|---|---|---|
| 主色 `#7C3AED`、圆角 12/16/10/6、字号 11/12/14/16/20 | `src/theme.py:21-104,243-246` | 极简基调成立，豁免 |
| 导航选中=accent 实底；chip/菜单选中=accent_soft | `src/theme.py:910-919,1286-1312` | 全站一致，豁免 |
| `confirm` 默认键为 No、按钮 `setAutoDefault(False)`、`deleteLater` | `src/win_rounded.py:231-249` | 防误删好设计，豁免；F-005 仅修英文文案与 accent 主按钮，**不动默认键** |
| `empty_state` 提示 minWidth 340 | `src/ui_kit.py:354` | 防中文挤成 200px 窄柱，豁免 |
| 依赖树 `_seen` 按 project_id 去重 | `src/net_api.py:1225,1619` | 防同 modid 双版本冲突，豁免 |
| `.part` 取消策略（通用保留续传 / Java 取消删半成品） | `src/net_api.py:498`、`src/core/java_install.py:312` | 刻意分工，豁免 |
| 启动前缺前置只提示不拦截 / `diagnostics.repair_all` 不并模组域 / 退出留孤儿游戏进程 / 默认双源 / 不隐式收窄搜索 | `src/launch.py:830-833`、`src/core/mod_repair.py:9-11`、`tray.quit_game_note`、`src/pages_browse.py:583` | 产品承诺或实测后回退决策，豁免 |
| i18n 中英各 2234 键 0 缺失 | `src/i18n.py` | 翻译表完整；F-008 缺的是控件级重译覆盖，不是缺键 |
| 模组复选框紫色白勾、崩溃分析非模态窗口、扫描页内自动扫描 | `src/mod_list.py:133` 注释过时、`src/main_window.py:6550`、实例页内嵌面板 | 防误报，已实测正常 |

## 四、竞品样本池与 PCL 2026-10-20 事件实证

**样本池**：18 套源码落盘于 `<workspace>/research/sources/ac_competitors_2026-12-23/`（另含 4 套老牌本地仓），索引 `ac_competitor_source_map.md`（232KB，12 主题文件/类名索引，两轮 `isfile` 校验 0 失效）。精读分工：
- 本地 3 套 + PCL-CE 片段：PrismLauncher（C++/Qt Widgets，与 AC 同栈）、HMCL（Java/JavaFX）、BlockHelm（C#/WPF）→ `competitor_findings_local3.md`、`competitor_launch_flow_local3.md`；
- PCL 三家（PCL-CE / PCL-Living-Fork / 官方 VB 子集）→ `competitor_new_A.md`；
- FMCL（Python/PySide6+QML，同栈质量最高）、amber-launcher、Portal → `competitor_new_B.md`；
- 现代 Tauri/Rust/Electron 组（Modrinth App / Axolotl / GDL 等）→ `competitor_new_C.md`；MultiMC/ATLauncher 完成索引与元数据池，未逐主题精读。

**PCL 事件时间线（一手公告 + GitHub API 时间戳，换算北京时间）**：
- 2026-10-20 15:01 PCL 2.99.0.0 公告「为遵守相关法律法规，PCL 不再提供 MC 下载功能」；
- 本地源码开关常量是 `HasDeveloperKey`（**不是**网传的 `RestrictMcDownload`）：`Modules/ModSecret.vb:18` 默认 `False`；`Pages/PageDownload/PageDownloadInstall.xaml.vb:17-18` 下载页 Loader 替换为「关闭下载」；`Modules/Minecraft/ModModpack.vb:11-12,88` 拦截整合包；`FormMain.xaml.vb:35` 版本日志；
- 同日 15:22 HMCL Glavo PR #7017 → 16:37 合入 → 16:50 发 v3.17.0.362；`PCL-Living-Fork` 17:04；`cavalei/PCL2-` 17:15（恢复整合包安装）；`UnblockMCDownload` 18:49；次日 `BypassRegion`、`amber-launcher`；第三天 `PCL-Shion`；
- **表述边界**：网传「未成年举报私服」与具体法条未获一手证实，只能标为传闻；新启动器涌现分 2024H2~2026H1 现代化自然潮与 10-20 事件引爆潮两波，不能全归因于该事件。

## 五、10 条核心交互链路：AC 实测 vs 竞品三方同源

| 链路 | AC 实测（判据 / 文案 / 执行体） | 竞品对照 `file:line` | 定性 |
|---|---|---|---|
| ① 首次启动引导 / 条款门禁 | 沙盒基线正常；`should_show_onboarding()` 只看 flag 不看 `launch_count`，与注释漂移（P3 文档级） | — | AC 小瑕疵 |
| ② 登录 / 账号 / 皮肤 | 关闭登录窗主线程 `wait(6000)`×2 最长 12s 冻结（F-029 旧账 L1816/2096）；`text_input` 回车=取消（F-020） | FMCL 登录失败绝不静默降级离线（`competitor_new_B.md` 1.6） | AC 缺陷 |
| ③ 设置保存 / 取消 / 语言 | 切语言不落盘不回滚、取消留幽灵草稿、未保存弹窗取消锁死导航、Enter 默认保存（F-007/016/017/018/031） | Prism `PageContainer.cpp:223-235,276-284` 草稿共享+OK 统一 apply；HMCL `SettingsManager.java:1141-1147,1158-1163` 改即落盘+坏文件备份；BlockHelm `SettingsPersistenceCoordinator.cs:30,63-72` 防抖+串行+失败回滚；FMCL `settings_service.py:417,565` 按基线 diff 提交变更键 | **AC 最大短板** |
| ④ 导航 / 快捷键 / 窗口尺寸 | 17 行×64px 隐藏设置、折叠高亮错位、最大化仍切设置底部 25px、F5 只刷隐藏实例页（F-001/011/012/013） | Prism `MainWindow.cpp:260-268` 含 `Preferences`/`Ctrl+Z`/`Ctrl+W`；HMCL `AdvancedListBox.java:43-55` 悬停显示滚动条、`ClassTitle.java:43-48` 分组头 12px+分隔线；BlockHelm `ShellNavigationView.xaml:130-200` 列宽动画但超高裁切（反面教材） | AC 缺陷 |
| ⑤ 首页启动 / 补装 / 托盘 | 首页补装假按钮 0 请求且偷改默认实例（F-014/021）；诊断全报假绿（F-024）；点 X 旧 cfg 覆盖磁盘（F-030） | Prism `VerifyJavaInstall.cpp:73-90` / `EnsureAvailableMemory.cpp:71-95` 三级分流；HMCL `LauncherHelper.java:708-719` 警告聚合；BlockHelm `HomePageViewModel.Launch.cs:43-59` 自动修复前置；Modrinth/Axolotl `windowLifecycle.ts` 用 `answered` 保证关窗确认恰好 resolve 一次 | AC 缺陷 |
| ⑥ 版本库 / 资源中心 | 卡片字面量 `{downloads:,}`（F-002）、内嵌小滚动+分页条切卡（F-003）、900×600 横向滚动条压字（F-010）、点下一页卡 284.6ms（F-009） | Prism `ResourceModel.cpp:131-138,409-414` 无限滚动每页 25；HMCL `DownloadListPage.java:176,435-450` 显式分页每页 50+三态；BlockHelm `ResourcesProjectListViewModel.cs:36-39,498-500` 距底 320px 预取、首屏 12 条 | AC 缺陷 |
| ⑦ 实例详情 / 模组管理 | 点模组名/描述直接勾批量删除、缺前置零标记（F-027）；体检缺前置只有「忽略」（F-028）；补装进度框四信号断线（F-029）；模组主列表与实例编辑面板选择框均在左侧 20×22、未被挤右（C1/C2 E2 实测） | Prism `OptionalModDialog`（`ModrinthInstanceCreationTask.cpp:339-397`）；HMCL `DefaultGameRepository.java:236-262` 重命名同步版本文件；BlockHelm `VersionDeletionManager.cs:205-238` 删除保护 | AC 部分缺陷；选择框位置实测正常 |
| ⑧ 世界存档 | round-267 已补世界列表/备份/还原/Quick Play；round-268 已补运行态护栏、临时目录移出 `saves/`、最近删除恢复入口；诊断报告遗留的 F-026（SavesDialog 不销毁）与「关闭」文字按钮仍在 | Prism `InstanceCopyTask.cpp:53-67` 复制时 `saves` 强制真实复制；HMCL `duplicate_save` 默认 false | AC 已大幅追平 |
| ⑨ 弹窗 / 键盘 / 文件框语言 | confirm/info/warn 按钮英文 Yes/No/OK（F-005）；`text_input` Enter=取消（F-020）；写死 `QLocale("zh_CN")` + 一次性 qt 翻译，非原生文件框脱离系统区域（F-032） | PCL 系弹窗自定义标签与默认键、随改随存（`competitor_new_A.md` §1/§2）；FMCL `Tr.t` Property map 一次 emit 全刷（有 `Tr.tf(` 盲区） | AC 缺陷 + 产品方向待定 |
| ⑩ 主线程卡顿 / 后台任务 | 设置分区首开 168/118/109ms（F-023）；清缓存同步遍历（F-025）；登录关窗 12s（旧账 L1816）；mll `java_utils.py:41` 第三方 `java -showversion` 缺 `errors='replace'` 致 GBK reader 线程异常（C2 沙盒 stderr 复现 2 次） | FMCL Worker/线程模型（`competitor_new_B.md` 1.3）；BlockHelm 按 area 分组防抖与世代号 | AC 缺陷，另含第三方依赖隐患 |

## 六、本轮新发现详表（P0~P3）

完整 32 条含 `file:line`、E2 数值、截图文件名与建议修法见 `docs/quality_punchlist.md` 唯一现役表中 `F-001`~`F-032` 行。按域速览：

| 级别 | 编号 | 一句话 | 关键证据 |
|---|---|---|---|
| **P0** | **F-029** | **页内体检点「补装加载器」直接抛 AttributeError 崩溃，进度框与 Worker 根本不启动** | **E2 C5 真点复现**：`mod_check_dialog.py:302` → `launch_dialog.py:140` 抛 `AttributeError: 'InstancesPage' object has no attribute 'name'`；根因 `pages_instances.py:2402` `HealthPanel(self, ...)` 把页对象当实例传（对照 `mod_check_dialog.py:488` 正确传 `inst`）；修好后仍存在四信号断线 |
| P1 | F-001 | 侧栏 17 行×64px 隐藏设置且零滚动提示 | E2 总高 1088px，1100×720 `vp_h=630`；滚轮盲滚可用（vbar 0→3→6→8），**不是滚轮坏** |
| P1 | F-002 | 资源中心卡片字面量 `{downloads:,}` | E2 原文「下载 {downloads:,} · 」；`t()` 静默吞 ValueError |
| P1 | F-004 | 大厅→账户→关闭后高亮/内容错位 | E2 `stack=5` 但 `currentRow=3`、紫底账户；E4 `b1_t02_after_account_closed.png` |
| P1 | F-007/031 | 语言切换不落盘不回滚 + 两处 `retranslate_ui` 查错属性名 | E2 切英文离开不弹保存、重启回中文；`main_window.py:5400` 查 `settings_dialog`、`:807` 查 `settings_page` |
| P1 | F-011/012 | 折叠切换高亮锁死；折叠态 900×600 分隔行占 48px | E2 `stack=2` 但 `nav_row=0`；14 行 767px > `vp_h=510` |
| P1 | F-014/021 | 首页「补装」假按钮，0 网络请求且偷改默认实例 | E2 `http_hits=0`、toast「没有可自动修复的项」、`cur_inst` 被改 |
| P1 | F-016 | 设置未保存弹「取消」锁死导航；Enter 默认保存 | E2 取消后 `stack=6`+`cur_row=0` 紫底首页，再点首页无反应；`ask_save_dialog` 默认保存 |
| P1 | F-017 | 「不保存/取消」不回写控件，幽灵草稿反复弹框 | E2 `tray_chk` 仍 True、`is_dirty()` 仍 True |
| P1 | F-019 | 「定位 Java 分区」三处入口全落「基础」 | E2 9 项 `UserRole` 全 None；`hasattr(main_win,'_sec_list')==False` |
| P1 | F-024 | 顶栏「诊断与修复」全报假绿 | E2 缺 Fabric 加载器+Java 26 配 MC 1.20.1 均报「正常」；E4 `b2a_a4_diagnostics_dialog.png` |
| P1 | F-030 | 关窗旧 cfg 快照覆盖磁盘；托盘优先于任务确认 | **E2 C4 坐实**：磁盘先写 `probe_disk_marker='disk_new'`，`main_win().close()` 后藏托盘、进程仍在、磁盘 marker 变 `None`；静态根因 `main_window.py:3934-3960` |
| P1 | F-032 | 界面与文件框语言不跟随系统区域，Qt 文件框半中半英 | **E2 C4 坐实**：系统 `0x804` 中文(简体)，非原生 QFileDialog 按钮「打开(&O)」「取消」中文，但 `&Look in:`、`Files of &type:`、`All Files (*.*)` 英文；`main.py:191-207` 写死 `zh_CN`；`win_rounded.py:279` 强制非原生框 |
| P2 | F-033 | 第三方 mll `java_utils.py:41` 子进程 GBK 解码崩 reader 线程 | E2 C2/C3 沙盒 stderr 复现 2 次 `_readerthread UnicodeDecodeError byte 0xd3`；调用链 `src/core/java.py:158` → mll；按红线不改第三方原版，需启动器侧容错 |
| P2 | F-003/009/010 | 资源中心嵌套滚动/分页切卡/最小窗挤压/切页 284.6ms | E2 `vp=[704,422]`、`inner=[704,1870]`；E4 `a8_min900x600_store.png` |
| P2 | F-005/006 | 确认框英文 Yes/No/OK + 外部实例删除恐吓文案 | E4 `a5_delete_external_confirm.png`；C1 清缓存弹窗 buttons `["OK"]` |
| P2 | F-008 | 英文模式 8 页「任务」、顶栏「浅色」、百宝箱整页漏译 | E2 英文保存后逐页扫描；翻译表 0 缺失 |
| P2 | F-013/015/018/020 | F5 错页刷新、幽灵草稿、同名反义取消、text_input 回车=取消 | E2 信号 `['edit.returnPressed','edit.editingFinished','btn:取消']` |
| P2 | F-022/023 | 设置分区归类/文案截断/焦点环空开关；首开 168ms 卡顿 | E2 `clipped_text` 超 32px；心跳 168/118/109ms |
| P2 | F-025 | 清缓存虚报 MB + 主线程同步遍历 | **C1 E2 坐实**：锁住的 1MB 未删，弹窗仍报「已释放约 1.3 MB」 |
| P2 | F-026/027/028 | SavesDialog 实例累积 1→2→3；模组行误勾批量删除、缺前置零标记；体检缺前置无跳转 | E2 `b2a_results.json`、`b2a_fix_results.json` |

## 七、旧台账 447 条核对与去向

- 旧 `docs/quality_punchlist.md`（58 节 2662 行）已 `shutil.copy2` 原样归档至 `docs/archive/quality_punchlist_legacy.md`，SHA256 一致；`tests/test_round181_perf.py:4` docstring 第十章引用同步更新。
- `punch_verify_part1/2/3.json` 按 `line` 去重合并（冲突优先 `still_open`）：475 唯一行 → `fixed` 290 / `not_an_issue_row` 108 / `deliberate_keep` 16 / `still_open` 61。
- 61 条仍开按语义合并去重为 49 条（如 Java 判据 L132/1173/2085、配置快照 L138/1173、续传起点 L1242/1580、登录卡等 L1816/2096 等），加本轮 F-001~F-033 共 **82 条现役项**，写在 `docs/quality_punchlist.md` 唯一现役表；已修与刻意保留 16 条列在「防误修简表」。

## 八、AC 做得比竞品好的地方（诚实列，勿改）

1. **模组启停即时同步**：`.jar` ↔ `.jar.disabled` 真改磁盘且 UI 同步，侧栏模组页与实例编辑面板共用同一 `ModListPanel`（`pages_instances.py:3544`）；
2. **右键反馈闭环**：`复制文件名` 写剪贴板并弹 toast（`mod_list.py:296-323`）；
3. **Esc 关大部分对话框**、`win_rounded.confirm` 安全默认 No 防误删（round-228）；
4. **托盘常驻能力比 FMCL 全**；Java 列表异步扫描不卡主线程（`settings_dialog.py` 已验证）；
5. **体检检查维度丰富**（问题在执行端断线而非检查维度）；成就页剥除与远程索引关闭已执行；
6. **世界管理层**：round-267/268 已实现世界图标/体积/最后游玩、备份/还原物理闭环、运行态护栏、临时目录隔离、最近删除恢复入口。

## 九、竞品借鉴清单（按落地成本 × 收益排序）

| 优先级 | 机制 | 竞品 `file:line` | AC 落地方式 |
|---|---|---|---|
| 1 | 设置按基线 diff 只提交变更键 + 坏文件备份 | FMCL `settings_service.py:417,565`；HMCL `SettingsManager.java:1158-1163` | 修 `save_config` 合并写盘、closeEvent 只写几何两键、坏配置另存 `.corrupt-时间戳` |
| 2 | 取消操作回滚导航状态 + 安全默认键 | Modrinth/Axolotl `windowLifecycle.ts`（`answered` 恰好一次） | `_switch_stack` 被拒时回滚 `currentRow`/选中模型/`_last_page_row`；未保存弹窗默认「取消」 |
| 3 | i18n 信号驱动全刷 | FMCL `Tr.t` Property map（注意 `Tr.tf(` 漏网） | QWidget `_apply_texts` 总线，补百宝箱/状态栏/顶栏重译；语言默认与 Qt 翻译跟随系统区域 |
| 4 | 分页二选一 + 三态完整 | Prism `ResourceModel.cpp:131-138`；HMCL `DownloadListPage.java:435-470`；BlockHelm 距底 320px 预取 | 外层单滚动容器 + 一屏卡数对齐每页条数；补加载/空/失败重试三态 |
| 5 | 启动前置三级分流 | Prism `VerifyJavaInstall.cpp:73-90`；BlockHelm `HomePageViewModel.Launch.cs:43-59` | 首页 install 类项走真实 `HealthPanel._run_install`；不拦截承诺保留 |
| 6 | 前置检查按实例实际 Java 与 MC 需求判定 | Prism `VerifyJavaInstall.cpp`；BlockHelm `JavaService` | 修 `diagnostics._check_java` / `_check_gamefiles` 假绿 |
| 7 | 粘贴链接一次性多选可选 mod | ATLauncher `AddModsDialog` / MultiMC；反面 PCL-CE 逐个弹窗 | 整合包可选 mod 一次性多选列表 |
| 8 | 删除保护与复制排除存档 | HMCL `DefaultGameRepository.java:409-418`；Prism `InstanceCopyTask.cpp:53-67` | 外部实例文案分支 + `saves` 禁止硬链接 |
| 9 | 侧栏悬停显示滚动条 + 紧凑分组头 | HMCL `AdvancedListBox.java:43-55,150-152`；`ClassTitle.java:43-48` | 去掉单成员假分组、分组头固定 28~32px、关闭 `uniformItemSizes` |
| 10 | 崩溃弹窗三段式 + 脱敏一键复制 | BlockHelm `LaunchStatusDialogViewModel.cs:207-315`；Prism `LaunchTask.cpp:286` | 崩溃分析页内化 + 脱敏导出 |

## 十、产品取舍决策材料（不替用户定）

对应任务锚点 §8 的 8 问 + 本轮新增 1 问：

1. **协作文档修正授权**：`AGENTS.md:38-63` 主线仍停在 round-99、全局 `00-anchor.md` 指向其他项目；未获单独授权前未动。选项：授权统一更新 / 保持原样（推荐授权更新）。
2. **极简美学 vs 功能可发现性**：体检/修复/Java/完整性藏二级菜单 vs 明面主操作。AC 现状 17 行侧栏首屏看不到设置；推荐紧凑分组+设置固定底部，保留极简基调。
3. **设置保存模型**：A「全部即时生效+撤销」（Prism/HMCL/BlockHelm 倾向，改动大但最省心）vs B「修干净草稿模型」（控件统一从 `sp.cfg` 派生、取消回写控件、closeEvent 只写几何，改动小且与现有 UI 一致）。推荐 B 起步，长期向 A 收敛。
4. **语言切换与系统跟随**：A「首次启动跟随系统区域 + 手动覆盖 + 即时落盘 + Qt 翻译随界面语言切换」（推荐，契合系统语言需求）vs B「草稿确认后重启生效」。文件对话框另选：原生 Windows 框跟随系统 vs 继续非原生但补齐 qt 翻译。
5. **弹窗收敛铁律**：38 处 `.exec()`；选项 A「禁窗口套窗口、只留轻确认模态，其余全部页内面板」（推荐）vs B「仅修死键与默认键，保留现有形态」。
6. **自定义启动格式**：做透 v2 布局映射 vs 砍掉手选枚举改自动识别+可视化目录映射（推荐后者，与 amber「绝不按目录猜」配合）。
7. **四套「装东西」概念**（模组 / 资源包光影 / 模块市场 / 功能扩展包）：合并入口 vs 仅改文案加区分说明（推荐先改文案）。
8. **启动前缺前置策略**：「严拦修好再启动（留强行启动次级按钮）」vs「宽容试启」（**已确认承诺：只提示不拦截，勿改执行**，只修撒谎文案与首页假按钮）。
9. **开源许可证**：是否确定为 GPL-3.0（当前按 GPL-3.0 准备；借鉴统一按「读机制独立用 PySide6 重写，不整段抄码」执行）。

## 十一、第二阶段建议修复批次包（供勾选）

| 批次 | 内容 | 覆盖编号 | 风险 |
|---|---|---|---|
| **批 1 · 断链与锁死** | 设置导航回滚 + 未保存默认键 + 取消回写控件 + `closeEvent` 增量写 + 语言保存模型与 `retranslate_ui` 双错属性名 | F-007/016/017/018/030/031 | 中（涉及设置状态机，需全量回归） |
| **批 2 · 假按钮与假绿** | 首页 install 走 `HealthPanel._run_install` + 不偷改默认实例；`diagnostics` 两项按实例实际 Java 与版本查；补装进度框四信号接线 | F-014/021/024/029 | 中（涉及安装与诊断） |
| **批 3 · 导航与布局** | 取消单成员分组、分组头 28~32px、关闭 `uniformItemSizes`、设置固定底部、折叠高亮同步、快捷键 `Ctrl+,`/F5 分发 | F-001/004/011/012/013 | 低（纯 UI 布局，需三尺寸目视） |
| **批 4 · 语言与文件框** | 默认语言跟随系统区域、Qt 翻译动态切换、8 页漏译补 `retranslate_ui`、文件框语言策略落地 | F-008/032 | 中（需系统区域与中英双语实测） |
| **批 5 · 资源中心与弹窗** | 卡片 `{downloads:,}`、外层单滚动+分页语义、900×600 窄窗、弹窗按钮走 `t()`、外部实例文案分支、`text_input` 回车=确定 | F-002/003/005/006/009/010/020 | 低 |
| **批 6 · 模组与世界长尾** | 模组行误勾、缺依赖徽标、体检缺前置跳转、SavesDialog 销毁、清缓存异步与真实字节、Java 分区定位、旧账仍开 48 条按优先级排 | F-019/025/026/027/028 + OLD-* | 中 |

## 十二、验收、边界与未验证项

- **代码层**：`src/` 业务代码零改动；`tests/test_round181_perf.py:4` 仅 1 行 docstring 路径更新；新台账与本报告通过 PII/禁用词门禁。
- **运行层**：全部沙盒批次 `real_files_unchanged=True`，真实用户配置与 `<appdata_ac>` 零污染；残留 `_probe_sandbox_boot.py` 进程 0；仓库 `_startup.log` 已按备份原字节还原（SHA256 一致）。
- **目视层**：E4 截图留存在沙盒产物目录（122+ 张），关键页 `stage2c2_*` 覆盖 1100×720/900×600 的 8 个页面；几何探针 `geometry_audit` 在 16 个组合中仅命中 900×600 资源中心左筛选列 `h_scroll_in_sa`（F-010），其余 0 问题。
- **未验证边界**：① MultiMC/ATLauncher 仅完成源码索引，未逐主题精读；② 提及的「查看实例模组页选择框被挤压到右侧」在 C1/C2 主列表与实例编辑面板中**未复现**（选择框在左侧 x=13、20×22，右侧为启停按钮），需具体场景/截图定位；③ 第三方 `minecraft_launcher_lib/java_utils.py:41` 的 GBK reader 异常属第三方原文件，按红线不修改，建议由启动器侧设置环境变量或加容错包装；④ B2c 38 处 `.exec()` 弹窗键盘矩阵仅完成清单盘点（`exec_inventory.json`）与 confirm/info/text_input 三类实测，未逐窗穷举；⑤ 新手引导/条款门禁两模式与 DPI 1.5 几何未在本轮补跑。
