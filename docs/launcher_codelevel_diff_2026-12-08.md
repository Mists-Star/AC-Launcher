# 批量代码级差异审查：AC Launcher vs 其他启动器（2026-12-08）

> 用户要求：「批量查启动器和其他启动器的代码级差异和制作问题」。
> **只读审查，本轮不改业务代码**。四路并行：启动/认证、下载/安装、实例/模组、诊断/UI。
>
> ## 对照来源的边界（先把丑话说前面）
> 仓库内**没有第三方启动器源码**（`docs/launcher_interop_audit_2026-11.md:100` 早已明确）。
> 因此「代码级差异」的尺子是三类，不是逐仓库 diff：
> 1. **本地 mll 8.0 真实源码**（`venv/Lib/site-packages/minecraft_launcher_lib/`）——AC 把
>    版本 json 解析/继承/命令行构造/安装期下载整体委托给它，这是唯一能逐行读的第三方代码；
> 2. 已有对标文档里记录的**规范条文与实现细节**（interop audit / 2026-11 横评 / LumilioCL 深读 / 功能缺口）；
> 3. 主流启动器公开实现惯例（PCL2 / HMCL / Prism / MultiMC / Modrinth App）。
>
> 每条都带 `file:line` 证据。**已抽查复核 P0 与关键 P1 的行号准确性**。
> 与 `quality_punchlist.md` 的关系：那份查 AC 内部一致性，这份查 AC vs 业界口径；
> 历史文档里**已修的项不重复报**，只标当前状态。

## 结论速览

- **新增 P0：1 条** —— mll 续传接受错位 206（历史 P0-2「已修」的回归面）。
- **P1 未修/部分修**：启动认证 8 条、下载安装 7 条、实例模组 5 条、诊断/UI 6 条。
- **共同主题**：AC 在「自有下载器」「会话记录」「事务回滚」上已强于主流，
  但凡**委托给 mll 的路径**（补库/资源/命令行模板）就留着 mll 的默认值口径，
  与 AC 自己的判据不一致——这是本轮最系统性的制作问题。

---

## 一、启动与认证链路

### P1（未修 / 部分修）

| # | 位置 | 差异 | 对照 | 影响 |
|---|---|---|---|---|
| 1 | `src/login_dialog.py:619-623`、`src/accounts.py:29-30,148`、`src/launch.py:1130-1134` | 离线账号 UUID 为空串，落库用 `uuid4().hex[:12]` 内部 id，直接当 `--uuid` 用；无 `OfflinePlayer:<name>` UUID v3 | interop audit §P1、主流启动器惯例 | 离线服白名单/OP、存档归属、UUID 相关 mod 异常，改名/重启身份漂移 |
| 2 | `src/launch.py:383-411` | authlib-injector 参数传本地 `authlib-injector-config.json` 路径 `-javaagent:{jar}={cfg_path}`；官方形式是 `={API根URL}`。固定配置文件多账号共享还互相覆盖 | 官方 README 部署节、interop audit :58 | 外置登录 agent 无法按官方形式解析，多账号串味 |
| 3 | `src/core/auth.py:273-293` | 微软 token 不写 `expires_at`，`expires_in` 只用于 device-code 轮询截止；刷新只在启动器启动时（`main.py:453-461`）与皮肤 401（`skin_dialog.py:570`），`launch_instance` 无启动前刷新 | interop audit :56；HMCL/Prism 保存过期时间并续期 | 常驻后点启动用过期 token，正版服/皮肤/签名静默失效 |
| 4 | `src/core/auth.py:363-384,403-409` | Yggdrasil `clientToken` 每次随机生成、不返回、不持久化，全仓无 `validate/refresh/invalidate` | wiki.vg Yggdrasil、interop audit :77 | 外置账号 token 失效只能重输密码，无法安全登出 |
| 5 | `src/launch.py:292-305,1129-1155` + mll `command.py:60` | `${user_type}` 被 mll 硬编码成 `msa`，AC 无后置修补；1.19+ 的 `--xuid`/`--clientId` 不注入 | interop audit :65；mll `command.py:60` | 离线/外置账号身份错标，现代版本聊天签名/Realms 能力异常 |
| 6 | `src/launch.py:599-629,1216-1249` | 补库只从单份 `_vjson` 收 sha1/size，缺元数据时手拼 `libraries.minecraft.net`，以 `len>1000`+`PK` 为底线，失败仍宽容启动 | mll `install.py:86-90`、`command.py:29-35` | 私有 maven 库补不回，无 sha1 的假 jar 可占 classpath |
| 7 | `src/launch.py:863-882,1195-1271` | 完整性 `_skip` 只查 `<id>.json` 存在，不校验 client jar / assetIndex+objects / log_configs / processors 产物 | mll `install.py:145-189,227-235` | json 在但依赖损坏时跳过修复 |
| 8 | `src/launch.py:632-665` ↔ `:1175` | `_prepare_natives` 定义 `on_repair` 回调但调用点从不传，失败静默返回 None 仍启动 | 老账 `quality_punchlist.md:117,2279`（已登记，**留专项**：传回调会与后续 classpath 修复重复下载） | 老客户端 `NativeLibraryNotFound` 秒退且无补救 |

