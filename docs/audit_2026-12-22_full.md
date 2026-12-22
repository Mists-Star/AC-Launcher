# AC Launcher 全方位审查（2026-12-22，只读）

开工三查：KB `06-ac-launcher.md` 全文 + `00-index.md` + `00-anchor.md` + `WORKFLOW.md` §6；
skill：`design-vs-runtime-audit`、`design-review`。本报告只审不改业务代码。

## 一、总体结论

| 维度 | 结论 |
|---|---|
| 编译 / 双语 | compileall 全过；i18n `zh-CN` / `en-US` 各 2222 键，零缺失 |
| 全量门禁 | **93 / 33**（上批 92/34，无新增失败；round-255/256 波动项本轮 PASS） |
| 致命 P0 | **0**（12-11 判定标准不变：单次常规操作即丢档 / 起不来 / 必崩） |
| 高危 P1 | **5**（12-11 三条未修 + 本轮新增两条） |
| 设计 / 交付 | 视觉主干达标；开源脱敏在文档侧有明显缺口 |

## 二、P1（5 条）

### 12-11 已登记、至今未修的三条

1. **存档页无「实例运行中」护栏** — `src/saves_dialog.py:284/320/299`。对照实例删除有 `_guard_running`（`src/pages_instances.py:2406`）。运行中还原会边写边换位世界目录 → 存档分叉/损坏；删除可能把在用目录搬走。
2. **还原中断在 `saves/` 留幻影世界** — `src/core/saves.py:289/300` 把 `.ac_restore_tmp` / `.ac_old_*` 放在世界同级，`src/core/world_map.py:100` 只判 level.dat。12-11 物理探针已复现「造 3 目录 → 列表出 3 世界」。
3. **世界删除只软删、无恢复入口** — `src/core/saves.py:326` 移到 `backups/deleted/`，`saves_dialog.py` 全文无读取入口；实例侧却有完整回收站 UI（`src/pages_instances.py:1493/1601`）。

### 本轮新增两条

4. **子进程 GBK 输出解码崩线程** — `src/core/easytier.py:294`（`easytier-cli node`）与 `:306`（`ipconfig`）、`src/launch.py:210`（启动后/退出后命令）均 `text=True` 但**未设 `errors="replace"`**。
   - **实测证据**：跑 `tests/shots_all.py` 启动时出现 3 次 `Exception in thread Thread-N (_readerthread): UnicodeDecodeError: 'utf-8' codec can't decode byte 0xd3`（中文 Windows 的 `ipconfig` 输出为 GBK）。
   - **后果**：`subprocess.run` 抛异常被 `except Exception: pass` 静默吞掉 → EasyTier 局域网 IP 探测恒为空、启动/退出钩子命令因中文输出被误判失败。
   - **同仓已有正确范例**：`src/core/shared_libs.py:82` 明确写了 `errors="replace"` 并注释「mklink 输出本地化编码，中文系统=GBK」，修复没同步到上面三处。
5. **开源脱敏漏了文档侧** — 全仓 `git grep` 命中 **108 处「用户反馈/实测/拍板/说「…」」对话转述**：`CHANGELOG.md` 60、`docs/quality_punchlist.md` 16、`NEXT-SESSION.md` 4、其余 28 分布在 `docs/` 与 `LAUNCHER_REFERENCE.md`；另有 `CHANGELOG.md` 约 24 处 `TRAE`/`WorkBuddy` 内部工具名、`AGENTS.md:42`「用户拍板的 AC 设计基调」、`src/theme.py:946`「TRAE 视觉反馈」。
   - **成因**：12-10 的脱敏批次只覆盖 `src/*.py`、`src/core/*.py`、`tests/*.py`、`docs/quality_punchlist.md` 与一次性脚本，未扫 `CHANGELOG.md` 等文档。源码业务层已干净（仅 `core/easytier.py:43-45` 三个公共 gh-proxy 镜像域名，非 PII）。

## 三、P2（8 条）

1. 存档页 `self._worker` 单槽，刷新/备份/还原可并发（`src/saves_dialog.py:218/272/307`）。
2. `ui_kit.empty_state` 提示 `setMinimumWidth(340)`（`src/ui_kit.py:354`）→ 最小宽 362，容器 <376 实测出横向滚动条；当前所有使用点够宽，属潜在约束。
3. `load_config` 坏 JSON 静默回落默认值且不另存坏文件，下次 `save_config` 直接覆盖（`src/settings_dialog.py:254`），无法事后取证。
4. 版本页切语言走 `_apply_filter()`（`src/pages_browse.py:526`），长列表跳回顶部并重放淡入。
5. Quick Play 对 1.20 以下版本无效且无提示（`src/core/saves.py` `quick_play_args`）。
6. `src/instance_editor.py:1096` `_delete_content` 直接 `os.path.join(dir, item.data(UserRole))`，若该值是绝对路径会丢弃根目录。
7. **存档双入口语义重叠**：实例详情「管理与诊断」的「存档管理」（`saves.tile`，`src/pages_instances.py:1865`）打开完整对话框，而「内容分区」的「存档」（`instances.open_saves`，`:1909`）只打开文件夹；两者文案都不说明区别，易误点。
8. `src/theme.py:946` 注释残留内部工具名；`src/core/easytier.py:43-45` 三个 gh-proxy 镜像 URL 建议补注释说明用途（非 PII）。

## 四、已排除（避免重复排查）

- **截图里侧栏高亮停在「首页」、资源中心/设置页全白**：这是 `tests/shots_all.py` 直接调 `win._on_nav(win._nav_row(key))` 而未触发 `currentRowChanged`，加上 `_switch_stack`（`src/main_window.py:4967`）的淡入动画尚未跑完所致，**是截图脚本伪影，不是应用缺陷**。真实点击走 `currentRowChanged.connect(self._on_nav)`（`:4139`），高亮正确。
- 12-11 已排除项复验仍成立：`Worker.finished` 回调内 `isRunning()` 为 False、全库 `.wait()` 0 处、库内 `sys.exit` 0 处、配置与单实例锁损坏均不阻止启动。

## 五、视觉目检（离屏 1280×800，11 页）

首页、实例页、模组页达标：极简基调、分组分隔线、空态图标与引导按钮、默认 Steve 角色锚点均在位；
实例页「管理与诊断」网格第 3 行只有一个孤立「打开文件夹」按钮，视觉略失衡（P2 观感，非功能问题）。
其余页面截图为上述淡入伪影，本轮不做视觉结论。

## 六、建议顺序

1. P1-1 运行态护栏 → P1-2 临时目录移出 `saves/` + 过滤 → P1-3 世界回收站入口（首批）；
2. P1-4 三处子进程补 `errors="replace"`（改动 3 行、收益立竿见影，可并入首批）；
3. P1-5 文档侧脱敏（开源前必做，单独一批，保留 `round-NN` 与作者署名）；
4. P2 按 3 → 4 → 5 → 7 → 其余排序。
