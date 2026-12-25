# UltraView 文字丢失、添加抖动与预览不更新修复计划

2026-12-25 · 基线 `d0127c4c` · [界面 demo](../ui-prototypes/2026-12-25-ultraview-refined-ui.html)

**状态：46 项完成，1 项由后续界面规格取代，Windows 未验证。** 详见[验收记录](../verify/2026-12-25-ultraview-refined-ui.md)。 本计划只管 bug。图标重画、面板和格式条改版见[界面规格](../specs/2026-12-25-ultraview-refined-ui-spec.md)和[界面计划](2026-12-25-ultraview-refined-ui-plan.md)。

下表记录改动前的复现结果，数字来自本机 offscreen 运行。

| 任务 | 现象 | 根因 | 主要文件 |
|---|---|---|---|
| 1 | 输入文字后单击画布，提示“找不到要修改的对象”，文字没了 | 编辑时鼠标一动，未提交的文字框被当成“丢了松键”而取消 | `pointer_router.py`、`board_pointer.py`、`free_grid_author_controller.py` |
| 2 | 新加的卡片先宽后窄，跳一下 | 没有预览图时按默认比例放，图到后再改尺寸 | `ultraview_workspace_controller.py` |
| 3 | 添加和拖入时卡顿 | 找空位时逐格遍历约 6 万个位置 | `ultraview_core/board_ops.py` |
| 4 | 改完源 View 马上切走，卡片停在“已过期” | 离开时画质还没收敛，截图被放弃且不补 | `ultraview_capture_coordinator.py`、`ultraview_capture_facts.py` |
| 5 | 从库里添加的 View 一直没有图 | 这条路径从不申请截图 | `ultraview_workspace_controller.py`、`ultraview_coordinator.py` |
| 6 | 改动源 View 时角标闪一下“已过期” | 截新图之前先发布了过期状态 | `ultraview_capture_coordinator.py` |
| 7 | 高分屏上左侧图标发虚 | 主题图标引擎把倍率算了两次 | `ui_kit/themed_icon.py` |
| 8 | 真机验收与文档 | — | — |
| 9 | 石墨主题下，画布上的文字、线条几乎看不见 | 作者对象始终按浅色主题取色 | `page.py`、`free_grid_board.py`、`compositor.py` |

**执行顺序：1 → 7 → 9 → 2 → 3 → 4 → 5 → 6 → 8。** 每项单独提交。

- 任务 1 会丢用户输入，所以最先做。
- 4–6 都涉及预览截图和更新，依次做。任务 4 单独提交时，兜不住的画面仍保留旧图并显示“已过期”；接进补图队列放在任务 5。
- 任务 8 的 Mac 部分在 6 之后做，做完再开始界面改版。Windows 部分和界面计划 T10 一起跑。

运行方式：

```bash
TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_ultraview_author_text_slice.py
```

## 1. 输入的文字不能丢

**经过。** 松开鼠标后，文字框还是一个未提交的草稿，编辑器同时打开。`pointer_router._pointer_gesture_open()`（:38）只看草稿在不在，就认定手势没结束；`_lost_release_event()`（:84）把“没有按键的鼠标移动”判为丢了松键。于是编辑时鼠标在画布上移动一下，草稿就被取消。之后单击画布提交，`_on_text_committed()`（`board_pointer.py:768`）找不到草稿，转而去更新一个从未建过的对象，于是报错。便签走 `_on_sticky_text_committed()`（`free_grid_author_controller.py:562`），问题相同。

这个保护是 `b2d21c5f`（2026-11-13）加的，原意是处理拖画途中丢失松键，要保留。

| 操作 | 现在 | 内存补丁后 |
|---|---|---|
| 文字：不动鼠标，单击空白 | 已保存 | 已保存 |
| 文字：移动鼠标，单击空白 | **丢失并报错** | 已保存 |
| 便签：不动鼠标，单击空白 | 已保存 | 已保存 |
| 便签：移动鼠标，单击空白 | **丢失并报错** | 已保存 |