### P2

| # | 位置 | 差异 | 对照 |
|---|---|---|---|
| 9 | `src/launch.py:301-304` + mll `command.py:229-234` | `enableLoggingConfig=True` 已设，但全仓无 `assets/log_configs` 存在性检查/补下 | mll `install.py:167-171` |
| 10 | mll `command.py:65`，AC 全仓无 | `${game_assets}` 展开到 `assets/virtual/legacy`，AC 从不生成该目录 | mll `install.py:119-132` 只写 indexes/objects |
| 11 | `src/core/java.py:254-300,324-338`、`src/launch.py:949-954` | Java 兼容仍用硬编码连续区间 + 单份 `javaVersion.majorVersion`，不读 `compatibleJavaMajors`、不沿 `inheritsFrom` 回溯 | interop audit :73 |
| 12 | `requirements.txt:3` | mll 未锁版本（venv 实为 8.0，`.../version.txt`），重建环境后 rules/继承/logging 行为可能漂移 | interop audit :75 |

### 确认做对 / 由 mll 正确覆盖

- 账号字段归一化 `accounts.py:33-52` + `launch.py:1130-1134`（原 P0 已修）；`install.py` 顶部 `import json`、LiteLoader 子 json 继承父参数并写 `jar`。
- authlib jar 固定版 + sha256 唯一信任源、`.version` 旁路已删（`core/authlib.py:22-27,101-128`）。
- accounts.json 原子写（`accounts.py:131-142`）；微软 refresh 的 client_id 记录与复用。
- 游戏进程 cwd 与 pre/post/exit hook 均用 `gameDirectory`（`launch.py:1062-1064,1337,1365,1371`）。
- mll 正确覆盖：rules/features、版本继承与 libraries 合并、classpath 与模板变量、安装期 artifact/asset/log sha1、natives `${arch}` 与 `extract.exclude`。

---

## 二、下载与安装链路

### P0（新发现，回归面）

| # | 位置 | 差异 | 影响 |
|---|---|---|---|
| 1 | `src/core/mirror.py:1261-1272` ↔ `:1285` | mll 续传收到 206 只取 `Content-Range` 的**总长**，不核对**区间起点 == 本地 `.part` 长度**，仍以 `"ab"` 追加。自有下载器同问题已修（`net_api.py:352-360` 有 `_parse_content_range` 起点校验并从不匹配时丢弃重下） | 镜像/CDN 对 `Range` 返回 `206 bytes 0-` 时，把文件头接到断点尾部 → 无 sha1 的 maven/loader jar 静默损坏。**已抽查复核证据成立** |

### P1

