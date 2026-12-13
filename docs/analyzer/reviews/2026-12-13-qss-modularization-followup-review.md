# QSS 分模块与主题管理：收口复审报告

2026-12-13 · 对象：`9c4d50f7` 之上的工作区修复（未提交）· 对照计划
[2026-12-13-qss-modularization-and-theme-plan.md](../plans/2026-12-13-qss-modularization-and-theme-plan.md)

## 结论

**PASS（不含 Windows 实包验收）。** 首轮 review 判 PARTIAL，列出 5 个问题。5 个都已修复，每项都有一个用例：拿修复前的行为去跑会红，修复后变绿。默认主题的渲染结果没有变化。Windows Full / Lite / Lite Modular 冻结包和 100% / 125% / 150% 缩放仍为 `UNVERIFIED`，用户已明确把它移出本轮范围。

修复由 Codex 完成大部分，它因额度用尽中断。Claude 接手后做了独立复核，补了查询工具的噪声问题和一条遗漏的路由，写了 lesson，并出具本报告。

## 逐项复核

| # | 首轮问题 | 修法 | 反例验证（修复前行为 → 结果） |
|---|---|---|---|
| P2-01 | Batch 方法栏「动画开 + 已选中按下」写死 `#0f4ea9`，绕过 `BATCH_METHOD_PRESSED` | `method_buttons.py` 的局部叠层不再写按下态，用 `:checked:!pressed` 把按下态交回 `batch/methods.qss` 的主题规则 | 把旧叠层注入新用例 `test_batch_pressed_uses_theme_with_and_without_motion`，恰好在 `(动画开, fft)` 这一格红 |
| P2-02 | 组合框圆角测试用简易花括号正则，碰到 `{{CONTROL_*}}` 就漏掉整条基础规则 | 改用 `_qss_parse.iter_qss_rule_blocks`，并断言基础 `QComboBox` 已被解析 | 在真实整表中把基础半径从 7px 改成 9px：统一半径、右侧补偿两条契约都能拦住；旧解析器根本看不到这条规则 |
| P2-03 | 对话框作用域检查只认 `QDialog#X` / `#XDialog` 开头，漏掉 `#channelConfigManagerHtml QLineEdit` 这类写法 | 按选择器链判断：任一祖先是 `QDialog` 或对话框 ID（含跨分片声明的 `QDialog#X`），而末端没有 ID，就算宽泛后代规则。新扫出的 `db_reference_defaults` 三条既有规则已登记白名单，并指向 owner 用例 | 6 种绕过写法（省略类型、`>` 直接子代、中间带容器、属性选择器、逗号第二支）全部被拦；带显式 ID 的正例不误报 |
| P3-01 | `inspect_qss.py QPushButton` 有 643 行输出，规则命中 0；`fileRowImportDetails` 追不到 `IMPORT_BADGE_WARN_INK` | 裸词同时按类型和 objectName 匹配，`#` 前缀则只按 ID 匹配；从 `setObjectName` 追到控件方法和模块级状态表里读取的主题键。**复核补丁**：控件类型查询不再列出全仓 Python 构造点 | `QPushButton`：规则 288 条、Python 噪声 0 行（Codex 版本仍有 647 行）。`fileRowImportDetails`：能列出 `IMPORT_BADGE_WARN_INK` 的取值行和 `_refresh_import_state` |
| P3-02 | `themes/batch.py`、`dialogs.py`、`view_chrome.py` 都落到同一组 28 个宽测试 | 新增 `qss_dialog_theme`、`qss_view_theme` 路由，把 `themes/batch.py` 和 `method_buttons.py` 并入 `qss_batch`，并用它们取代 `qss_shared`。**复核补丁**：`scripts/inspect_qss.py` 原先是未映射路径，已新增 `qss_query_tool` 路由 → `test_qss_theme.py` | 新用例确认每个主题文件只选自己的消费者，不选其他主题的 owner。混合修改（Batch + 共享主题）时两组测试都保留 |

### 补充核对