- [x] 先写失败用例：文字和便签各测“编辑中无按键移动后单击空白”“编辑中按右键后单击空白”。断言对象数为 1、文字一致、没有警告。
- [x] `_pointer_gesture_open()` 在 `interaction.is_editor_active()` 为真时返回 False。编辑器打开就说明松键已收到。
- [x] **同时冻结文字框。** 只改上一条会引出新问题：编辑时的鼠标移动仍会更新草稿，实测 6.0×1.0 的框被拉成 8.0×6.0。进入编辑后，MouseMove 不再更新文字草稿，提交时用打开编辑器那一刻的框。用例断言移动前后框尺寸一致。
- [x] 加兜底：提交时草稿不在、对象也不存在，就用编辑器打开时记下的框和格式新建对象，不能丢掉文字。这条分支记一条 `logger.warning`，方便发现还有别的取消路径。
- [x] 保留 `test_ultraview_viewport_router.py` 里丢失松键的用例，确认拖画图形、连接线、画笔途中丢失松键仍会取消。
- [x] 补一条撤销用例：新建文字后撤销一次，对象消失；再重做，文字和框都恢复。
- [x] 写一条 `docs/lessons-learned` 并登记 `INDEX.md`：判断手势是否结束要看按键，不能只看草稿是否还在。

Owner 用例：`test_ultraview_author_text_slice.py`、`test_ultraview_sticky_slice.py`、`test_ultraview_viewport_router.py`。

## 2. 新卡片一次放对尺寸

**经过。** `_apply_add_ref()`（`ultraview_workspace_controller.py:275`）拿不到预览尺寸时，用默认跨度放卡并登记待调整。图到后 `_apply_one_pending_auto_aspect()`（:1303）再改矩形。实测卡片先是 316×177，随后变成约 155×177，左上角不动，宽度少一半。已有预览时没有这个问题，只变一帧，其他卡片也不动。

- [x] 先写失败用例：添加一个没有预览的 View，记录卡片每次重绘的矩形，从出现到图到位只允许一种尺寸。
- [x] 没有预览时，用该分区画布当前的逻辑尺寸算比例；分区画布还没显示过，就用主窗口图区的尺寸。取尺寸走分区画布的公开方法，不读私有字段。
- [x] 图到后，若比例换算出的跨度差不超过 1 格，保留矩形，图在卡片内居中；超过才调整。
- [x] 确需调整时保持卡片中心不动，并且和图在同一帧出现。
- [ ] 占位期间卡片内显示与图区同底色的空图框，图到位后直接替换，不改标题行和底部信息行的高度。 **已由界面规格 §3.1 取代。** 原实现 `b52bee02` 用图区底色。新版占位区透明，沿用卡片底色。石墨卡片底为 `#2D2E31`，图区为 `#202124`，标题和页脚高度在换图时保持不变。
- [x] 复核 `history` 合并：添加后只产生一步撤销。

校正以网格为单位。跨度相差奇数格时，中心向较小坐标取整，误差不超过半格。

Owner 用例：`test_ultraview_free_grid.py`、`test_ultraview_placement_history.py`。

## 3. 找空位不再阻塞界面

**经过。** `resolve_free_grid_insert_rect()`（`board_ops.py:809`）对每个候选位置逐一检查全部卡片。添加一次占主线程约 80–115 ms，其中这一个函数约占 85%。拖入时 `_insertion_rect_at()`（`free_grid_board.py:1100`）每次移动都调用它，所以拖动也顿。

已写好一版 numpy 掩码算法并做过对比：60 组随机布局结果完全一致，平均 24.7 ms 降到 0.05 ms，旧算法最慢一次 73.9 ms。

- [x] 原计划用占用掩码加积分图。因核心模块禁止依赖 NumPy，最终用逐行位掩码求可用位置，距离和并列时的取舍规则（距离、行、列）保持不变。函数签名和返回值不变。
- [x] 旧实现移到测试里作参照，随机布局对比 200 组，包括空面板、排满、边界、非整数锚点。
- [x] 加一条宽松的上限用例（40 张卡片，单次低于 10 ms），防止退回逐格遍历。
- [x] 确认 `ultraview_core` 仍不依赖 GUI。

Owner 用例：`tests/ui/test_ultraview_free_grid.py`、`tests/ui/test_ultraview_placement_history.py`、`tests/test_ultraview_grid_geometry.py`。

## 4. 离开源 View 时留住最新一帧

**经过。** 切换 View 时会给离开的画布截图。`is_stable` 要求画质已收敛，而改动后约 150 ms 内抗锯齿还没做完，于是跳过截图。画布随即换成别的 View，这一帧再也补不回来。

