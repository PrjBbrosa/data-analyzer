# UltraView 界面精细化实施计划

2026-12-25 · 基线 `d0127c4c`（v8.7.1） · **T0–T9 已实施，T10 尚缺 Windows 验收** · [验收记录](../verify/2026-12-25-ultraview-refined-ui.md) · [规格](../specs/2026-12-25-ultraview-refined-ui-spec.md) · [demo](../ui-prototypes/2026-12-25-ultraview-refined-ui.html)

先修 bug，再改界面。每个任务单独提交，提交后产品都能正常使用，不留半套新界面。

用户 2026-12-25 确认版本已经稳定，[稳定化计划](2026-12-22-stability-consolidation-plan.md)的冻结规则不再限制本计划。

## 1. 顺序

两份计划按四批做，一批接一批，不并行：

| 批次 | 内容 | 做完能看到什么 |
|---|---|---|
| 一 | bug 1、7、9 | 文字不再丢，图标清晰，石墨下看得见文字 |
| 二 | bug 2、3、4、5、6，再做 8 的 Mac 部分 | 添加不跳不卡，预览自动更新 |
| 三 | T0–T4 | 画布和卡片换成新外观，**停下来给用户看效果** |
| 四 | T5–T10，连同 bug 8 的 Windows 部分 | 面板、格式条和全部验收 |

第二批放在界面之前，因为它和 T4 都改 `ultraview_workspace_controller.py`，先修完再取 T0 基线，对比才干净。下表是每个任务的最低前置条件。

| 任务 | 内容 | 前置 |
|---|---|---|
| 前置 | [bug 计划](2026-12-25-ultraview-text-loss-and-view-link-plan.md)任务 1（文字丢失）、7（图标发虚）、9（石墨下文字看不见） | — |
| T0 | 基线数据和真机截图脚本 | 前置 |
| T1 | 颜色与尺寸收敛 | T0 |
| T2 | 图标重画 | T1 |
| T3 | 画布和导出底 | T1 |
| T4 | 卡片 | T2、T3，bug 任务 2、6 |
| T5 | 左侧栏、布局和筛选面板 | T2 |
| T6 | 创作面板 | T5 |
| T7 | 格式条与滑块 | T4、T6 |
| T8 | View 库、未放置、Board、四角、小地图、提示 | T4、T5 |
| T9 | 拖动对齐线 | T4 |
| T10 | 验收、帮助和收尾 | 全部 |

- 多个任务都改 `page.py` 和 `author_chrome.py`，按顺序做，不并行。

下文路径省略前缀：`uv/` 指 `mf4_analyzer/ui/chart_stack/ultraview/`，`kit/` 指 `mf4_analyzer/ui_kit/`。测试没写目录的都在 `tests/ui/`。

### 每个任务都要跑的护栏

```bash
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_ultraview_structure.py tests/ui/test_import_boundaries.py tests/ui/test_no_lambda_signal_connections.py tests/ui/test_python_color_literal_ratchet.py tests/ui/test_menu_button_contract.py tests/test_broad_except_ratchet.py
```

改 QSS 或主题时再加：

```bash
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui_kit/test_qss_border_shorthand.py tests/ui_kit/test_qss_subcontrol_coverage.py tests/ui_kit/test_qss_literal_ratchet.py tests/ui_kit/test_qss_selector_liveness.py tests/ui_kit/test_theme_contrast.py tests/ui_kit/test_theme_hot_switch.py
```

现有用例里有不少钉着旧尺寸和旧颜色。改它们时，把期望值改成规格里的新值，不能删掉断言或放宽范围。

## 2. 任务

### T0　基线

- [x] 准备一个合成 Board：20 张卡片，含五种分析类型、过期和无结果状态，16 色便签，所有形状、连接线和笔画。不含用户数据。
- [x] 准备旧项目样本：用当前版本保存，含非常用线宽、旧颜色名称、画笔预设和锁定卡片。
- [x] 写 `scripts/probe_ultraview_refined_ui.py`：在 Mac 真机打开该 Board，两套主题下逐个打开面板并截图，输出尺寸、颜色和平移、缩放耗时。先 `import qtawesome`，避免首次加载影响计时。
- [x] 改前跑一次并保存结果。故意改错一个颜色和一个尺寸，确认脚本能报出。

Owner 用例：`test_ultraview_probes.py`。现有 `tools/verify_ultraview_visuals.py` 继续用于布局检查。

### T1　颜色与尺寸收敛

文件：`kit/themes/ultraview.py`、`kit/themes/graphite.py`、`kit/ultraview_style.py`、`uv/author_style.py`、`uv/floating_layout.py`、三个 `qss/ultraview/*.qss`。

- [x] 按规格 §3.1 更新两套主题，五种蓝并为一个强调色。
- [x] 按 §3.2 更新尺寸，只写在 `floating_layout.py` 和主题里。
- [x] 按 §9.1、§9.2 更新便签、线条和填充颜色。荧光笔单独取旧 RGB。
- [x] 用例：16 种便签、8 种线条、7 种填充在两套主题下的对比度；旧颜色名称仍能取到颜色；荧光笔颜色不变。

