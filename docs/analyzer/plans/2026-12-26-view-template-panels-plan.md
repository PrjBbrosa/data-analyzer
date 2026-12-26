# View 模板面板实施计划

2026-12-26 · 基线 `main@1e6ba1f6` · T0–T11 已执行 · [Mac 源码版验收记录](../verify/2026-12-26-view-template-panels.md) · Windows 打包版未验收

规格：[2026-12-26-view-template-panels-spec.md](../specs/2026-12-26-view-template-panels-spec.md)。本文只写怎么做，§ 指规格章节。

## 1. 顺序

| 阶段 | 任务 | 做完能看到什么 |
|---|---|---|
| 一：小图 | T1 取点和存储 → T2 读画布 → T3 画图控件 → T4 何时取何时存 | 小图能存能画，面板还是旧样子 |
| 二：面板 | T5 菜单 → T6 两个状态弹出框 → T7 保存框 → T8 管理窗口 → T9 多文件窗口 | 每做完一个就能单独看 |
| 收尾 | T10 说明和选测路由 → T11 验收 | |

T1、T2、T3 互不依赖，可以同时做。T5–T9 都改 `view_template_popups.py` 或同一份 QSS，由一个人按顺序做。T5 做完先停一下，用两套主题的 Cocoa 截图对照原型 A 列，样式定了再做后面的。

## 2. 开工前

- `git status` 对账。2026-12-26 时工作区有别的会话在改的 `ui/hints.py`、`ui/quickref.py`、`searchable_combo.py`、`inputs.qss`、`tests/ui_kit/test_qss_scope.py`、`docs/lessons-learned/INDEX.md` 等。`ReplacementCombo` 依赖其中的 `searchable_combo.py`，等它落地再开始 T6。不吸收、不回退、只提交自己的文件。
- 先读经验：`view-template-undo-after-initial-projection`、`readback-hides-missing-view-write`、`theme-repaint-widget-caches`、`codex-rounded-qt-popups-need-translucent-shell`、`qss-local-overlay-forks-theme-state`、`qss-compact-link-button-clips-cjk`、`disabled-icon-color-from-theme-not-palette`。

用例命令：

```bash
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest <文件> -q
```

不跑全量。全量只在合并或发版验收时由一个协调者跑一次。

## T0 改前基线

跑 `tests/ui/test_view_template_*.py` 九个文件和 `tests/ui_kit/test_qss_*.py`、`test_theme_hot_switch.py`，记下已有的红。

用 `scripts/probe_view_template.py` 在两套主题各截一组图，存 `.state/`，作为修前对照。同时加一个计时：20 个模板时从点击到菜单首次画完。

## T1 取点、编码和存储

文件：新建 `ui/view_template_preview.py`、`ui/view_template_preview_store.py`。

- `PreviewCurve(name, points)`、`TemplatePreview(x, curves)`，冻结；点存 `bytes`，可以直接比较和当缓存键。
- `sample_curve(x, y, x_range, y_range, monotonic, limit)`：按 §2.6 的表。先换算到 0–1 再处理，超出纵轴范围的贴边。抽稀用栈，不用递归。
- `usable_curves(template, preview)`：返回能画的主名集合。§2.4 的判断和 §2.5「是否更多」都用它，不写第二份。
- `encode` / `decode`：解码用 `zlib.decompressobj` 限制解压长度，防止异常数据撑大内存。只捕获具体异常。
- `ViewTemplatePreviewStore(settings)`：`get(id)`、`put(id, preview)`、`remove(id)`、`prune(ids)`。`prune` 只碰 `view_template/previews/` 下的键。

用例：新建 `tests/ui/test_view_template_preview.py`

- 多圈回环、尖峰、方波、恒值、单点、空、全无效值、中间断开：取点后每一格误差不超过容差，尖峰保留，断开处不相连。
- 100 万点噪声回环不超过 2000 点；12 条曲线不超过 6000 点。
- 共轴两条曲线的大小比例保留。
- 编码往返一致；截断、改版本、超长、解压超限都返回空，不抛异常。
- 写入失败、只读设置不影响模板库；`prune` 不删别的键。