| 改动后多久切走 | 现在 | 内存补丁后 |
|---|---|---|
| 0 ms | 一直“已过期” | 最新 |
| 100 ms | 一直“已过期” | 最新 |
| 200 / 300 / 400 ms | 最新 | 未受影响 |

实测这时数据刷新已完成（`_refresh_pending` 为假），等的只是抗锯齿。补丁只在离开时放行这种情况，截图耗时 10–15 ms。

- [x] 在 `PresentationCaptureFacts` 里把 `quality_settled` 拆成两项：内容已就绪、画质已收敛。空闲截图仍要求两项都满足。
- [x] 离开截图只要求内容就绪。内容还没就绪时，先用 `_flush_pending_export_refresh()` 对应的公开入口刷完，再判断一次。
- [x] 沿用 `capture-skip-severity-follows-recovery-path.md` 的约束：内容没就绪的画面不截、不覆盖旧图。刷新后仍不就绪，就保留旧图并显示“已过期”。
- [x] 抗锯齿按 ink 预算决定，付不起时直接截未抗锯齿的图。不改 `_INK_AA_ON` 等标定值，也不改 150 ms 静默窗。
- [x] 未收敛的截图标记为临时，下次源 View 显示并收敛后换成清晰版，状态不变，不闪角标。
- [x] `test_ultraview_capture.py:689 test_leaving_unstable_canvas_keeps_preview_and_logs_debug` 钉的是现行为。拆成两条：内容没就绪仍保留旧图；只差画质则发布新图。
- [x] 用重数据（ink 超预算）测一次切换耗时，离开截图增加的时间不超过 30 ms；超过就让这类画布离开时不截图，由任务 5 的补图队列处理。
- [x] 更新上述 lesson 的 Rule，说明两种“不稳定”的区别。

前一轮 Cocoa 重数据测量中，直接截图耗时中位数为 34.665 ms，超过 30 ms。超预算时改由补图队列处理，离开阶段中位数为 2.311 ms，7 次均补图成功。

Owner 用例：`test_ultraview_capture.py`、`test_ultraview_capture_facts.py`、`test_frf_overlay_ultraview.py`。

## 5. 添加后自动补图

**经过。** 只有从源标签页添加（`add_from_source_tab()`）才申请截图。从库里单击或拖入都不会。重新打开项目后，没显示过的 View 加进来一直是空卡，只能逐个更新。

- [x] `_on_add_ref()` 和 `_on_free_grid_insert()` 放好卡片后，如果没有可用预览，就排进现有的更新队列（`sync_preview()`）。不另建队列。
- [x] 任务 4 离开时没能截图的 View，也排进同一队列。
- [x] 卡片显示“正在更新”，队列失败才显示原因。自动补图失败不弹提示，只有用户点更新才弹。
- [x] 一次添加多张时逐个处理，去重沿用现有逻辑。用户正在主窗口拖动、编辑或计算时等空闲再继续。
- [x] **不触发任何计算。** 没有结果的分析 View 显示“暂无结果”，不进队列。
- [x] 补图需要把主窗口切到对应 View。队列开始前记下当前分区和 View，全部完成后切回；中途用户自己切换过就不再切回。目前 `_pump_sync_work()`（`ultraview_coordinator.py:886`）只把 UltraView 提到前面，不切回。这条对手动更新同样生效。
- [x] 切换期间不写入 View 状态。跑 `test_time_view_capture_gate.py` 和 `test_analysis_view_capture_gate.py` 确认。
- [x] 用例：重开项目后从库里加 3 个没显示过的 View，全部变为最新，主窗口回到原来的 View；分析 View 没有结果时计算次数为 0。

本轮评审修复任务 2 将替换、重新绑定、从未放置放回和切换模板补位接入同一队列。自动补图期间点击“更新”按手动请求报告失败。

Owner 用例：`test_ultraview_capture.py`、`test_ultraview_page.py`、`test_section_page_transition.py`。

## 6. 角标不闪

**经过。** `_on_idle_capture_timeout()`（`ultraview_capture_coordinator.py:2677`）先 `_push_preview()` 发布“已过期”，再申请截图。实测 146 ms 显示过期，179 ms 变回最新。

- [x] 源画布可见且能截图时，先截图，成功就直接发布最新状态。截图失败或被推迟，才发布过期。
- [x] 用例记录状态序列：一次可立即截图的改动只出现“最新 → 最新”；源 View 不可见时仍如实显示“已过期”。