Owner 用例：`tests/ui_kit/test_ultraview_style.py`、`test_ultraview_author_style.py`、`test_ultraview_author_render.py`、`test_ultraview_floating_layout.py`。

### T2　图标

文件：`kit/icons.py`、`uv/chrome_islands.py`、`uv/card_widgets.py`、`uv/author_chrome.py`。

- [x] 按 demo 的路径重画 `ultraview_*` 图标，形状数据集中放一处，用 `QPainterPath` 绘制。
- [x] 换掉 UltraView 内的 `fa5s.*`，加一条用例防止再引入。
- [x] 用例：16、20 px 在 1×、1.5×、2× 下的墨迹范围、居中和不裁边；禁用、悬停、选中三态的颜色。

Owner 用例：`test_ultraview_icons.py`、`tests/ui_kit/test_icon_cache.py`、`tests/ui_kit/test_themed_icon_sites.py`。

### T3　画布和导出底

文件：`uv/canvas_host.py`、`uv/compositor.py`。

- [x] 去掉渐变、光晕、地平线和粗网格，两侧共用一个点阵定义。
- [x] 点阵随缩放和平移移动，图块按缩放档位缓存。
- [x] 用例：缩放 30%、100%、200% 的点距；平移时不重建图块；导出底色与屏幕一致。
- [x] 真机计时：平移和缩放中位数不超过改前的 1.1 倍。超过就把点阵改为只在停止缩放后更新间距。

Owner 用例：`test_ultraview_chrome.py`、`test_ultraview_export.py`、`test_ultraview_viewport.py`。

### T4　卡片

文件：`ultraview_core/grid_geometry.py`、`uv/layouts.py`、`uv/card_widgets.py`、`uv/card_fit.py`、`uv/compositor.py`、`uv/board_aux_widgets.py`、`mf4_analyzer/ui/main_window/ultraview_workspace_controller.py`。

- [x] 先单独提交一步：`layouts.py` 改为引用 `grid_geometry.py` 的卡片常量，数值不变，只剩一处定义。
- [x] 页脚高度改为 0，图边距改为 6。比例换算、智能排版、模板、导出和缩略布局都从同一常量取值。
- [x] 标题行按规格 §4.2 重排，横轴范围移到悬停提示，来源接在摘要处。
- [x] 各状态按表格实现。卡片底改为不透明。
- [x] 旧 Board 的卡片矩形不变，用 T0 的旧样本验证打开再保存后内容一致，且不标记“已修改”。
- [x] 用例：每种状态的标题行内容；悬停操作出现时卡片尺寸不变；屏幕与导出的标题高度和图片区域一致。

Owner 用例：`test_ultraview_card_fit.py`、`test_ultraview_card_actions.py`、`test_ultraview_layouts.py`、`test_ultraview_smart_layout_integration.py`、`test_ultraview_export.py`、`test_ultraview_free_grid.py`、`test_ultraview_compatibility.py`、`test_ultraview_project_session.py`、`tests/test_ultraview_grid_geometry.py`、`tests/test_ultraview_smart_layout.py`。

### T5　左侧栏、布局和筛选

文件：`uv/tool_rail.py`、`uv/chrome_popovers.py`、`uv/compare_rail.py`、`uv/smart_layout_settings.py`、`uv/board_context_controller.py`、`uv/page.py`。

- [x] 左栏按 §5.1 排序，去掉单独的自由网格按钮。选中、面板打开、筛选生效三种状态分开。
- [x] 布局面板加入“自由摆放 / 模板”和智能排版设置，沿用现有设置键和确认流程。
- [x] 筛选面板加数量，保留按坐标轴筛选和一致性警告。
- [x] 用例：从面板切换自由摆放和模板，包括取消确认时恢复原状态；指针单击不弹菜单；同一时间只有一个蓝底。
- [x] 更新 `tools/verify_ultraview_visuals.py` 中对自由网格按钮的引用。

Owner 用例：`test_ultraview_chrome.py`、`test_ultraview_author_chrome.py`、`test_ultraview_mode_integration.py`、`test_ultraview_visible_actions.py`、`test_ultraview_page.py`、`test_ultraview_smart_layout_integration.py`、`tests/test_verify_ultraview_visuals.py`。

### T6　创作面板

文件：`uv/author_chrome.py`、`uv/author_ui_controller.py`、`uv/author_tools.py`。

- [x] 便签改为 8 列 2 行加“连续放置”。形状 3 列，连接线 4 种，补上无箭头折线。
- [x] 画笔改为单一粗细和颜色加预览。从旧预设读取初值，不删旧键。
- [x] 恢复套索：先补选中卡片和对象、Esc 取消、不标记已修改的用例。不通过就保持隐藏，并在本计划记录原因。
- [x] 用例：无箭头折线的创建、撤销、保存、重开和导出；没有旧设置、设置损坏、设置正常三种情况下的画笔初值。

Owner 用例：`test_ultraview_author_chrome.py`、`test_ultraview_sticky_slice.py`、`test_ultraview_author_shape_slice.py`、`test_ultraview_author_connector_slice.py`、`test_ultraview_author_draw_slice.py`、`test_ultraview_author_tools.py`、`test_ultraview_context_author_ui.py`。