边界：`tests/test_signal_no_gui_import.py`、`tests/test_broad_except_ratchet.py`、`tests/ui/test_import_boundaries.py`。

## T2 从画布读曲线

文件：新建 `ui/pg_canvas/template_preview.py`；`ui/view_template.py` 加一个从 View 和模板得到「主名 → 勾选键」的函数。

- 输入画布、按顺序的「主名 → `(fid, 带前缀通道名)` 列表」、需要用当前轴范围的主名集合；输出 `TemplatePreview` 和每条曲线的图上颜色。
- 数组取自 `canvas.channel_data`，原生采样走 `renderer._display_arrays`，单调性取 `_channel_is_monotonic`，轴取 `_channel_view_state_lines`，颜色取 `stored_curve_color`，按复合键查。`_display_arrays` 是模块私有函数，在同包内引用。
- 滤波曲线的键按 `view_template._y_keys` 的写法得到，不解析显示文字。
- 共用轴的范围按轴对象归并，用可见曲线的全程数据。
- 画布的横坐标身份与 View 不一致时返回空。比较 `canvas._cursor.x_axis_context` 的 `mode` 和 `identity`：通道横坐标是 `(来源或 None, 通道名)`，时间只比 `mode`（带 WinWert 绑定曲线时 `identity` 不是 `None`）。`mixed`、`physical` 两种不取。不比较 `label`，它只是标题。

用例：新建 `tests/ui/test_view_template_canvas_preview.py`

- 分屏、叠加、共轴、横坐标为通道、两个文件同名通道、隐藏曲线、只显示滤波结果、原生采样各一条。
- 取图前后，`_refresh_visible_data` 调用次数、可见范围、质量状态、包络缓存都不变。
- 放大后再取，横向仍是全程。
- 横坐标改了但没重画，返回空。

边界：`tests/ui/test_pg_canvas_backref_invariants.py`、`test_native_signal_consumers.py`。

## T3 画图控件

文件：新建 `ui/widgets/view_template_thumb.py`，样式写进现有两份 QSS。

- `paint_preview(painter, rect, template, preview, colors, *, missing=())`：曲线、分屏行、色线、虚线、横坐标名称都在这里。菜单委托、`TemplateThumb` 控件都调它。
- 折线每 64 段画一次，相邻段共用端点。虚线整条画，避免每段重新起头。
- 位图缓存最多 256 张，超出按最久未用淘汰；键见 §7。缓存里不放样本数组。
- 图例控件 `TemplateLegend`：实线、虚线两种，自动换行。

用例：新建 `tests/ui/test_view_template_thumb.py`

- 有曲线、无小图、横坐标不符、某条缺失、横坐标没开：像素上能区分曲线、色线和虚线。
- 1、2、3 倍像素比下位图尺寸正确；切主题后换色，取点函数没有再被调用。
- 92×54 分屏 7 条只画 4 行，300×168 画全部。

边界：`tests/ui_kit/test_theme_live_binding.py`、`test_qss_literal_ratchet.py`、`test_qss_palette_ratchet.py`。

## T4 何时取、何时存

文件：`ui/main_window/view_template_coordinator.py`。

- 构造时建 `ViewTemplatePreviewStore`，用与模板库相同的 QSettings。
- `save`：弹框前取一次，写入模板成功后按最终 ID 存。`update`：先记住旧小图，成功后换新，撤销时写回旧的或删掉。
- `refresh` 末尾调 `_fill_preview(state, template, status)`，按 §2.5 最后一条判断。先比通道名，确实会变多才读样本。图正在画、模板库只读、画布不是焦点 View 的，都直接返回。
- 核实手动套用、自动套用、多文件建图、撤销后重画、打开工程这五条路，画完之后都会再走一次 `refresh`。哪条没有，就在那条路画完处补一次 `schedule_refresh`，不加计时轮询。
- 小图不进 `_library()`、`_guard`、`_intent`。