| # | 位置 | 差异 | 对照 |
|---|---|---|---|
| 2 | `src/net_api.py:49`、`core/install.py:584,602`、`core/auth.py:86`、`async_image.py:271` | UA 仍是 `MC-Launcher/0.1 (local dev)` 泛化串 | interop audit :72、Modrinth API 条款（唯一可识别 UA） |
| 3 | `src/net_api.py:326-404`、`core/mirror.py:1257-1325` | 200 但内容不是文件（HTML 错误页）无 Content-Type/魔数检测；mll 无 sha1 目标会把 HTML 写进 jar | 2026-11 横评 :82-86 |
| 4 | `src/core/mirror.py:1298-1301` ↔ `src/net_api.py:365-377` | 低速判据只覆盖 mll resume，且 `win_start` 初始化后不滚动（累计均值非滑动窗口）；自有下载器仍只有 chunk 读超时 | 2026-11 横评 :72-75 |
| 5 | `src/core/mirror.py:884-894` ↔ `src/net_api.py:351,378-386` | 429 + Retry-After 只覆盖 MirrorSession（上限 20s、HTTP-date 忽略、第二次仍计源失败）；自有下载器把 429 当确定性 4xx 直接失败 | 2026-11 横评 :77-80 |
| 6 | `src/modpack_import.py:432-444` ↔ `batch_download.py:133-137,153-155` | CF 整合包取消链断：`BatchItem` 未接 callback/cancel，`_on_progress` 忽略 `progress` 返回值（docstring :369-370 声称可取消），`BatchEvent` 只在任务开始前检查 | **已抽查复核证据成立** |
| 7 | src 全量无 | 实例级互斥锁缺失（无 `.ac_install.lock` / `fcntl` / `msvcrt`）；`install.py:89`、`modpack_import.py:385-386` 的 guard 只做失败清理不是互斥 | 2026-11 横评 :88-91、XMCL instance_locks |
| 8 | `src/core/java_install.py:126-153,233-254,291-296` | Java 安装从 USTC 目录 HTML 正则抓 URL，只做 Range/HTTP + `is_zipfile`，无校验和/签名；对比自更新有 sha256+Ed25519 信任链 | 新发现 |

### P2

| # | 位置 | 差异 |
|---|---|---|
| 9 | `src/core/update_install.py:54-147` | 更新仍整包（135MB），无逐文件清单/增量逻辑；但 sha256+size 校验与 3 秒存活后删备份的回滚已完整 |
| 10 | `src/net_api.py:924-930,1181,1300-1302` | Modrinth sha1 已落盘校验，但 `_primary_hashes` 的 sha512 无校验；CF `fileLength` 只进元数据，`download_file` 无 `expected_size` 参数 |
| 11 | `src/core/mirror.py:1146-1160` | 大文件分片 sha1 在 `os.replace` **之后**校验，失败保留已落盘坏 jar；自有下载器在 `.part` 阶段拦截（`net_api.py:637-649`） |
| 12 | `src/store_search.py:152-157` | 无 ETag/304（明确写 cannot do conditional HTTP requests） |
| 13 | src 全量无 `testzip` | 无 ZIP/JAR 结构校验；`java_install.py:291-296` 只 `is_zipfile` |
| 14 | `src/launch.py:966`、`core/java.py:150`、`core/java_install.py:27` | Mojang runtime 未优先（mll 会下 runtime，AC 启动只走本机扫描 + Adoptium） |
| 15 | `src/core/shared_libs.py:94-135` | 无内容寻址 mod 去重（只做 libraries/assets 池） |
| 16 | `src/core/mirror.py:172-176,762,778` | 源健康 `_HEALTH` 进程级，不随 InstallContext 隔离，并行安装共享 90s 冷却（**需验证**：双安装线程让镜像连续失败，看另一安装是否跳过） |

### 确认做对 / 领先

- 自有下载器 `.part` + Range + 起点校验 + 416 总长校验 + hash 在 replace 前（`net_api.py:278-404`）；分片严格要求 206 + 段起点（`:571-600`）。
- mll 安装路径已有 `.part`/Range/单遍 sha1/原子替换、429 分支、低速重连（`mirror.py:1213-1325`）。
- 取消可掐在途 socket、杀安装器进程树、per-thread InstallContext（`mirror.py:485-687`）。
- 源健康表/冷却/慢源让位 + 48 并发（`mirror.py:143-169,712-715,1423-1471`）。
- mll 原生 sha1 覆盖 artifact/assetIndex/objects/logging/mrpack；AC wrapper 未削弱。
- 自更新 sha256+size+回滚先验证再删备份；共享 libraries/assets junction 已落地。

