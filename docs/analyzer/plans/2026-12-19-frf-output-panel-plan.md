# FRF 精简顶栏与「全部输出」面板实施计划

2026-12-19 · 已实施 · 2026-12-20 定向验收 · TraceLab v8.6.5 · 基线 `e7187d82` · [交互规格与 A1–A7](../specs/2026-12-19-frf-output-panel-spec.md)

**交付目标**　所有宽度都只显示共享输入、结果状态和一个「全部输出」按钮。逐项操作在单层面板内完成，保留点曲线选中。先替换交互，再验证静态图片和帮助。验收范围和未验证项见文末。

## 评审结论与执行约束

- **P1 · 图片坐标**　原 S5 把标题放到底部，T4 则保留了原位标题。统一为静态标题原位替换、底部只放可见输出。页脚不参与浮动读数的 Y 缩放，增加实图锚点检查。
- **P1 · 同键换结果**　仅核对输出键无法拦住旧浮层操作。画布在结果替换前显式失效旧面板。不能用每次显隐都会改变的显示修订号作为结果代号。
- **P2 · 点击和焦点**　面板打开时首次外部点击只收起，关闭后再点曲线选中。只有键盘关闭需要还焦。不要让 Qt 重放鼠标点击。
- **P2 · 标签与参数**　界面和图片共用纯展示函数。全组先消歧再过滤隐藏项，按实际宽度二次消歧。原始标签独立传递，详情只移除已知完整标题前缀，保留随后的逐对事实与警告。
- **P2 · 切页预览**　[交接帧裁切](../../../mf4_analyzer/ui/chart_stack/stack.py#L1881) 可能绕开静态图例绘制。多输出频响交接时跳过复用，由原呈现抓图路径生成，其他分析区沿用原逻辑。

## 基线与边界

| 现有入口 | 影响与处理 |
| --- | --- |
| [FrfPairLegend](../../../mf4_analyzer/ui/pg_canvas/frf_legend.py#L53) | 原图例按宽度分配眼睛和名称，菜单以完整配对名展开子菜单。删除两套旧控件，保留对外信号及行数据契约。 |
| [PgFrfCanvas._sync_legend](../../../mf4_analyzer/ui/pg_canvas/frf_canvas.py#L1669) | 成功项、颜色、显隐和有效焦点已有归属。继续通过 `visibility_toggled`、`focus_requested` 回到画布，使用画布反馈刷新视图。 |
| [配对与状态来源](../../../mf4_analyzer/ui/main_window/_frf_mixin.py#L310) | 成功项来自已绑定结果，失败等信息在 `frf_overlay_status`。复用原有摘要、详情和警告，不从 Inspector 草稿或界面文本反推数据。 |
| [多输出抓图](../../../mf4_analyzer/ui/pg_canvas/frf_canvas.py#L3207) | 直接删快捷项会使静态图失去颜色对应关系。图片需要独立的只读图例及坐标验证。 |

实施前重新核对工作树和这些入口。只改频响图例及确有必要的捕获适配、测试与帮助。计算、项目 schema、Batch、共享主题和其他分析区保持原行为。不修改历史原型来替代运行时验证。

## T1 · 固定行为与展示数据　A1–A4

- [x] 在 [test_frf_overlay.py](../../../tests/ui/test_frf_overlay.py#L136) 先写失败用例，覆盖任意宽度均无顶部逐项操作、单层面板、长名消歧和两种计数。复用现有配对夹具，增补规格 S4 的三条长名及 20 输出样例。
- [x] 迁移旧测试中依赖 `_chips`、`chip_count()`、`_menu`、`_submenus` 的断言。原来覆盖的完整名称、真实点击、对象与连接不累积都要保留。先全仓确认 `visible_chip_keys()` 等调用者，按兼容约定处理外部接口，勿保留不可见按钮来满足旧测试。
- [x] 在 `ui/pg_canvas/frf_legend_labels.py` 集中生成可复用的展示信息。保留 `FrfLegendRow.key` 与完整标签，输出取 `draw.context["output_label"]` 或真实键，输入取独立输入字段。先按分隔符提取有意义的差异段，再按字体度量缩短。以全组校验唯一性，必要时保留序号和差异段的固定宽度。测试显隐前后、同名异源、包含斜杠和未知格式。
- [x] 需要补充独立输入、输出、有效参数时，在 [FrfPairEntry](../../../mf4_analyzer/ui/frf_overlay_model.py#L78) 的既有 context、结果及 `_frf_pair_detail` 来源取值。保持单对、无 context 调用和现有 `set_results` 兼容。不要通过切割 `output/input`、摘要或警告字符串恢复身份和计数。

**完成条件**　短名与消歧测试通过。旧 UI 在新交互断言处失败，能区分控件错误与数据错误。

## T2 · 一行摘要和单层面板　A1、A2、A5、A7

- [x] 保留 `FrfPairLegend` 的布局位置。移除 `_LegendChip`、分配宽度和溢出分支、子菜单重建。输入标签可收缩并展示全名提示，右侧状态按 S2 降级，按钮始终可达。全宽、并排及窄窗测量实际逻辑高度和控件矩形。
- [x] 面板由图例惰性创建、持有和复用。参考 [ViewOverflowPopup](../../../mf4_analyzer/ui/widgets/view_overflow_popup.py#L95) 的有父对象 `Qt.Popup`、滚动区域和键盘处理，首帧前调用 [apply_popup_shell](../../../mf4_analyzer/ui_kit/popup_shell.py#L10)。沿用现有色板、眼睛图标和 `display_data_color`，样式局限于本组件。
- [x] 按按钮所在屏幕的可用几何定位。列表与详情共用同一外壳，长名换行并可复制。实现 S3 的鼠标、键盘、滚动恢复、Esc、外部关闭及焦点归还。验证再点入口只关闭一次，外部点击不穿透。关闭时按钮箭头与展开状态复位。
- [x] 仅展开时构建行。每行按输出键绑定，连接一次，刷新时阻断回写。普通焦点、显隐更新不销毁键盘焦点所在行。测多次展开、状态更新、收起和数量减少，检查对象数、接收者数及一次点击只发一个意图。

**完成条件**　无需进入第二层菜单即可完成任一成功输出的显隐和当前项切换。三个面板的位置和范围不随浮层开关改变。

## T3 · 接入画布与结果生命周期　A3–A5

- [x] 沿用 [set_output_visible 和 set_focus_output](../../../mf4_analyzer/ui/pg_canvas/frf_canvas.py#L1735)。显示有效焦点，保留原用户焦点的回退语义，禁用最后可见项的隐藏操作。核对曲线命中、游标、标注、Pin、时域查看和显示偏好，不增设第二份焦点或显隐状态。
- [x] 在 `_sync_legend` 分开投影成功列表与状态详情。面板计数由成功集合与隐藏集合得到，顶栏沿用绑定状态。部分成功不补虚假行。状态刷新不能覆盖当前详情、滚动位置或用新配置重命名旧图。
- [x] 在 `_accept_draws` 替换结果、`clear()`、隐藏、换肤和销毁路径关闭面板并使旧事件失效。事件核对所属画布、当前结果和复合键，防止同键新结果收到旧动作。停用过期连接，缓存 Qt 对象随 `destroyed` 清理，复用前检查有效性。
- [x] 在 [主窗口集成测试](../../../tests/ui/test_frf_overlay_window.py#L171) 至少走一次真实入口和行控件，不能只发信号。覆盖并排、切页、未重算草稿、失败与取消、同键替换及普通单对。断言未派发工作，未改变其他窗格或工程意图。

**完成条件**　T1 的交互断言通过，连续操作无状态漂移，单对历史外观保持不变。

## T4 · 保住图片中的颜色对照　A6

- [x] 扩展 [图片用例](../../../tests/ui/test_frf_overlay.py#L317)。从同一组结果分别在收起、展开、滚动、详情状态捕获。固定游标和主题，核对图例区域的文字布局、颜色像素、隐藏项消失、当前项与状态。仅检查高度不够。
- [x] 在 `PgFrfCanvas.grab_pixmap` 的多输出分支复用 T1 展示信息。保留原绘图矩形和上方占位，在离屏图中绘制静态输入与状态，底部按实测宽度换行排布可见项。避免重复标题，保持主题、设备像素比与请求倍率一致。不得临时隐藏控件后抓屏。
- [x] 追踪 [页面合成](../../../mf4_analyzer/ui/analysis_section_page.py#L869)、[显式复制保存](../../../mf4_analyzer/ui/chart_stack/stack.py#L2496) 和 [UltraView 捕获](../../../mf4_analyzer/ui/main_window/ultraview_capture_coordinator.py#L2150)。[浮动读数合成](../../../mf4_analyzer/ui/chart_stack/stack.py#L2442) 原先按成图高度与画布高度之比映射 Y。新增页脚时，优先在合成读数之后拼接；若先拼接，须让合成器只用原画布像素矩形换算，禁止把页脚算入比例。直接抓图、单窗格、并排和跨 View 都要且只要一份对应图例。
- [x] 比较 1×、2× 的 Pin、游标锚点相对曲线位置与两侧归属。验证 UltraView 不发布半组结果，开关面板不改变数据签名。若需改共享合成路径，补跑下列跨页面图片用例。

**完成条件**　真实合成图片能独立辨认各条可见曲线。静态图例与屏幕操作分离，坐标无偏移。

## T5 · 引导、定向验收与交付　A1–A7

- [x] 同步 [提示](../../../mf4_analyzer/ui/hints.py#L824)、[快捷参考](../../../mf4_analyzer/ui/quickref.py#L610)、[主帮助](../../../mf4_analyzer/help/TraceLab-使用说明.html#L943)、[频响指南](../../../mf4_analyzer/help/frf-guide.html#L110) 与 [用户指南](../user-guide/user-guide.html#L1120)。建议文案为「打开『全部输出』，点名称设为当前输出，点眼睛同步显隐。也可点曲线选中。」清除「窄时才用全部输出」等旧指引。
- [x] 用项目环境按阶段运行以下测试，已覆盖且代码未变的部分复用结果。按失败原因扩大范围，默认不跑全套。
- [x] 实窗检查 macOS Cocoa 与 Windows 源码版。至少覆盖浅深主题、宽窗与窄窗、2/3/8/20 条输出、屏幕右下角、不同 DPI。记录首帧和稳定帧截图、圆角外像素、按钮与面板实际几何、滚动末行和图片差异。自动验证优先，临时证据放 `.state/`。未跑平台单列，不能用离屏结果代替。
- [x] 逐项记录 A1–A7 结果与缺口，检查变更范围、遗留入口和 `git diff --check`。交付只含本次所需文件。

### 定向检查清单

统一前缀为 `TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q`。表内为相对仓库根目录的 pytest 参数。

| 阶段 | 检查参数 |
| --- | --- |
| T1–T2 图例与绘制 | `tests/ui/test_frf_legend_labels.py tests/ui/test_frf_overlay.py`，先跑新增和改写用例，再跑该文件 |
| T3 集成 | `tests/ui/test_frf_overlay_window.py tests/ui/test_frf_multichannel.py tests/ui/test_frf_pinning.py tests/ui/test_frf_canvas.py` |
| T4 捕获 | `tests/ui/test_frf_legend_capture.py tests/ui/test_frf_overlay_ultraview.py tests/ui/test_pinned_cursor_capture.py`，另跑 `tests/ui/test_analysis_section_page.py -k grab_combined`。改共享捕获时加 `tests/ui/test_ultraview_capture.py` |
| T5 帮助 | `tests/ui/test_hints.py tests/ui/test_quickref.py tests/test_help_content.py` |
| UI 边界 | `tests/ui/test_import_boundaries.py tests/ui/test_no_lambda_signal_connections.py tests/ui_kit/test_qss_border_shorthand.py`。若涉及主窗口写入，加 `tests/ui/test_main_window_state_ownership.py` |

## 2026-12-20 · 实施与定向验收记录

原实现先在窄窗单入口、主窗口真实点击和图片页脚检查中失败。修订后的实现使用 [短名规则](../../../mf4_analyzer/ui/pg_canvas/frf_legend_labels.py)、[单层面板](../../../mf4_analyzer/ui/pg_canvas/frf_legend_popup.py) 和 [静态图例](../../../mf4_analyzer/ui/pg_canvas/frf_legend_capture.py)。画布在替换结果前关闭旧面板，显隐和焦点变更继续沿用原信号。图片以原始画布的宽度比例合成浮动读数，页脚独立追加。

| 项目 | 证据与结果 |
| --- | --- |
| A1、A2 | 两端真实 Qt 画布使用截图同型长名和合成信号。300–1150 逻辑像素宽、1/2/3/8/20 行时顶栏均为 42 逻辑像素。3 行面板为 360 × 154，20 行为 360 × 334。短名测试覆盖同名异源、编号碰撞、后缀、斜杠及中部差异。 |
| A3、A4 | 主窗口测试实际点击面板，检查未重算、同键替换和并排草稿。频响组、Pin 和画布测试覆盖焦点、失败、取消及旧结果。显示计数与完成计数分开。 |
| A5、A7 | macOS Cocoa Qt 5.15.19、Parallels Windows 11 源码 Qt 5.15.2，均为 2×。浅深两主题各 5 组，首帧与稳定帧四角 alpha 均为 0，名称未超分配宽度，右下角面板在屏内。已修复鼠标打开时额外蓝框、眼睛图标未刷新、详情 Esc 和少量输出时详情高度不足。主帮助及频响指南另检查 1920 × 1080 排版。 |
| A6 | [捕获测试](../../../tests/ui/test_frf_legend_capture.py) 验证图片颜色、隐藏项、当前项、滚动与详情不入图、1×/2× 读数位置、分屏 Pin、切页预览和跨 View 合成。Cocoa 另验证主窗口并排操作与跨 View 图片各自的图例。 |

最后一次集成检查覆盖图例、主窗口、图片、短名及三项 UI 边界，共 71 项通过。其余按上表分组运行，重复运行不叠加计数。定向检查中有 pyqtgraph 调用 NumPy 的弃用警告。未运行全量套件、Windows Full/Lite 冻结包或用户原始测量文件。

**独立观察**　构造同页联动分屏测试时，直接向左侧注入 0–512 Hz 线性结果，而右侧仍是空白对数轴，曾触发频率转换溢出。未确认正常用户入口能否复现。分屏图片测试关闭轴联动，验证范围仅限图片与 Pin 归属。本次未改坐标算法。
