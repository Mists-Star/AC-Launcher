# AC Launcher 现役问题台账

> 历史 58 节（2662 行）台账已原样归档至 `docs/archive/quality_punchlist_legacy.md`（SHA256 一致），本文件只保留**唯一现役问题表**。
> 统计口径：旧账 447 个候选行号经逐条复查，按 `line` 去重合并 475 个唯一行：`fixed` 290 / `not_an_issue_row` 108 / `deliberate_keep` 16 / `still_open` 61；61 条仍开按语义合并去重为 50 条，再加本轮新发现 32 条，共 82 条现役项。
> 路径占位：`<repo>` / `<sandbox>`；代码位置用相对路径 `src/...:line`。状态区分「已实测复现」（E2 运行时数据 + E4 截图）、「代码核实待运行复验」、「待产品裁定」。

## 一、防误修简表（已修 / 刻意设计 / 产品承诺，勿重报）

| 类别 | 项目 | 依据 |
|---|---|---|
| 刻意保留 | 空态提示 minWidth 340 | src/ui_kit.py:354，防中文提示挤成 200px 窄柱 |
| 刻意保留 | 依赖树 _seen 按 project_id 去重 | src/net_api.py:1225,1619，防同 modid 双版本冲突 |
| 刻意保留 | .part 取消策略两种语义 | 通用下载保留续传；Java 取消删半成品 |
| 刻意保留 | 启动前缺前置只提示不拦截 | src/launch.py:830-833，是否严拦属产品取舍 |
| 刻意保留 | diagnostics.repair_all 不并模组域 | src/core/mod_repair.py:9-11，避免自动改模组目录 |
| 刻意保留 | 默认双源不换单源 | src/pages_browse.py:583，联网实测单源会砍掉 86% 结果 |
| 刻意保留 | 不隐式按目标实例收窄搜索 | round-209 联网实测后回退，改由侧栏显式选择 |
| 刻意保留 | 右键单一「编辑实例」入口 | src/pages_instances.py:2031，PCL 式菜单收敛 |
| 刻意保留 | 下载新建向导只列 5 种可下载布局 | src/pages_instances.py:922，导入格式不放下载向导 |
| 刻意保留 | 退出留孤儿游戏进程 | tray.quit_game_note 产品承诺，仅改提示透明度 |
| 已修好 | win_rounded.confirm 默认 No + deleteLater | src/win_rounded.py:231-249，防误删 |
| 已修好 | ModRow 生命周期 RuntimeError 守卫 | src/mod_list.py:249-255 |
| 已修好 | scan_dialog NameError 与页内自动扫描 | 实例页内嵌面板，2s 扫出 22 实例，无崩溃 |
| 已修好 | i18n 2234 键 0 缺失 | 缺的是控件级重译覆盖（F-008），非翻译表 |
| 已修好 | 模组复选框紫色白勾清晰可见 | src/mod_list.py:133 注释已过时，勿报无勾形 |
| 已修好 | 崩溃分析非模态窗口正常显示 | src/main_window.py:6550，activeModalWidget=None 是正确行为 |

## 二、唯一现役问题表