- **路由取代是按路径生效的**（`select_test_gate._match_owners`）。所以 `qss_batch` 取代 `qss_shared` 只影响 batch 自己的路径，同时改到共享主题时，共享门禁仍会被选中。
- **叠层语义等价**：非按下状态（`:checked`、`:checked:hover`）的透明底和透明边框保持不变；按下态的底色和白字改由应用级规则提供，边框仍由叠层置为透明。依据：Qt 中控件自身的样式表总是压过应用级样式表，与特异性无关，所以必须用否定伪状态让出这个状态，而不能靠写更具体的应用级选择器。
- **已知局限，不阻塞本轮**：对话框作用域检查靠「以 `Dialog` 结尾」或「某处出现过 `QDialog#X`」来识别对话框 ID。如果以后新增的对话框 ID 两者都不满足，检查会漏掉，遇到时要么补一条 `QDialog#X` 声明，要么改名。这是静态启发式，不能替代 Qt 的真实匹配。

## 视觉与渲染

| 场景 | 方法 | 结果 |
|---|---|---|
| Batch 方法栏（Cocoa 真机） | `.state/qss-review-9c4d50f7/batch_pixels.py`：默认色与替代色 × 动画开/关 × 选中/未选中 × 按下/未按下，共 16 组；与修复前 `before-cocoa` 比较像素和图像 SHA-256 | 15/16 逐字节一致。唯一变化是 `替代色-动画开-fft-按下`，从 `#0f4ea9` 变为 `#ab29ef`，正是原先出错的那一格。默认主题 8 组全部不变 |
| 整表渲染 | 首轮已确认拆分前后渲染后 QSS 的 SHA-256 一致。本轮没有改任何 `.qss` 分片和主题取值 | 默认外观不受影响 |

## 测试证据

工作区快照：`HEAD 9c4d50f7`。跑前跑后 `git status` 与 `git diff` 的摘要一致，`git diff --check` 通过。全部用例都在 `TMPDIR=/tmp QT_QPA_PLATFORM=offscreen` 下运行。按测试门禁约定没有跑全量。

| 阶段 | 内容 | 结果 |
|---|---|---|
| 聚焦 | `test_test_gate_selection`、`test_batch_compact_contract`、`test_batch_header_render`、`test_batch_method_buttons`、`test_combo_corner_radius`、`test_qss_scope`、`test_qss_theme` | 177 passed |
| 整表护栏 | `test_qss_border_shorthand`、`duplicate_selectors`、`palette_ratchet`、`selector_liveness`、`qss_source`、`subcontrol_coverage`、`stylesheet_parses`、`selection_signature`、`control_height_scale`、`test_import_boundaries`、`test_no_lambda_signal_connections` | 76 passed |
| 受影响消费者 | `test_db_reference_controls`、`test_file_navigator`、`test_import_notice` | 94 passed |

`run_test_gate.py` 的预检把执行它的 shell 命令行（其中含有 `pytest` 字样）误判为同一 checkout 下已有 pytest 在跑，因而拒绝执行。本轮改为直接串行运行 pytest。这是门禁脚本自身的一个小缺陷，记录在此，本轮未修。

## 范围外

- Windows 三个冻结包及 DPI 缩放验收：`UNVERIFIED`，按用户指示本轮不做。
- `tests/ui/test_dbc_choice_dialog.py` 的长冲突详情滚动断言：重构前已红（视口 292 px、详情底边 580 px），不是本轮引入的回归。
- 深色主题、运行时换肤：不在本期交付范围内（计划 §4）。

## 改动清单（未提交）

- 产品：`mf4_analyzer/ui/drawers/batch/method_buttons.py`
- 工具与路由：`scripts/inspect_qss.py`、`scripts/test_gate_routes.json`
- 测试：`tests/ui/test_batch_header_render.py`、`tests/ui_kit/test_combo_corner_radius.py`、`tests/ui_kit/test_qss_scope.py`、`tests/ui_kit/test_qss_theme.py`、`tests/test_test_gate_selection.py`
- 经验条目：`docs/lessons-learned/qss-tokenized-rule-coverage.md`、`qss-local-overlay-forks-theme-state.md`，以及 `INDEX.md` 中的两行

工作区里另有与本轮无关的未跟踪文件（`CSER TTR/`、三份 12-01/12-11/12-12 计划），提交时不要一并带上。