Owner 用例：`test_ultraview_capture.py`。

## 7. 高分屏图标清晰

**经过。** `_ThemedIconEngine.pixmap()`（`themed_icon.py:51`）收到的已经是物理像素，又交给内层 `QIcon.pixmap()`，后者再乘一次倍率。2 倍屏上 24 px 图标应取 48 px 位图，实际取到 56 px 再缩放，笔画因此发虚。应用在 `qt_app_support.py:94` 开了高分屏位图，所以会走到这里。1 倍屏正常。

- [x] 引擎按请求的物理尺寸返回位图，并设对 `devicePixelRatio`。优先在 `pixmap()` 里调用内层引擎的 `paint()`，避免二次换算。
- [x] 用例在子进程里开高分屏标志，测 1×、1.25×、1.5×、2×，断言主题图标和原图标的物理尺寸一致、中心一列像素一致。
- [x] 该引擎被全应用使用。抽查主工具栏、参数栏、标签栏，两套主题各截一张对比。
- [x] 图标形状和线宽不在这里改。

Owner 用例：`tests/ui_kit/test_icon_cache.py`、`tests/ui_kit/test_themed_icon_sites.py`、`tests/ui/test_theme_refresh.py`。

## 8. 真机验收与文档

- [x] 用脚本在 Mac 真机跑：输入文字后移动并单击；重开项目后从库里加 3 张；改动后立刻切走。逐帧记录卡片矩形和状态，和改前同批对比。不交人工清单。
- [ ] Windows 安装包在 100%、125%、150% 缩放各跑同一脚本，和界面计划 T10 一起做。没跑之前，结论写“Windows 未验证”。 **Windows 未验证。** 本轮未运行新 Full / Lite 冻结包。
- [x] 自动补图是用户能感知的新行为，用 `/update-hints` 同步提示和操作速查，并更新 `help/ultraview-guide.html`。
- [x] 边界护栏：`test_import_boundaries.py`、`test_no_lambda_signal_connections.py`、`test_broad_except_ratchet.py`、`test_python_color_literal_ratchet.py`、`test_main_window_state_ownership.py`。不跑全量。

## 9. 石墨主题下看得见文字

**经过。** `page.py:4274` 调用 `set_author_objects()` 时没有传主题，`free_grid_author_controller.py:164` 的 `_author_theme` 于是一直是 `light`。导出端 `compositor.py` 调用 `draw_author_objects()` 时也没传。石墨色表 `_INK_DARK` 已经写好，但没有用上。

按产品的颜色函数计算，在石墨画布 `#202124` 上的对比度：

| 颜色 | 现在（浅色表） | 石墨色表 |
|---|---|---|
| 墨色（默认） | **1.17** | 14.11 |
| 紫 | 2.77 | 5.46 |
| 红 | 3.16 | 5.58 |
| 蓝 | 3.34 | 5.87 |

已确认石墨主题下页面取到的仍是 `light`。还没有真机截图。

- [x] 先写失败用例：石墨主题下创建默认文字，屏幕和导出的文字与底色对比度不低于 4.5。
- [x] 主题名称从一处取得，传给屏幕绘制、文字编辑框、便签编辑框、拖画预览和导出。
- [x] 主题热切换后立即重绘。用例从浅色切到石墨再切回，不重建对象，不标记“已修改”。
- [x] 便签先保持现在的浅色纸和深色字，不启用 `_STICKY_DARK`。便签的最终颜色由界面规格 §9.1 决定。
- [x] 带底色的文字和形状一起核对：底色与文字要取同一套主题，避免浅底配浅字。

现已按界面规格 §9.1 实施。石墨主题下非黑色纸的各通道乘 0.88，深色字不变。黑色纸使用白字。

Owner 用例：`test_ultraview_author_render.py`、`test_ultraview_author_export.py`、`test_ultraview_author_style.py`、`test_theme_refresh.py`。

## 不做

- 不让 UltraView 直接渲染源 View 的实时画布。它只显示预览图，这是现有边界。
- 不改项目文件格式。
- 不放宽丢失松键的保护，也不缩短画质收敛的等待时间。

## 已定

**任务 5：自动补图时，主窗口会短暂切到对应 View，再切回来。** 用户 2026-12-25 同意按建议执行，接受这个短暂切换。