---

## 三、实例与模组链路

**无 P0**。P1 5 条、P2 9 条。

### P1

| # | 位置 | 差异 | 对照 |
|---|---|---|---|
| 1 | `src/scan.py:298-335,470-505`、`src/scan_dialog.py:719-731` | MMC/Prism 导入只解析 cfg 键值 + mmc-pack 的 net.minecraft/loader；`instance.cfg` 的 `JavaPath/JvmArgs/OverrideJava/iconKey`、patches 的 `+tweakers/libraries/mavenFiles` 全丢（全仓无 patches 解析） | interop audit :64、punchlist :2075（旧账复核，未修） |
| 2 | `src/scan.py:490,502,526,554` ↔ `src/launch.py:917-925`、`core/instance_rebuild.py:219-221`、`i18n.py:1607,1616` | `needs_convert` 仍是死字段：写入/存储有，启动链路零消费、rebuild 无条件清，但 UI 承诺「首次启动自动重建」 | punchlist :2066-2068,2250（旧账复核，未修） |
| 3 | `src/mod_updater.py:95,100,106`、`core/mod_sources.py:110-113`、`modpack_import.py:465-468` | 更新检测只走 Modrinth；CF 整合包登记了 `project_id` 却无人读取，回退文件名猜 slug 易误更新 | round-41 缺失矩阵、功能缺口文档 :43（新发现/未修） |
| 4 | `src/core/modmeta.py:18,180` ↔ `crash_analysis.py:452-453`、`core/mod_check.py:95-97` | NeoForge 1.20.5+ 改用 `META-INF/neoforge.mods.toml`，元数据层认识，但依赖扫描只认 `mods.toml` → missing_dep/duplicate_id 漏报 | 新发现（**已抽查证据成立**，建议真实 1.20.5+ 样本验收） |
| 5 | `src/core/backup.py:104-109` ↔ `instances.py:255-260,152-160` | 备份只复制 `inst.mc_dir`，但 `game_dir_override` 可指向任意绝对目录且那才是存档/模组真目录 → custom 布局下备份看似成功实则无存档 | round-41 :5,15（新发现） |

### P2

| # | 位置 | 差异 |
|---|---|---|
| 6 | `src/pages_instances.py:2997-3014,3664-3701`、`modpack_import.py:246` | UI 实际 mrpack 导入直接调 `install.install_mrpack`，不登记来源；`_record_pack_sources` 是无人调用的死函数 → 整合包 jar 无「整合包」标记，更新认不出 |
| 7 | `src/modpack_import.py:220-239` | `import_mrpack()` 读 `raw["dependencies"]` 列表，但 mll `mrpack.py:36-72` 返回扁平 dict 无该键；函数当前仅定义处引用 → 死代码，被调用会建出 vanilla + 假版本实例（**已抽查证据成立**） |
| 8 | `src/modpack_import.py:369-370,439-444`、`pages_instances.py:2925-2929` | CF 包导入取消契约断裂（与二路 #6 同源） |
| 9 | `src/modpack_import.py:340-345`、`instances.py:993-995` | 安装失败原因只 print + 挂动态属性，`asdict` 不含该字段，仅本次会话可见 |
| 10 | `src/instances.py:800-820,891-922,1362-1379` | 回收站目录跨盘 fallback = copytree+rmtree，失败留半份；先写元数据再搬目录，搬不动只报告 → 元数据与磁盘可能不一致（跨盘边界） |
| 11 | `src/instances.py:608-617`、`pages_instances.py:1564-1580` | 分组只有排序，无搜索/分组头/折叠（round-41 部分实现） |
| 12 | `src/pages_instances.py:1909,2460-2464,2185-2230` | 存档管理只打开 saves 目录 + 手动备份/回滚，无 auto_backup/定时配置 |
| 13 | `src/core/mod_meta.py:38-44` ↔ `mod_repair.py:42-44` ↔ `mod_check.py:99-107` ↔ `crash_analysis.py:432-450` | mod_meta 非单一来源：norm_id 两份，Fabric 依赖/Provides 两处各解析一遍（Forge 已统一） |
| 14 | `src/mod_list.py:606-613` | 模组页添加文件直接 `open(dst,"wb")` 静默覆盖同名 jar，与刚修的启停用拒绝覆盖护栏（`:639-640`）不一致 |