| 编号 | 级别 | 域/位置 | 现象与玩家可感知后果 | 证据（实测/代码） | 建议修法 | 来源 | 状态 |
|---|---|---|---|---|---|---|---|
| OLD-01 | P1 | L107 五、2026-11-05 全链路代码审查（AC 主路径 vs 外来实例兼容路径） | Java 判据多套分裂（启动/安装/体检/编辑器） | Java 判据仍分裂：src/core/java.py:417 java_plan 未用于 launch/install；src/launch.py:968-981 自算 required_java_major_for+select_java、:1182-1184 -noverify 又按 required_java_major(game_version)；src/core/install.py:144-146 仍 need_override=0 且 java or 'java' ;; 已修/保留子项：①缺库记 degraded（src/launch.py:1283,1311；src/main_window.py:5999-6004）；② vroot/libraries（src/launch.py:1232）；④ cancelled 终态（src/worker.py:368-380）；⑥ CF 依赖已收敛；⑦ 只提示不拦截为刻意保留。仍存：③ Java 判据未统一，src/core/install.py:145-146 仍 need_override=0 且 java or "java"，java_plan 仅 src/instance_editor.py:937 消费；⑤ src/settings_dialog.py:304-317 save_config 仍整 dict 覆盖、无 merge-on-write ;; src/core/java.py:417（统一入口 java_plan 已存在）; src/launch.py:101（但启动仍直接走 select_java/required_java_major_for 未消费 java_plan（实例编辑器以外仅 instance_editor 调 java_plan））；bullet 第 1 点（line 2085-2087）；与 line 2388 sub25 同源，concise 一致便于合并 | 让 launch_instance、install_instance 与 -noverify 统一消费 core.java.java_plan 结果 ;; 统一java_plan并让save_config合并写盘 ;; 启动、体检、编辑器统一消费 java_plan 结果 | 旧账合并 L132/L1173/L2085 | 代码核实待运行复验 |
| OLD-02 | P1 | L107 五、2026-11-05 全链路代码审查（AC 主路径 vs 外来实例兼容路径） | 多份长生命周期 cfg 快照整文件回写覆盖新设置 | src/settings_dialog.py:304-317 save_config 仍整 dict json.dump 覆盖无 merge-on-write；长生命周期快照仍在 main.py:258、src/main_window.py:6722 self.cfg。onboarding reject 子项已修（src/onboarding.py:782-795 成功落盘才 mark_onboarding_done） ;; 已修/保留子项：①缺库记 degraded（src/launch.py:1283,1311；src/main_window.py:5999-6004）；② vroot/libraries（src/launch.py:1232）；④ cancelled 终态（src/worker.py:368-380）；⑥ CF 依赖已收敛；⑦ 只提示不拦截为刻意保留。仍存：③ Java 判据未统一，src/core/install.py:145-146 仍 need_override=0 且 java or "java"，java_plan 仅 src/instance_editor.py:937 消费；⑤ src/settings_dialog.py:304-317 save_config 仍整 dict 覆盖、无 merge-on-write | save_config 在写锁内重读磁盘做键级 merge 或收敛单一配置仓储并缩短快照生命周期 ;; 统一java_plan并让save_config合并写盘 | 旧账合并 L138/L1173 | 代码核实待运行复验 |
| OLD-03 | P1 | L107 五、2026-11-05 全链路代码审查（AC 主路径 vs 外来实例兼容路径） | needs_convert 转换标志启动链路零消费 | src/i18n.py:1661,1670 仍承诺「首次启动自动重建」；src/launch.py 无 needs_convert 消费，src/instances.py:1276-1277 明写 needs_convert 不改变启动行为，src/core/instance_rebuild.py:219-221 仍无条件清标志 ;; src/launch.py:1196 `_prepare_natives(version, vroot)` 调用仍未传 on_repair（:639 签名支持），:1212 首次组装后无 natives 修复重试；needs_convert 启动链路零消费（launch.py grep 无引用），UI 却提示首次启动自动重建（src/instances.py:1264 注释、scan_dialog.py:691-692），src/core/instance_rebuild.py:219-221 仍无条件清标志 | 启动补全前检查 inst.needs_convert 调 reconstruct 并仅在 ok 后清标志落盘，或改导入文案 ;; 启动消费转换标志并给natives补修复回调 | 旧账合并 L135/L1188 | 代码核实待运行复验 |
| OLD-04 | P1 | L107 五、2026-11-05 全链路代码审查（AC 主路径 vs 外来实例兼容路径） | _prepare_natives 未传 on_repair 回调、无 natives 修复重试 | src/launch.py:639 签名支持 on_repair 且 :662-666 有回调重试逻辑，但调用处 :1196 仍 _prepare_natives(version, vroot) 未传 on_repair，失败后无原生库专门补全重试 ;; src/launch.py:1196 `_prepare_natives(version, vroot)` 调用仍未传 on_repair（:639 签名支持），:1212 首次组装后无 natives 修复重试；needs_convert 启动链路零消费（launch.py grep 无引用），UI 却提示首次启动自动重建（src/instances.py:1264 注释、scan_dialog.py:691-692），src/core/instance_rebuild.py:219-221 仍无条件清标志 | 给 _prepare_natives 传版本库补全回调并在二次解压失败时明确报错 ;; 启动消费转换标志并给natives补修复回调 | 旧账合并 L136/L1188 | 代码核实待运行复验 |
| OLD-05 | P1 | L247 八、模组 / 资源链路复查（2026-11-06 round-177） | 缺前置判定不校验依赖版本区间约束 | src/crash_analysis.py:489-506 find_missing_dependencies 只比 canonical_id 是否在 present；src/core/mod_check.py:186-202 虽读出 dep_range 放入 meta['range']，但仅判断 key not in provided，从不与已装模组 m.version（:119）做版本区间比较 ;; mod_repair 收敛与失败分类已落地（src/core/mod_repair.py:58-84,116-121）；启动前只提示不拦截为刻意保留（src/launch.py:830-833,1227-1228）；但本行另一 ⚠ 仍成立：src/crash_analysis.py:489-506 与 src/core/mod_check.py:186-202 只按 modid 存在性判缺失，不校验 Fabric depends/Forge 版本区间 | 用版本区间解析器比较已装模组版本与 Fabric depends / Forge versionRange，不满足时单列版本不匹配 ;; 在依赖扫描中解析已装模组版本并对照声明版本区间判定版本不匹配（不动只提示不拦截策略） | 旧账合并 L283/L304 | 代码核实待运行复验 |
| OLD-06 | P1 | L1146 十六、全量审查（2026-11-08 11:1x，round-209 之后 · 只读审查） | 单流续传起点错位未重下、无 hash 时不核长度 | src/core/mirror.py:1258-1262 416 分支在 sha1=None 时仍直接 os.replace 残件；:1279-1305 206 起点 seg_start!=start 时删 .part 置 start=0 却不重发请求，直接把错位 body 写进新文件头；:1345-1353 sha1=None 时无 start+got 与 total 长度核对即 os.replace（Content-Range 解析与滚动窗口已加但仍不够） ;; 416 部分已修：src/net_api.py:360-381 用 Content-Range `*/total` 核对，不符删残件并 `resume=False` 重下。但「起点不符从头写」未真做到：:392-401 当 206 `seg_start != start` 时仅置 `start=0`、`mode='wb'`，未关当前响应重发从 0 请求，仍把从 seg_start 起的响应体写进新 .part 头，且 :399 `total = 0 + 段 Content-Length`（剩余段长），:444 `sofar != total` 照常通过，无 expected_sha1 时 :459 直接把缺头残段落盘 | 起点不符抛回退重下并补无hash时的长度核对 ;; 起点不符关响应并以resume=False重下 | 旧账合并 L1242/L1580 | 代码核实待运行复验 |
| OLD-07 | P1 | L1802 三十三、round-257 后续待办（2026-11-30 凌晨，用户要求「扩大范围 + 清理死代码 + 解耦」） | 关闭登录/扫描/Java 窗口主线程同步 wait 最长 12s 冻结 | src/login_dialog.py:583,594 在 `reject()` 与 `closeEvent()`（UI 主线程）同步调 `_teardown_workers()`，:607-614 对 `_ms_worker` 与 `_ext_worker` 两个线程依次 `w.quit(); w.wait(6000)`，阻塞网络请求（timeout=10）未结束时最坏主线程冻结 12s；另 :488 取消登录处也仍有 `w.wait(6000)`。未改信号驱动延迟销毁 ;; src/login_dialog.py:488（_cancel_ms 主线程等 6 秒（488））; src/login_dialog.py:613（_teardown_workers 又等 6 秒（613-614））; src/pages_instances.py:1279（实例页版本 Worker 关窗主线程等 1.5 秒（1279））；src 内静态实扫有 6 处 .wait(1500~6000)：另 java_manager_dialog.py:560 wait(2000)、scan_dialog.py:595 wait(1500)、pages_instances.py:3799 wait(3000)；worker.py TrackedThread._LIVE 持强引用已防销毁运行中 QThread 崩溃，剩余问题为 UI 冻结最坏 12s；也覆盖 2090 的 wait(6000) | 改finished信号驱动延迟销毁并先中断请求 ;; 改用异步信号收尾替代主线程长等待 | 旧账合并 L1816/L2096 | 代码核实待运行复验 |
| OLD-08 | P1 | L1146 十六、全量审查（2026-11-08 11:1x，round-209 之后 · 只读审查） | 模组元数据与勾选全量重建阻塞界面 | src/mod_list.py:492-530 reload() 在 UI 线程逐个 modmeta.read_meta（未命中缓存的 jar 走 src/core/modmeta.py:202 zipfile 解包）且 :494-500,525-530 每次销毁重建全部 ModRow；:662 勾选单个也直接 self.reload()（仅有 mtime 内存缓存 modmeta.py:196-198，无异步与 diff） ;; src/mod_list.py:492-530 `reload()` 在 UI 线程逐个 `modmeta.read_meta`（未命中缓存 jar 走 `src/core/modmeta.py:202` zipfile 解包，仅 mtime/size 内存缓存 modmeta.py:196-198）且 :494-500,525-530 每次全量销毁重建所有 ModRow；:662 勾选单个模组直接 `self.reload()`，未做元数据异步与 diff 更新 | 元数据异步加载并改为单行增量刷新 ;; 元数据异步读取并改单行diff增量更新 | 旧账合并 L1256/L1819 | 代码核实待运行复验 |
| OLD-09 | P1 | L1146 十六、全量审查（2026-11-08 11:1x，round-209 之后 · 只读审查） | 下载闸门超时强放他人锁、启动前异常无兜底释放 | src/launch.py:922-926 wait_free 超时仍主动 release(_gate_key) 放弃闸门，且 src/core/dl_gate.py:71-77 release 无持有者令牌、全局 _ACTIVE.discard；src/main_window.py:2884-2950 claim 成功后到 w.start() 之间无 try/finally 兜底释放（仅 worker 终态槽释放） ;; src/core/dl_gate.py:91（wait_free 超时只返回 False 不释放锁（本身已修））; src/launch.py:919（launch.py 收到超时 False 后显式 release(_gate_key) 再 release 后清空 key 继续安装（919-926））；dl_gate.wait_free 内部已不释放锁，但调用方 launch.py:925 超时后主动释放别人的锁，且 dl_gate 无持有者 token 可强删；异常泄漏路径已由 launch.py try/finally（941-944）修好 | 闸门改持有者令牌释放并给启动段加try/finally ;; 超时直接中止或继续排队，绝不释放他人的锁 | 旧账合并 L1239/L2091 | 代码核实待运行复验 |
| OLD-10 | P1 | L162 六、横向实现审计（2026-11-05）：AC vs 主流启动器 | MultiMC/MMC patches/*.json 定制参数与 tweakers 丢失 | 仅 MMC patches/组件迁移仍未做：src/scan.py:315-334 _read_mmc_pack 只取 mc/loader/loader_version，:487-490 明写 patches 不可直接启动待重建，而 src/core/instance_rebuild.py:179-223 不迁移 patches/tweakers。其余已修：instance.cfg 解析 src/scan.py:298-314,471-486、accounts 原子写 src/accounts.py:153-164、按 json 元数据识 loader src/scan.py:191-205 ;; 代表项①Java 口径（src/launch.py:97-105,960）、②duplicate 布局（src/instances.py:1160 + test_round226_fixes.py:207-232）、③CF required fail-fast（src/net_api.py:1763 + test_round226_fixes.py:155-165）、④shlex（src/launch.py:108-130 split_args）、⑤坏主题包（src/theme.py:481 `_validate_theme_pack`）、⑥崩溃分析 game_dir（src/crash_analysis.py:311-325）、⑦取消链（net_api `_cb_cancel` + test_round226_fixes.py:174-186）均已修；⑨退出留孤儿游戏进程是产品承诺（docs/quality_punchlist.md:1792-1795 `tray.quit_game_note`），非 bug。仍存⑧：Prism/MultiMC `patches/*.json` 全 src 零读取（仅解析 mmc-pack.json，src/scan.py:472-503），§32:1797 亦承认留待专项。原 P1 降 P2：loader/MC 主版本仍由 mmc-pack.json 拿到，主要丢定制参数与附加 patch 配置 | 在 instance_rebuild 解析 mmc-pack/patches 迁移 tweakers/libraries/mavenFiles，或导入时明示不支持并改承诺 ;; 解析patches/*.json合并主类参数与附加库 | 旧账合并 L177/L1762 | 代码核实待运行复验 |
| OLD-11 | P1 | L1146 十六、全量审查（2026-11-08 11:1x，round-209 之后 · 只读审查） | 弹窗与页内两套形态混用（版本安装/诊断/崩溃分析/修复 Java） | 四处双形态仍在：src/pages_browse.py:511-512（版本页安装 NewInstanceDialog(self).exec()）、src/settings_dialog.py:2797-2799 与 src/main_window.py:5474-5477（DiagnosticsDialog(self).exec()）、src/crash_dialog.py:422-423（_fix_java 回退 JavaManagerDialog(self).exec()）、src/main_window.py:6559-6561（auto_analyze 用 CrashAnalyzerDialog 窗口 show()） ;; src/main_window.py:6559（仍创建窗口壳）; src/main_window.py:6560（设为非模态浮窗 show，非页内嵌入（6559-6561））; src/crash_dialog.py:503（仍是 QDialog 兼容壳） ;; src/crash_dialog.py:423（拿不到 _select_settings_section 时仍回退模态弹窗（423）） | 将版本安装诊断与自动崩溃分析改走页内面板 ;; 把崩溃分析面板嵌入主窗页内栈显示 ;; 回退路径也引导至统一Java设置面板 | 旧账合并 L1174/L2088/L2089 | 代码核实待运行复验 |
| OLD-13 | P2 | 五、2026-11-05 全链路代码审查 | 托盘与aikars默认值仍有漂移 | tray_minimize 默认 False（src/settings_dialog.py:163,853），但消费端 src/main_window.py:3947 仍 .get('tray_minimize', True)、src/settings_dialog.py:3083 回退 True；jvm_aikars _DEFAULTS=False（:56）而 :1138-1139 回退 True | 所有 .get 默认值统一引用 _DEFAULTS，并在 tests/audit_defaults.py 加全消费点扫描 | 旧账 L145 | 代码核实待运行复验 |
| OLD-14 | P2 | 五、2026-11-05 全链路代码审查 | 配置直读与三套_read_json仍未收敛 | PermissionError 崩溃子项已修（src/settings_dialog.py:280 捕获 OSError），但无 core/config.py；直读配置仍在 src/brand_custom.py:29-31、src/core/support_bundle.py:80-83，_read_json 仍有 src/modules.py:172、src/features.py:253、src/core/instance_rebuild.py:31 三套 | 抽 Qt-free 配置读写模块统一缓存/原子写/异常口径，合并三处 _read_json | 旧账 L146 | 代码核实待运行复验 |
| OLD-15 | P3 | 五、2026-11-05 全链路代码审查 | 超大文件与关键路径静默吞异常仍在 | 大文件未拆：src/main_window.py 超 6740 行、src/settings_dialog.py 超 3290 行；静默 except:pass 仍在 main.py:375-378、src/core/install.py:555-560（依赖库查询失败静默跳过）与 src/modpack_import.py:196-200（依赖块解析失败静默丢弃） | 按职责 mixin 拆分大文件，启动/配置写盘关键异常记录诊断并给用户可见反馈 | 旧账 L147 | 代码核实待运行复验 |
| OLD-16 | P1 | 六、横向实现审计 | 微软token无expires_at且启动前不按过期刷新 | 三项已修：离线 UUID v3 src/accounts.py:33-43,66-69、authlib API 根 URL src/launch.py:386-396、.version 旁路删除 src/core/authlib.py:101-107；仍缺微软 token 过期时间管理：src/core/auth.py:289-295 不存 expires_at，仅启动时刷新（main.py:454-459）和换皮肤 401 后刷新（src/skin_dialog.py:579），启动游戏前不按过期时间主动刷新 | 登录/刷新时持久化 expires_at，在 launch_instance 前检查临近过期并先静默刷新 access_token | 旧账 L175 | 代码核实待运行复验 |
| OLD-17 | P2 | 六、横向实现审计 | mll依赖未锁版本且Java区间静态表仍硬编码 | UA 已统一（src/brand.py:45 USER_AGENT，src/net_api.py:49 引用），但 requirements.txt:3 仍裸写 minecraft-launcher-lib 未锁版本（同文件 :2,4 也不锁版本）；Java 静态兜底区间函数 required_java_major 仍硬编码版本段（src/core/java.py:201-242，仅有实例/版本 json 覆盖入口） | 在 requirements.txt 锁定已验证的 minecraft-launcher-lib==8.0.* 并把 Java 兼容区间收敛到单一配置表 | 旧账 L178 | 代码核实待运行复验 |
| OLD-18 | P2 | 七、2026-11-06 真机验收 | abort未立即停速度轮询与stall定时器 | src/worker.py:254-267 abort() 只置标记/requestInterruption/ctx.abort()，未立即 _speed_stop.set() 或 _disarm_stall()；_speed_loop 仅看 _speed_stop（:304）且回调 :318-337 发信号不查取消，须等 _fn 返回进 finally（:365-367,383-387）才停（UI 状态栏归属 guard 仅缓解表层） | abort() 内立即 _speed_stop.set() 并 _disarm_stall()，且 status/progress/speed 发射前检查 _is_cancelled() | 旧账 L225 | 代码核实待运行复验 |
| OLD-19 | P1 | 七、2026-11-06 真机验收 | CF另存为文件夹装前置仍丢版本和加载器 | 主分支与列表已修：src/store_detail.py:1262-1263,1300-1306 传 mc_version/loader 给 download_cf_with_deps，src/pages_browse.py:1541-1545 download_cf_card 带实例版本/加载器并解析依赖（src/net_api.py:1774-1787,1756-1763）。但「另存为文件夹」仍把 mc_version/loader 置空（src/store_detail.py:1237-1254），_ask_deps 仍可能同意（:1189-1219），导致 CF 依赖按空版本空加载器挑最新 | 另存为文件夹若装前置，从所选版本 v 的 game_versions/loaders 推导过滤条件，或该分支只下本体并明示 | 旧账 L238 | 代码核实待运行复验 |
| OLD-20 | P1 | 八、模组 / 资源链路复查 | Modrinth子依赖解析失败被吞仍报下载成功 | 本体网络错/无版本已抛错（src/net_api.py:1230-1236），但子依赖网络错/无匹配/精确版本缺失仍静默 return out（:1233,1237,1245,1249），download_mod_to :1357-1390 照常返回本体路径；列表卡片下载完成 src/pages_browse.py:1569-1572 直接显示 downloaded 并标已装（:1598-1604），无部分前置缺失提示 | resolve_mod_dependencies 收集未解析子依赖原因并在结果/回调返回，UI 提示部分前置未装或中止本体安装 | 旧账 L265 | 代码核实待运行复验 |
| OLD-21 | P1 | 八、模组 / 资源链路复查 | 体检中missing_dep仍无一键补装修复动作 | diagnostics.repair_all 不并模组域属刻意保留（src/core/mod_repair.py:9-11）；但本行另一 ⚠ 仍在：src/core/mod_check.py:50-52 明写 scan_conflicts 的 fix 恒为 None，missing_dep 构造（:193-202）未给 fix，src/core/instance_health.py:550-555 原样并入体检而 :577-586 一键修复统计/执行只收 f.fix 为 dict 的项，故体检内 missing_dep 无一键补装按钮 | 在 instance_health 或 HealthPanel 为 missing_dep finding 绑定 mod_repair 补装动作（保留 repair_all 边界） | 旧账 L305 | 代码核实待运行复验 |
| OLD-22 | P2 | 十一、加载器复用 / PCL 式实例编辑 / 下载页格式选项 | 侧栏模组页顶栏按钮仍是双加号 | 编辑面板内的 ModListPanel 已改用无加号文案 inst.mods_add（src/mod_list.py:360-362，src/i18n.py:2343「添加模组」）；但侧栏模组页顶栏按钮仍是 ui_kit.make_button(t('mods.add'), icon_key='add')（src/pages_instances.py:3457-3459），而 mods.add 文案本身为「+ 添加模组」（src/i18n.py:1350），同样构成图标加号 + 文字加号双加号 | 把 src/pages_instances.py:3458 的 t('mods.add') 改为 t('inst.mods_add') | 旧账 L595 | 代码核实待运行复验 |
| OLD-23 | P1 | 十一、加载器复用 / PCL 式实例编辑 / 下载页格式选项 | CF版本未服务端过滤且只看兼容勾选仍会推不兼容首项 | Modrinth 已服务端过滤（src/store_detail.py:853-859 传 _server_filters() 给 _modrinth_versions），且有压暗+原因（:195-206）和「只看兼容」勾选（:714-717）。但 CurseForge 分支仍拉无过滤的 _curseforge_versions（src/store_detail.py:842-845；src/net_api.py:2635-2654 签名只收 limit/offset），_filtered() 本地过滤只看 mc_filter/loader chips 不看 compat_chk（src/store_detail.py:808-813），_recommended() 在无兼容项时仍回退 self._versions[0]（:806） | 给 _curseforge_versions 增加 gameVersion/modLoaderType 过滤参数并在详情页传 _server_filters()；_filtered() 在 compat_chk 勾选时剔除不兼容项，_recommended 无兼容项时返回 None 而非回退 versions[0] | 旧账 L757 | 代码核实待运行复验 |
| OLD-24 | P1 | 十六、全量审查 | 关闭商店详情页后在途回调仍写已销毁控件可致异常崩溃 | ModRow 已修（src/mod_list.py:249-255 _relayout_desc_safe 捕 RuntimeError）；但 StoreDetailPanel 仍无生命周期守卫：src/store_detail.py:861-885（_on_ok/_on_err 仅查 _versions_gen 直接写 more_btn/versions_lbl，无 isValid/RuntimeError 守卫）、:1317（speed lambda 直写 dl_speed）、:1527-1535（shutdown 只 requestInterruption 不断开信号、不递增 _versions_gen/_deps_gen）；关详情走 src/pages_browse.py:1447-1451 deleteLater，在途回调仍可打已删控件。原 P0 降 P1：ModRow 主崩溃源已修，当前 crash.log 未实测 | shutdown断开信号并给回调加isValid守卫 | 旧账 L1168 | 代码核实待运行复验 |
| OLD-25 | P1 | 十六、全量审查 | 迟到补入模组绕过隐藏已装筛选且重进快照后消失 | 已修部分：_store_results 写回 src/pages_browse.py:1208-1220、(gen,key) 联合判据 :1167-1174。仍存：_append_source_rows :1199-1207 未按 hide_installed 过滤已装项（勾了隐藏已装仍被迟到源加回），:1220 重绑新 list 未同步回 _swr_cache 内 data['results']（SWR fresh 命中 :1073 又取回不含迟到行的旧列表）。原 P0 降 P1：翻页丢行已修 | 补卡前过滤已装并同步更新SWR内存快照 | 旧账 L1169 | 代码核实待运行复验 |
| OLD-26 | P3 | 十六、全量审查 | 协作文档主线仍停在round-99待做误导后续排期 | AGENTS.md:38-63 仍写「当前开发主线（2026-09-25 更新）/ 未来自 round-99 起 / 99-103 待做」（代码已到 round-270）；RELEASE_1.0.0_CHECKLIST.md:26-34,36-42 两项真机验收仍未勾选（需真人真机执行）；main_window.py/i18n.py 仍超大文件 | 更新AGENTS当前主线段落并将真机项标注待人工 | 旧账 L1177 | 代码核实待运行复验 |
| OLD-27 | P1 | 十六、全量审查 | 点结束游戏后窗口不弹回且跳过退出命令和会话收尾 | src/main_window.py:6631-6636 kill_game 仍直接 _game_poll_timer.stop() + _game_procs.clear()，只调 _set_game_running_ui(False)；跳过 _poll_game 的退出回收（:6298-6308 恢复隐藏窗口、:6317-6322 退出钩子命令、:6323-6341 控制台/日志窗结束标记、:6351-6355 last_session 记录） | 结束游戏复用_poll_game单进程退出收尾逻辑 | 旧账 L1238 | 代码核实待运行复验 |
| OLD-28 | P1 | 十六、全量审查 | 换加载器失败清空版本号且残留半成品目录挡重装 | src/core/loader_swap.py:158-162 失败只回滚内存 loader/loader_version 并清空 version_id（old_vid 在 :138 取了未用于恢复），未清理失败产生的半成品版本目录（_remove_version_dir 仅在 :166-168 成功后删旧版本目录） | 失败恢复原version_id并清理本次半成品目录 | 旧账 L1240 | 代码核实待运行复验 |
| OLD-29 | P1 | 十六、全量审查 | 覆盖安装整合包中途失败时已备份的旧文件不还原 | src/core/install.py:433-445 备份失败仍 except OSError: pass；:448-450 install_mrpack 无 try/except 回滚，backup_dir 建立后全函数无还原逻辑（中途失败 mods/config 部分被覆盖且不还原） | 覆盖安装失败自动回滚备份且备份失败先中止 | 旧账 L1241 | 代码核实待运行复验 |
| OLD-30 | P1 | 十六、全量审查 | 打包配置被忽略未入库且文档构建命令指向不存在脚本 | .gitignore:9 仍为 `*.spec`，build.py:156 依赖的 AC_PiTest_noupx.spec 被忽略（文件只在本地存在，新 clone 拉不到）；README.md:92 仍写 `python build_main.py`（根目录只有 build.py/build.bat，无 build_main.py） | 放行spec入库并修正README构建命令 | 旧账 L1249 | 代码核实待运行复验 |
| OLD-31 | P2 | 十六、全量审查 | 右键删除当前实例后未发通知其他页面仍指向旧实例 | 确认框路径与警告两处已统一（src/pages_instances.py:2447-2453 与 :3090-3097），_remove 清 _selected_id 并发 current_changed（:3100-3107）。仍存：右键菜单 :2074-2075 调的 _delete_instance 删后 :2455-2459 未显式清 _selected_id、未 emit current_changed。原 P1 降 P2（确认文案已一致） | 右键删除复用_remove统一清理选中并发通知 | 旧账 L1252 | 代码核实待运行复验 |
| OLD-32 | P1 | 十六、全量审查 | 更新检测仅凭文件名和首个同名候选易误报或装错模组 | ③④已修：src/mod_updater.py:159-170（备份失败删新留旧跳过，tests/test_round262_batch5b.py:99-101）、src/mod_list.py:633 _switch_mod_state 拒覆盖。仍存①②：src/mod_updater.py:61-70 _resolve_slug 首个能返回 info 的候选即采纳、:124 `if new_filename != filename and url` 仍仅比文件名判可更新 | 校验候选项目精确匹配并比对版本号与哈希 | 旧账 L1255 | 代码核实待运行复验 |
| OLD-33 | P2 | 十六、全量审查 | 复制导入失败后未先询问即把实例改为原地接管模式 | CF/zip 半成品已修：src/modpack_import.py:23-30,350-353 _inst_guard 异常 purge。仍存：src/scan_dialog.py:781-792 复制真失败（非用户取消）先执行 import_external(link) 再弹 info 告知回退（i18n.py:1672），未事先征得同意。原 P1 降 P2：不再静默且不改写原目录文件 | 回退原地接管前先弹确认框让玩家选择 | 旧账 L1257 | 代码核实待运行复验 |
| OLD-34 | P2 | 十六、全量审查 | 同一版本Java并发安装共用临时包互删目录致损坏 | 缓存失效已修：src/core/java_install.py:333-335 invalidate_scan_cache；zip CRC 已加 :293-298。无 hash 是 §五十一明确不做（docs/quality_punchlist.md:2538）。仍存同 major 无并发锁：java_install.py:208-211 固定 jre-{major} 与 _dl_{major}.zip.part，:287-289 先 rmtree target；安装期自动装 Java（src/core/install.py:679）可与手动装并发互写 | 按major加安装互斥锁隔离并发下载目录 | 旧账 L1266 | 代码核实待运行复验 |
| OLD-35 | P2 | 三十一、round-225：全项目只读审计 | 切英文界面后系统文件对话框仍是中文按钮与格式 | 代表项已修部分：i18n 缺键与 `{xxx}` 占位符（src/i18n.py:48-49,419,509 中英齐 + test_round226_fixes.py:126-136）、配置导入类型校验（src/settings_dialog.py:2623-2637）、图标 seen 计数与直连回退（src/async_image.py:280-298,243-248）、.mrpack sha1（src/net_api.py:3387-3390）。仍存「Qt 翻译写死 zh_CN」：main.py:191-207 无条件 `QLocale.setDefault(QLocale('zh_CN'))` 并加载安装 `qt_zh_CN.qm`（全 src 无卸载/按语言切换 QTranslator 逻辑），切英文界面后原生文件对话框仍中文（§32:1798 列为留待专项） | 按当前界面语言加载对应qt翻译并设置QLocale | 旧账 L1763 | 代码核实待运行复验 |
| OLD-36 | P1 | 三十三、round-257 后续待办 | 关闭扫描或Java窗口时主线程卡等一两秒无响应 | 三处关窗 `wait(1500~2000)` 仍在主线程同步执行：src/java_manager_dialog.py:560 关闭处理里 `thr.wait(2000)`；src/pages_instances.py:1271-1281 `closeEvent` 里 `w.wait(1500)`（另 :3799 有 `w.wait(3000)`）；src/scan_dialog.py:595 `shutdown()` 内 `w.wait(1500)` 被 `closeEvent`/`done`（:972-978）直接调用。未统一改为 finished 后延迟销毁 | 统一中断信号并用finished回调关闭对话框 | 旧账 L1817 | 代码核实待运行复验 |
| OLD-37 | P1 | 三十三、round-257 后续待办 | 拖动投影层数滑块逐格上色无防抖大图卡死界面 | src/schematic_dialog.py:50-61 `set_layer` 仍双层循环逐格 `bp.color_for` + 每格新建 `QColor(r, g, b)` + `img.setPixelColor(x, z, ...)`，全文件无 `scanLine` 批量写与颜色表缓存；:177-187 `_show_layer` 同步执行 layer_grid + set_layer，无 120ms 防抖定时器。拖滑块大图仍卡 | 改用scanLine与颜色缓存并加120ms防抖 | 旧账 L1818 | 代码核实待运行复验 |
| OLD-38 | P1 | 三十三、round-257 后续待办 | 设置里点清缓存主线程同步遍历删文件致界面假死 | src/settings_dialog.py:2658-2680 `_clear_cache` 点击后仍在 UI 主线程同步遍历 `cache/icons` 与 `cache`，逐文件 `os.path.getsize` 累加并递归 `os.walk`（:2666-2675）+ `shutil.rmtree` 后才弹完成框，无 `Worker` 与进度回调。缓存文件多时点击清缓存界面假死 | 清缓存与统计移入Worker并回传进度 | 旧账 L1820 | 代码核实待运行复验 |
| OLD-39 | P2 | 三十三、round-257 后续待办 | 每次切换当前实例都全删重建首页卡片引起闪动 | src/main_window.py:2754-2765 `_on_current_changed` 切实例仍调 `self.home._refresh()`；首页实例网格刷新段 `src/main_window.py:1482-1491` 仍 `while lay.count(): lay.takeAt(0)` 对每个旧卡片 `setParent(None)` + `shiboken6.delete` 再全部新建，未按实例 id 做 diff。仅加了重复 id 早退（:2757-2759），真正切换仍全量重建 | 首页卡片按实例id做增量更新仅改选中态 | 旧账 L1821 | 代码核实待运行复验 |
| OLD-40 | P2 | 三十三、round-257 后续待办 | 任务面板每600毫秒无差别清空重建所有任务行控件 | src/task_panel.py:176-178 仍是 600ms timer 直连 `self.refresh`；:189-216 `refresh()` 无任何 revision/签名守卫，每次 `while self._rows.count() > 1` 把行 `takeAt` 后全删并重新构造全部标题与 `_TaskRow`（running 与 recent 最多 20+ 条）。任务不变也每 0.6s 全量重建 | 计算任务列表签名仅变化时才增量更新行 | 旧账 L1822 | 代码核实待运行复验 |
| OLD-41 | P2 | 三十三、round-257 后续待办 | 图标下载回调在主线程解码图片并做平滑缩放 | src/async_image.py:305-327 网络完成回调（QNetworkReply 信号回主线程执行）里仍 `pm = QPixmap(); pm.loadFromData(...)` 并 `pm.scaled(..., Qt.SmoothTransformation)`，:325 与 :404/:679 均用 `QPixmap.scaled`，全文件无在线程内用 `QImage` 缩放再转换的 Worker 路径 | 线程内用QImage缩放后经队列信号回主线程 | 旧账 L1823 | 代码核实待运行复验 |
| OLD-42 | P2 | 三十三、round-257 后续待办 | 圆角卡片每次重绘重复创建路径和颜色对象增加开销 | src/theme.py:1517-1534 `RoundedCard.paintEvent` 每帧仍新建 `QPainterPath()`（:1521）、`QColor(fill)`（:1531）与 `default_card_fill(self)`，:1537 左侧 accent 条再建一个 `QPainterPath()`，无 path/pen/color 缓存复用 | 缓存圆角路径与画刷仅尺寸或配色变时重建 | 旧账 L1824 | 代码核实待运行复验 |
| OLD-43 | P2 | 三十四、round-258：按用户要求「查全部类似地方」穷举复查 | 商店列表与存档页清空旧卡片未脱离父容器易留叠影 | 多数循环已加 setParent(None)（全 src 34 处 takeAt 中 26 处附近有，含 task_panel.py:196-200 等）；其余命中多为 spacer 移除（pages_browse.py:342、pages_instances.py:1677 无 widget）或复用重排（store_detail.py:990 走 hide 非 delete）。但仍有两处真实控件清空循环只 deleteLater 未 setParent(None)：src/pages_browse.py:1097-1101（商店 reset 清空 `_vbox`）与 src/saves_dialog.py:335-339（存档页清空 `host_lay`）。原 P1 降 P2：已收敛到 2 处局部叠影/重入残留风险 | 删除控件前先setParent(None)脱离父容器 | 旧账 L1873 | 代码核实待运行复验 |
| OLD-44 | P3 | 三十七、老账交叉核对：遗漏与复发 | 换强调色后部分弹窗提示文字仍是旧色，重开窗口才完全统一 | src/skin_dialog.py:545（状态文字仍写构造期/即时 COLORS 内联色）; src/main_window.py:347（目前仅实例卡与留意行等局部做了 retheme）；该行备注提到「§三十四约 40 处内联 COLORS 建议整体一起做」：#8 单点已修（sub1），整体内联色收敛仍未做（当前 src 约 309 处 COLORS[ 字面引用，含未随主题重刷的内联样式） | 逐步用主题 QSS 属性选择器替代内联色 | 旧账 L2078 | 代码核实待运行复验 |
| OLD-45 | P3 | 三十七、老账交叉核对：遗漏与复发 | 浏览器自动拉起失败无提示，链接纯文本不可选只能手抄 | src/login_dialog.py:458（返回值 False 不检查，异常也 pass（457-460））; src/login_dialog.py:454（URL 仅写进普通 QLabel（无 TextInteractionFlags，不能选中复制，另有打开/复制码按钮兜底））；比原描述轻（已有 URL 文本、手动打开按钮、自动复制验证码），但拉起失败仍静默；同行 wait(6000) 主线程等待并入 line 2096 sub1，不重复计 | 检查打开返回值失败时弹提示并支持一键复制链接 | 旧账 L2090 | 代码核实待运行复验 |
| OLD-46 | P2 | 三十七、老账交叉核对：遗漏与复发 | 多层继承版本只合一层父配置，祖辈库丢失 | src/launch.py:550（AC 直接委托 mll get_command（550-551），src 内无多层展平）；直接核对 venv mll 8.0：_helper.py:151-192 inherit_json 只读一层父 json 且保留原 inheritsFrom，_helper.py:358-359 与 command.py:194-195 均只 if 调用一次 → A→B→C 链 C 的 libraries/arguments 不进 classpath | 先在启动链路展平多层继承再组命令 | 旧账 L2094 | 代码核实待运行复验 |
| OLD-47 | P3 | 四十五、交付后复扫「哪里没做好」 | 体检算了可补装项数量却不展示也不使用，属半成品死字段 | src/core/instance_health.py:595（installable 只在 instance_health 内部统计与返回字典出现（584、595），全 src 无其他消费端） | 删除 installable 字段或接入体检界面展示 | 旧账 L2331 | 代码核实待运行复验 |
| OLD-48 | P3 | 四十五、交付后复扫「哪里没做好」 | 启动早期切换实例后，同一实例后续首页刷新可能被去重吞掉 | src/main_window.py:2759（在检查 hasattr(self,'home') 之前就写入去重 id（2757-2761））；代码顺序仍为 2757 判重→2759 写 _last_current_notified→2760 if not hasattr(self,'home'): return，原描述精确成立 | 先判 home 是否存在再写去重标记 | 旧账 L2332 | 代码核实待运行复验 |
| OLD-49 | P2 | 四十五、交付后复扫「哪里没做好」 | 批量更新部分模组失败时仍弹已更新成功数，失败项还被移出待更新筛选 | src/mod_updater.py:175（update_mods 只返回成功整数 ok，备份失败 continue 不记录失败明细（171-175））; src/mod_list.py:756（_fin 清空全部待更新标记（含失败项）（756））; src/mod_list.py:759（toast 只报成功数 N 不提失败数（759）） | 让 update_mods 返回失败清单并在汇总里提示重试 | 旧账 L2333 | 代码核实待运行复验 |
| OLD-50 | P3 | 四十五、交付后复扫「哪里没做好」 | 同一秒内连续改忽略项时指纹可能不变，首页体检缓存误命中旧结果 | src/core/health_ignore.py:141（仍取秒级 at 最大值（141））; src/core/health_ignore.py:142（仅叠加桶内条数，同秒 A↔B 替换且条数不变则指纹相同（142）） | revision 改用内容哈希或单调递增计数 | 旧账 L2339 | 代码核实待运行复验 |
| OLD-51 | P1 | 四十七、批量代码级差异审查 | 常驻后微软令牌过期不在启动前续期，联机可能鉴权失败 | src/core/auth.py:321（auth.py 无 expires_at 字段，只有手动/静默函数不存过期时刻）; tests/test_round263_auth_batch2.py:177（round-263 测试显式断言 launch.py 不调用启动前刷新（把暂缓固化为契约））；台账 §四十八因需真实账号样本列为“明确不做”，测试亦锁定当前未接状态；但对常驻挂机的玩家，正版会话令牌过期后启动仍可能联机鉴权失败，故按未修项如实列出而非当成产品承诺 | 记录 expires_at 并在启动前按需静默刷新令牌 | 旧账 L2388 | 代码核实待运行复验 |
| F-003 | P2 | src/pages_browse.py:698-730,974-980 | 资源中心结果区内嵌小滚动框 + 外置分页条，20 张卡一屏仅完整露 4.5 张，第 5 张被分页条拦腰切半；左筛选列 239px、版本下拉初始空白 | E2 store_final_geom vp=[704,422] inner=[704,1870] vbar_max=1448；卡片 y=0,94,... h=84；E4 d1_store_wait_3_0.png | 统一外层滚动容器与分页语义（每页条数对齐一屏可见卡数）；版本下拉补「全部版本」占位；缩窄左筛选列 | 本轮 Stage 2/3 新发现 | 已实测复现 |
| F-010 | P2 | src/pages_browse.py:676,698 | 900×600 最小窗口下资源中心筛选列出横向滚动条压住「隐藏已安装」、页头标题与「下载到实例」贴死、卡标题省略 | E4 a8_min900x600_store.png；几何探针因 in_scroll 豁免未报，后补 h_scroll_in_sa 检查 | 窄窗下筛选列折叠/可滚动区域独立裁切；页头用 ElidedLabel 与最小间距约束 | 本轮 Stage 2/3 新发现 | 已实测复现 |
| F-015 | P2 | src/settings_dialog.py:3177-3205; src/win_rounded.py:354 | 设置「不保存/取消」不回写控件（幽灵草稿）；text_input 输入框按 Enter 触发取消丢弃输入 | E2 信号序 ['edit.returnPressed','edit.editingFinished','btn:取消']，返回 ok=False；设置取消后 tray_chk 仍勾选、is_dirty 恒 True | discard_changes 后 _sync_ui_to_cfg 回写控件；text_input 关 cancel autoDefault 并连接 returnPressed→确定 | 本轮 Stage 2/3 新发现 | 已实测复现 |
| F-022 | P2 | src/settings_dialog.py:776-912,1071 | 设置分区归类错位（关窗藏托盘在外观、开场动画在启动）、开场动画说明单行截断 32px、两条托盘文案绕口、焦点环默认勾选却不绘制 | E2 T02 geometry_audit clipped_text text_adv=668 > width=636；焦点环 feedback.py:338-358 只置 _focused 从不绘制 | 行为设置归「启动/高级」、开场动画归「外观」；说明换行；明确区分点 X 与点最小化；焦点环实绘或移除开关 | 本轮 Stage 2/3 新发现 | 已实测复现 |
| F-023 | P2 | src/settings_dialog.py:525-588 | 设置 9 分区首次懒构建主线程卡顿：启动 168ms、模块 118ms、外观 109ms | E2 16ms 心跳探针逐分区实测；基础/账号/高级 16~21ms，Java 扫描已在 Worker（好设计） | 空闲时预热重分区或骨架先上屏再填重控件 | 本轮 Stage 2/3 新发现 | 已实测复现 |
| F-027 | P2 | src/mod_list.py:287-294 | 模组页点名字/描述区域直接勾上批量「删除所选」；缺前置模组零标记、筛选器无异常项 | E2 b2a_fix F2 + E4 b2afx_f2_after_middle_row_click.png；启停改磁盘 .jar↔.jar.disabled、右键复制文件名与紫色白勾复选框均正常（防误报） | 仅允许勾选框与明确复选框区域触发批量选择；行上显示 broken_dep 徽标并加「异常/依赖」筛选 | 本轮 Stage 2/3 新发现 | 已实测复现 |
| F-028 | P2 | src/mod_check_dialog.py:375-378; src/core/instance_health.py:577-586 | 体检面板「缺前置模组」指引去资源中心装，动作按钮却只有「忽略此项」；一键修复安全项跳过 mode=='install' | E2 b2a A5 + E4 b2a_a5_health_panel_embedded.png；文案指向资源中心但无跳转按钮 | 为 missing_dep 绑定「去资源中心搜索」跳转或补装动作（保持 repair_all 不并模组域边界） | 本轮 Stage 2/3 新发现 | 已实测复现 |
| F-033 | P2 | venv/Lib/site-packages/minecraft_launcher_lib/java_utils.py:41; src/core/java.py:158 | 第三方 mll 8.0 的 java -showversion 以 text=True 无 errors='replace'，中文 Windows 输出 GBK 时子进程 reader 线程抛 UnicodeDecodeError | E2 C2/C3 沙盒 stderr 复现 2 次 _readerthread UnicodeDecodeError byte 0xd3；调用链 src/core/java.py:158 → mll java_utils.py:41；AC 自身 easytier/launch/install 已补 errors='replace' | 按红线不改第三方原版；在启动器侧为该子进程传 PYTHONIOENCODING=utf-8 或独立容错包装，并在升级 mll 时核查上游是否修复 | 本轮 Stage 2/3 新发现 | 已实测复现 |

## 三、统计

按级别（已移除 round-271~276 修复的 24 条现役项，F-031 并入 F-007）：P0 0 / P1 27 / P2 24 / P3 7
按状态： 代码核实待运行复验 50 / 已实测复现 32

## 四、第二阶段已修（round-271 / 272，勿重报）

| 编号 | 修法与验证 |
|---|---|
| F-007 | 切语言仅增量落盘 `language` 键（`src/settings_dialog.py`），重启不回旧语言；round-272 21 PASS |
| F-014 | 首页 `mode=="install"` 走 `HealthPanel._run_install`（`src/main_window.py`）；round-271 24 PASS |
| F-016 | `_switch_stack` 返回 bool + `_restore_nav_row` 回滚 currentRow；`ask_save_dialog` 默认「取消」；round-272 21 PASS |
| F-017 | `discard_changes` 末尾 `reload(preserve_cfg=True)` 回写控件，`is_dirty()` 归零；round-272 21 PASS |
| F-018 | 底部按钮改「放弃更改」「保存并关闭」，保存后回首页；round-272 21 PASS |
| F-021 | `_on_attention_action` 仅「继续玩」切默认实例；round-271 24 PASS |
| F-024 | `_check_java` 按 `java_plan`、`_check_gamefiles` 查 version json 与 libraries；round-271 24 PASS |
| F-029 | P0 `HealthPanel(inst, ...)` + 补装四信号接线 + 失败 `mark_failed` 保留重试；round-271 24 PASS |
| F-030 | `closeEvent` 只合并几何两键写盘、任务确认早于托盘、托盘文案消歧；round-272 21 PASS |
| F-031 | `retranslate_ui` 属性名改 `settings_page`；round-272 21 PASS |

统计更新：82 条现役项移除 10 条 → **72 条**，其中 P0 0 条。

## 五、批 4 已修（round-273，勿重报）

| 编号 | 修法与验证 |
|---|---|
| F-008 | 状态栏任务按钮、顶栏主题按钮、百宝箱文本、商店「版本库/任务」、实例「回收站」全部接入 retranslate_ui；round-273 26 PASS |
| F-032 | 启动默认语言取 `QLocale.system().uiLanguages()`、手动覆盖即时落盘、Qt 翻译随语言动态装卸；`pick_files` 改原生 Windows 框跟随系统区域；round-273 26 PASS |

## 六、批 3+5 已修（round-274 / 275，勿重报）

| 编号 | 修法与验证 |
|---|---|
| F-001 | 取消单成员分组、关闭 uniformItemSizes、按需滚动条；设置底边 895→491px；round-274 17 PASS |
| F-002 | store.meta 去 `{downloads:,}`；round-275 16 PASS |
| F-004 | dialog-only 项不改写 _last_page_row；round-274 17 PASS |
| F-005 | _msgbox 显示走 t()、confirm 去紫色 accent、默认安全键「否」；round-275 16 PASS |
| F-006 | 外部实例删除确认如实分支，执行体零改动；round-275 16 PASS |
| F-009 | 分页「回到首页」→「第一页」；round-275 16 PASS |
| F-011 | 折叠重建恢复当前页高亮 + 单键增量写盘；round-274 17 PASS |
| F-012 | 折叠分隔行 12px 而非 48px，设置首屏可见；round-274 17 PASS |
| F-013 | F5 按当前页分发 + Ctrl+, 打开设置；round-274 17 PASS |
| F-020 | text_input 回车=确定；round-275 16 PASS |

仍未修（留现役表）：F-003（资源中心外层单滚动与分页语义）、F-010（900×600 窄窗筛选列）。

## 七、批 6 已修（round-276，勿重报）

| 编号 | 修法与验证 |
|---|---|
| F-019 | 设置分区补 UserRole key；_select_settings_section 改查 settings_page._sec_list；round-276 9 PASS |
| F-025 | _do_clear_cache 仅计真实删除字节 + Worker 异步 + 防重入；round-276 9 PASS |
| F-026 | SavesDialog 设 WA_DeleteOnClose + 页头「关闭」按钮；round-276 9 PASS |

刻意保留 / 留待下轮：F-027 的整行勾选为 PCL 式刻意设计（勿盲改），其缺依赖徽标与异常筛选仍待修；F-003 / F-010 / F-028 与 OLD-* 仍在唯一现役表。