用例：加到 `tests/ui/test_view_template_apply.py`、`test_view_template_auto_apply.py`、`test_view_template_multi_apply.py`

- 旧模板套用后得到小图，此后「撤销」成功，模板的更新时间不变，工程修改标记与没有小图时相同。
- 换一份数据再套用，小图字节不变。先缺一条、后来齐全，小图补上那条。
- 更新后撤销，模板和小图都回到原样。
- 小图写入抛 `OSError`：保存照常成功，有日志，没有提示条。
- 一次套用仍只重画一次。

边界：`tests/ui/test_main_window_state_ownership.py`、`test_time_view_capture_gate.py`、`test_no_lambda_signal_connections.py`、`test_view_switch_reentrancy.py`、`test_multisource_operations.py`。

## T5 模板菜单

文件：`ui/widgets/view_template_popups.py`（`_Popup`、`ViewTemplateMenu`）、`view_template_rail.qss`。

- `QListWidget` 换成 `QListView` + 小模型 + `QStyledItemDelegate`，行高按字体算，不写死 52。「能不能套用」用模型的可用标志，不再用空数据代替。
- `_Popup.popup` 里按 52 px 估高的写法改为问委托要行高，仍保留屏幕边界处理。
- 底部按钮用 `QToolButton`，图标在上文字在下。图标走 `ui_kit/icons.py`，需要新图标时两套主题都能换色。
- 摘要文字从 `view_template.summary` 拆出「设置」部分，管理窗口也用它。

用例：改 `tests/ui/test_view_template_popups.py`。保留键盘、输入法组字、单次触发、空来源这几条；新增 5 个和 6 个模板时搜索框的有无、无匹配、缺 N 个、当前模板标记、长名称、小工作区。

边界：`tests/ui_kit/test_qss_scope.py`、`test_qss_subcontrol_coverage.py`、`test_qss_border_shorthand.py`、`test_qss_selector_liveness.py`、`tests/ui/test_menu_button_contract.py`。T6–T9 同样跑这几条，不再重复列。

## T6 两个状态弹出框

文件：`view_template_popups.py`（`ViewTemplateStatusPopup`）、`view_template.py`。

- `compare` 生成通道差异时一并填 `removed`、`added`；`summary`、`expected`、`actual` 不改。纵轴差异改为带通道名和 4 位有效数字，**判断是否相同的逻辑不动**。
- 弹出框改成普通布局加滚动区，不再用列表选中行来决定显示哪个替代下拉框。每个缺项一个 `ReplacementCombo`，发出的信号不变。
- 「现在」由协调者在打开时取好传入；弹出框不碰画布。
- 删掉 `popup()` 里按像素裁两边文字的那段。

用例：`test_view_template_projection.py` 加两个新字段和纵轴文字；`test_view_template_popups.py` 覆盖只有不同、只有缺项、两者都有、5 个缺项、横坐标缺失、30 个通道、图还没画。原有「窄弹出框两边都看得见」那条改为检查通道名完整可见。

## T7 保存框

文件：`ui/widgets/view_template_dialogs.py`。

- 接收协调者取好的小图。勾选变化只重画预览，不重新取点。
- 输入框获得初始焦点；重名时只改按钮和说明。

用例：保留覆盖同名、多文件固定横坐标、重新匹配警告、长名称四条；新增关掉横坐标后预览变色线，窗口在 1280×720 内完整。

## T8 管理窗口

文件：`ui/widgets/view_template_manager.py`、`dialogs/view_template.qss`。

现在 1509 行。先重排再删旧代码，结束时应明显变短，不新增第二个管理窗口文件。