### T7　格式条与滑块

文件：`uv/author_selection.py`、`uv/author_chrome.py`、`uv/author_ui_controller.py`、`uv/floating_layout.py`、`uv/page.py`。

- [x] 先做滑块预览和合并撤销：拖动时用几何层的临时显示，松手写一次。Esc 恢复。
- [x] 线宽从固定选项改为范围校验，非常用值如实显示。
- [x] 按 §6 重排各类对象的内容。形状接上已有的文字样式字段。
- [x] 选中卡片时显示格式条，同时隐藏该卡片标题行里的操作。
- [x] 位置：上方优先，其次下方，最后贴边。下拉不遮住对象。
- [x] 用例：每类对象的控件清单；窄窗口下所有功能都能从“更多”找到；多选混合值不改动就不写入；拖一次滑块只有一步撤销；打开线宽为 7 的旧对象不改值。

修改 `test_card_selection_does_not_show_author_property_toolbar` 的约定，改为“显示卡片格式条，且没有第二套操作”。

Owner 用例：`test_ultraview_selection_toolbar_contract.py`、`test_ultraview_author_multiselect.py`、`test_ultraview_author_state.py`、`test_ultraview_card_actions.py`、`test_ultraview_chrome.py`、`test_ultraview_floating_layout.py`、`test_ultraview_gesture_preview.py`、`test_ultraview_board_history.py`。

### T8　其余面板

文件：`uv/library_widgets.py`、`uv/chrome_popovers.py`、`uv/chrome_islands.py`、`uv/board_aux_widgets.py`、`uv/page.py`。

- [x] View 库改为 296 宽，加缩略图。只从预览存储读取，按行高缓存缩小图；用例断言打开面板时截图和计算次数为 0。
- [x] 未放置、Board 列表、显示、导出按 §5.3 改版。
- [x] 右下改为小地图开关，左下改为帮助和当前提示，横轴警告优先显示。
- [x] 小地图着色，支持拖动视口框。
- [x] 提示移到顶部居中，可撤销的操作带“撤销”。
- [x] 用例：100 个 View 时库面板打开时间不超过改前的 1.1 倍；警告在两处都能看到；提示里的撤销只撤销对应那一步，之后又有新操作时按钮失效。

Owner 用例：`test_ultraview_chrome.py`、`test_ultraview_floating_chrome_controller.py`、`test_ultraview_feedback.py`、`test_ultraview_feedback_pipeline.py`、`test_ultraview_preview_store.py`、`test_ultraview_page.py`、`test_ultraview_page_projection.py`。

### T9　对齐线

文件：`uv/free_grid_board.py`、`uv/author_layer.py`。

- [x] 拖动和缩放卡片时计算左右边、上下边和中线，最多显示横竖各一条最近的线。
- [x] 只显示，不改变落点。松手、Esc、失去焦点时清除。
- [x] 用例：同一次拖动有无对齐线，落点完全一致；40 张卡片时单次计算低于 1 ms。

Owner 用例：`test_ultraview_gesture_preview.py`、`test_ultraview_free_grid.py`、`test_ultraview_author_layer.py`。

### T10　验收与收尾

- [x] 跑 T0 的脚本，两套主题与改前、demo 对比，逐条填写规格 §10 的 A1–A9。
- [x] 跑全部 `test_ultraview_*.py`。这是跨文件的界面改动，但不需要全量；全量留给发版。
- [ ] Windows 100%、125%、150% 缩放跑同一脚本，并一起跑 bug 计划任务 8 的脚本。没跑就写“Windows 未验证”。
- [x] 用 `/update-hints` 同步 `ui/hints.py` 和 `ui/quickref.py`，更新 `help/ultraview-guide.html`，重拍其中的截图。
- [x] `scripts/test_gate_routes.json` 补上 UltraView 界面文件的路由，跑 `tests/test_test_gate_selection.py`。
- [x] 更新说明写明三点：自由网格开关移入布局面板；便签和线条颜色变柔和；画笔改为单一粗细和颜色。版本号先问用户。

Owner 用例：`test_hints.py`、`test_quickref.py`、`tests/test_help_content.py`、`tests/test_test_gate_selection.py`。

## 3. 风险

| 风险 | 处理 |
|---|---|
| 去掉页脚后，比例换算、智能排版、模板和导出不一致 | T4 先把常量并为一处，再改数值 |
| 用户找不到自由网格开关 | 布局面板第一项就是它，滚动提示和操作速查同步写明 |
| 旧 Board 颜色变化不被接受 | 便签和线条颜色在 T1 单独提交，可以单独退回 |
| 点阵随缩放重绘拖慢操作 | T3 有计时门槛和退路 |
| 格式条遮住对象或互相重叠 | T7 用几何用例覆盖四角、窄窗口和大对象 |

## 4. 执行记录

用户确认保留 v8.7.1，先不发版。各阶段用例、Mac 实窗对照和 Windows 验收缺口见[验收记录](../verify/2026-12-25-ultraview-refined-ui.md)。