### 确认做对

- 文件夹导入已不按第一个 jar 猜 loader（`modpack_import.py:576-620`，round-249）；`_inst_guard` 覆盖四路 importer，mrpack 对话框另有 close/error purge。
- 回收站同盘 `os.replace` + 原样搬回；克隆/右键/手动备份入口齐；duplicate_id/loader_mismatch/missing_dep 静态检测在 `core/mod_check.py:140-213`，Forge mandatory 已统一走 `core/mod_meta.py`。
- CF project_id 按 fileName 反查、匹配不上留空不编造；启停用拒绝覆盖与批量更新备份失败跳过无回归。

---

## 四、诊断、配置与 UI 链路

无 P0。P1 6 条、P2 12 条（含产品空位 1 条）。

### P1

| # | 位置 | 差异 | 对照 |
|---|---|---|---|
| 1 | `src/main_window.py:3881,4064,4167` ↔ `lobby_dialog.py:393`、`diagnostics.py:408`、`main.py:333` | 配置整文件覆盖：closeEvent/切主题/收侧栏都用启动期旧 `self.cfg` 调 `save_config`，而模块侧用新 cfg 落盘 → 联机偏好、诊断页配置重置、模块写入被关窗/切主题吃掉 | punchlist :119「4 份 cfg 快照 merge-on-write」旧账（**已抽查证据成立**） |
| 2 | `src/main_window.py:5463-5465` → `_populate_ac_nav():4232`、`stack.setCurrentIndex(0)` | **AC 布局（默认）切语言强制回首页**：PCL2 分支 `:5460` 已修，AC 分支重建导航写死 row 0 + stack 0 → 在编辑/下载/设置页切语言页面丢失 | §四十四只修了 PCL2 命名域，AC 残留（**已抽查证据成立**） |
| 3 | `crash_analysis.py:286-303` ↔ `:328-355,371-386` | 崩溃结论两套选取算法：`diagnose_latest` 按文本首次出现位置（且日志尾拼在 crash-report 前），`analyze_instance` 按 `_RULES` 顺序每报告 break；消费端分别是 `main_window.py:6546` 异常退出弹窗与 `crash_dialog.py:272` 分析面板 → 同一次崩溃两界面给不同 kind/可疑模组 | lumiliocl_study「同一判据」（**已抽查证据成立**） |
| 4 | `instance_health.py:518-534,566,615` ↔ `launch.py:1310`、`store_detail.py:1349` | 忽略误报只覆盖 `scan_health`/`quick_check`，启动前 critical 预检与装后缺依赖提示直接调 `mod_check.scan_conflicts` 绕过 `filter_ignored` → 已忽略项仍在启动/商店弹提示 | round-261 只补了两条入口 |
| 5 | `core/java.py:417-459` ↔ `launch.py:946,966`、`instance_health.py:367-478`、`diagnostics.py:82-96` | Java 判据仍未单一来源：`java_plan()` 自称共用但只有 `instance_editor.py:937` 消费；启动/体检/自检各写一套（自检只取 major 最大即「有 Java=OK」）→ 体检 Error、启动选了别的 JVM、自检绿色可并存 | punchlist :111,2255 |
| 6 | `core/task_center.py:33-46,173-186,239-257` ↔ `task_panel.py:171-174` | 任务模型只完成地基：有状态机 + 持久历史，但无事件广播（600ms 轮询）、无全局任务页（导航/栈均无 tasks，面板只挂商店 `pages_browse.py:1397`）、模组更新 Worker 不上报 | lumiliocl_study :195-247 事件流/分类/角标/重试 |

### P2