- 草稿改为「模板 + 小图」。`save_requested` 增加第三个参数：小图有变化的模板。协调者先提交模板库，成功后再写小图和 `prune`。
- 复制带小图；导入没有小图；撤销删除时连小图一起恢复。
- 重命名改成输入框。校验沿用重命名对话框里的规则，去掉对话框。
- 通道列表去掉多选列；移除后的撤销沿用现有提示条。
- 开关用 `PillSwitch`，录入失败时退回原状态并说明原因，行为不变。
- 删掉不再使用的 `viewTemplateHtml*` 选择器，同步 `test_qss_scope.py`、`test_qss_duplicate_selectors.py`、`test_control_style.py`、`test_control_height_scale.py`、`test_combo_corner_radius.py`、`_qss_parse.py` 和 `scripts/probe_ui_chrome.py` 里的引用。动之前先看 `test_qss_scope.py` 有没有别人的在途改动。

用例：`tests/ui/test_view_template_manager.py`

- 只为旧版式存在的断言（标题区、胶囊、固定列宽、复选框对齐）随版式删除或改写，提交说明里逐条列出。
- 草稿隔离、未记录项录入、别名、导入冲突、危险确认、默认按钮、小工作区这些行为用例保留原判据。
- 新增：不保存就关闭，小图不变；导出内容不含小图；改名为空或重名不能保存；760×540、720×420、1280×720 工作区不截断。

## T9 多文件窗口

文件：`ui/widgets/view_template_multi.py`。

- 顶部加小图和摘要。缺项展开在文件行下面，用 T6 的同一个缺项行控件。
- 每次勾选会重建列表，重建后保留滚动位置和键盘焦点。

用例：`test_view_template_multi_apply.py` 里两条窗口用例按新结构改，建图和撤销的用例不动；新增 1 个和 20 个文件、同一文件缺 3 个、没匹配、已存在。

## T10 说明和选测路由

- `help/TraceLab-使用说明.html` 与 `time-domain-guide.html` 里的模板部分更新；`tests/test_help_content.py`。
- 按 `/update-hints` 核对 `ui/hints.py`、`ui/quickref.py`，等别人的改动落地后只加自己的行；`tests/ui/test_quickref.py`。
- `scripts/test_gate_routes.json` 的 `view_template` 组加入四个新文件和三份新用例；`tests/test_test_gate_selection.py`。
- 功能规格 §5.2–§5.5 顶部各加一行，指向新规格。
- 实施中有非显然的问题，写 `docs/lessons-learned/`。

## T11 验收

扩充 `scripts/probe_view_template.py`，合成数据，两套主题各跑一次，输出截图和 JSON：

- 面板：菜单（1、6、20 个）、有不同、缺 1 个、缺 5 个、都有、保存框、重名、管理窗口（正常、小工作区）、多文件。
- 状态：有小图、色线、切主题后。
- 数字：§7 的取点、菜单打开时间、重画次数，与 T0 比较。

截图由实施者逐张看并对照原型 A 列，不交给用户当核对清单。再用本机样本跑一次，确认真实录制的小图能认出来；样本和截图不入库。

规格 §10 十条逐条写结果和依据。然后跑选测：

```bash
.venv/bin/python scripts/select_test_gate.py --from-diff
```

工作区里有别人的改动时，用 `--files` 只列自己的文件。

Windows 打包版没跑就写「未验收」。

## 3. 回退

小图在单独的键里，面板只读模板库。退回旧代码后模板照常使用，小图键留着无害。模板格式和工程格式都没变，不需要迁移。

## 4. 风险

| 风险 | 处理 |
|---|---|
| 自动补取让「撤销」失效或把工程标成已修改 | 小图不进模板库；T4 有专门用例 |
| 图还没重画就取，存下旧形状 | 核对画布横坐标身份；T2、T4 用例 |
| 小图让菜单变慢 | 分段画、缓存、只画可见行；T11 量时间 |
| 管理窗口重排时丢了现有保护 | 行为用例的判据不改，只改版式断言 |
| 与别的会话同时改样式和下拉框 | T6 等 `searchable_combo.py` 落地；QSS 只动模板两份 |