| # | 位置 | 差异 |
|---|---|---|
| 7 | `mod_check_dialog.py:133-139,322-327` | `_parent_notified` 一次门禁，补装完成后再次调用被吞 → 同一次体检先忽略后补装，首页仍显示「未安装」90s |
| 8 | `home_summary.py:194-203`、`instance_health.py:183-186` | 缓存 key 盲点：`find_installed_loader()` 依赖版本目录集合但未进 key（**需验证**：version_id 为空时新建 loader 目录，比较 `scan_health_cached` 前后 key）；`health_ignore.revision` 秒级碰撞是二路 P3 已知项 |
| 9 | `launch_diagnostics_dialog.py:105` | 启动诊断固定 `scan_health(inst, None)` 忽略全局 cfg，其余入口都传 cfg → 同一实例两处结论不同 |
| 10 | `launch_diagnostics_dialog.py:37-44,53,67-74` | 启动命令报告 Java 用 `_setting(inst,"java_path")` 原值（自动模式常空 → 显示裸 `java`），实启走 `select_java` → 「诊断显示正常、实际用另一 JDK」 |
| 11 | `task_center.py:67` ↔ `main_window.py:3031` | 任务级重试几乎不可用：`retry_key` 全项目仅一处填（下载），安装/修复/导入失败无法一键重试 |
| 12 | `i18n.py:14-36,4728-4735`、`pages_instances.py:314`、`pages_browse.py:449` | 英文模式漏中文：LOADER_NAMES / VERSION_TYPE_NAMES 固定中文且不随 `set_language` 变 → 英文 UI 出现「原版/快照」 |
| 13 | `diagnostics_dialog.py:193` | 硬编码英文 `"Diagnostics error: " + err`，中文模式也显示英文（**已抽查证据成立**） |
| 14 | `main_window.py:6566-6568` | 崩溃详情把 `_diag["kind"]`（`mod_dep_missing` 等机器枚举）原样写进「详情/复制诊断」→ 违反项目硬性要求「UI 不出现英文源码名」（**已抽查证据成立**） |
| 15 | `crash_analysis.py:48-114` | 崩溃规则只有 7 条，无 Realms / 聊天签名签名 → 1.19+ 签名失效、Realms 断线只能归 fatal_exception（需真实日志验收） |
| 16 | `instance_health.py:584-586,595` | `installable` 死字段（punchlist :2312 已点名，本轮由一路独立复核再次抓到） |
| 17 | `main_window.py:5508-5511` | 死代码契约：调 `self.settings_dialog.retranslate_ui()`，但对象是 `self.settings_page`（`:4631`）且无该方法；真实刷新靠 `HomePage.retranslate_ui()` → `:803-810` 的 `settings_page.reload()` |
| 18 | `launcher_feature_ideas:12,84,88-89` | 云同步/短码分享/联机诊断空位，全仓无实现（产品空位，非回归） |

### 确认做对 / 无回归

- degraded 消费闭环（§四十六）：`main_window.py:6102-6112` reason 本地化、`last_session.py:6-9` 契约、`home_summary.py:122-141` 独立 kind/文案、i18n 中英各 5 键齐——**无回归**。
- i18n 对称性：中英各 2173 键，差集 0、占位符不一致 0（本轮用脚本复扫确认：所谓「14 个中文独有键」是正则误抓 loader 类型名字典，非真缺翻译）。
- PCL2 语言切换命名域修复未被恢复；设置页草稿保真（`preserve_cfg` + `_lang_switching`），`_DEFAULTS` 91 键覆盖 `_sync_ui_to_cfg` 64 个写入键。
- 缓存关键失效点已接（`core/java.py:103-107` 装 Java 清缓存、`mod_check_dialog.py:515-516` / `main_window.py:4533-4534` 按 id 失效）；忽略签名含 mod_id/family/inst_loader/server/port。
- 崩溃证据链可操作（`crash_analysis.py:158-224,242-262` 指名可疑 jar + Caused by 链，`crash_dialog.py:428-485` 逐条给人工建议）；任务历史 tmp+os.replace 只留 50 条；诊断 UI 检查在主线程补跑。

---

## 五、施工建议（按「判据明确 → 成组 → 需样本」排）

> 本轮**只审不改**。以下是给后续批次的施工顺序，不是已承诺的改动。

### 第 1 批：P0 数据损坏 + 硬判据小修
- **P0 mll 续传错位 206**（二路 #1）：`mirror.py:1261-1272` 复用自有下载器
  `net_api.py:352-360` 的 `_parse_content_range` 起点校验——206 的区间起点
  必须等于本地 `.part` 长度，不等则丢弃 `.part` 从头写，禁止 `"ab"` 追加。
  判据：假 206 响应 `Content-Range: bytes 0-99/200` + 本地 50 字节 `.part`，
  断言落盘文件不是「头 50 字节 + 完整 100 字节」的错位拼接。
- **AC 布局切语言回首页**（四路 #2）：`main_window.py:5463-5465` 的 else 分支
  在 `_populate_ac_nav()`（`:4232` 写死 `setCurrentRow(0)`）后无条件
  `stack.setCurrentIndex(0)`。修法：与 PCL2 分支同构——重建导航后按当前
  `_active_key` 用 `_nav_row(key)` 恢复 row 与 stack，而不是写死 0。
- **机器枚举硬编码进 UI**（四路 #13/#14）：`diagnostics_dialog.py:193`
  改用 t()；`main_window.py:6566-6568` 的 `kind:` 改输出本地化结论名
  （`crash_analysis` 已有 title key 可复用），而不是 `_diag["kind"]` 原值。
  这两条直接命中项目硬性要求「UI 不出现英文源码名」。

### 第 2 批：认证链路成组修（四条互相叠加，分开修验证不出来）
- 离线 UUID v3（一路 #1）、authlib javaagent 传 API 根 URL（#2）、
  `${user_type}`/xuid/clientId 按账号类型注入（#5）、微软 token `expires_at`
  + 启动前刷新（#3）。Yggdrasil clientToken 生命周期（#4）同组。
- 判据用真实 profile 结构走 `build_options`，断言 `--username/--uuid/
  --accessToken/--userType` 与 javaagent 参数；离线账号需稳定 UUID。

### 第 3 批：下载口径统一（同一主题，一次回归）
- UA 换可识别串（二路 #2）、200 HTML 魔数检测（#3）、429/Retry-After
  覆盖自有下载器（#5）、低速判据滑动窗口化（#4）、sha512 与
  `expected_size` 落地（#10）、分片 sha1 移到 replace 前（#11）。
- CF 整合包取消链（二路 #6 / 三路 #8 同源）一并接 `batch_download.cancel()`。

### 第 4 批：实例/模组口径（含需真实样本项）
- 判据明确可先做：mrpack 来源登记接进 UI（三路 #6）、`import_mrpack`
  死代码对齐 mll 契约或删除（#7）、模组添加拒绝覆盖同名 jar（#14）、
  安装失败原因落盘（#9）。
- **需样本验收**：MMC patches 迁移（#1）、needs_convert 闭环（#2）、
  NeoForge `neoforge.mods.toml` 依赖扫描（#4，要 1.20.5+ 包）。
- CF 来源 mod 更新（#3）依赖 `project_id` 消费端设计，单独排。

### 第 5 批：结构性/收益型（工作量或风险大，最后做）
- 实例级互斥锁（二路 #7）、Java 安装校验（#8）、增量更新（#9）、
  备份覆盖 game_dir_override（三路 #5）、存档管理/定时备份（#12）、
  ETag/304、ZIP 结构校验、Mojang runtime、内容寻址去重。

### 明确不建议做
- 换技术栈（Rust/GPUI）、单进程原生插件、照抄 AGPL 代码、WASM 插件框架
  （沿用 `lumiliocl_study.md` 的取舍）。

---

## 边界与验证

- 四路均为**只读静态审查**；抽查复核了 P0（错位 206）、CF 取消链、
  NeoForge toml、`import_mrpack` 契约等关键条目的行号与代码，证据成立。
- 未跑真机启动；#4/5 的实际游戏行为、老版本资源缺失需用真实实例验证。
- 历史文档里已修的项（账号字段归一化、LiteLoader 继承、authlib jar 校验、
  原子写、cwd 统一、sha1 落盘校验、429 分支、range 起点校验等）**不重复报**，
  只在「确认做对」里列出当前状态。
