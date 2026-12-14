---
id: theme-icons-follow-the-switch
status: active
owners: [codex, claude]
keywords: [theme, hot switch, QIcon, qtawesome, Icons, icon color, graphite]
paths:
  - mf4_analyzer/ui_kit/themed_icon.py
  - mf4_analyzer/ui_kit/icons.py
  - mf4_analyzer/ui_kit/themes/active.py
checks:
  - "pytest tests/ui_kit/test_themed_icon_sites.py -q"
tests:
  - tests/ui_kit/test_themed_icon_sites.py
  - tests/ui_kit/test_theme_hot_switch.py
  - tests/ui/test_theme_refresh.py
  - tests/ui/test_toolbar.py
---

# 跟主题的图标必须惰性取色，别在构造时把颜色烤进 QIcon

Trigger: 新增或修改一个用主题色上色的图标，比如 `qta.icon(name, color=...)`、`Icons.xxx(color)`，或者类属性 / 模块级缓存的 QIcon。

Past failure: 热切换验收矩阵（冷启动对比热切换截图）里，图表工具栏、搜索框和 Batch 折叠箭头都还留着旧主题的颜色。
- 全局 QSS 和 palette 换了，但 `QIcon` 在构造时就已经把颜色渲染成像素。
- `SearchField` 还把图标缓存在类属性里。
- 约 125 处取色图标里，大约 106 处不在任何 `refresh_theme` 里。逐个控件补刷新钩子既修不完，也守不住。

Rule: 用 `ui_kit/themed_icon.py`：
- `themed_icon(factory)`
- `themed_glyph(Icons.x, color_getter)`
- `themed_qta(name, color_getter)`

QIcon 背后的 `QIconEngine` 在绘制时比对 `active.theme_epoch()`，epoch 变了就重新调用 factory。切换事务会重装全局 QSS，全部控件都会重绘，图标就跟着换色，不需要逐控件写钩子。

要点：
- 传的是取色**函数**，不是颜色值。
- 循环或状态里的参数用 `functools.partial` 绑定，避免 lambda 晚绑定。
- `Icons` 的无色参数调用已经自动走惰性引擎。显式传色仍然即时渲染，这时调用方要自己用 `themed_glyph` 包起来。
- 只给 `QLabel.setPixmap` 的像素快照不会跟着变，必须由属主的 `refresh_theme()` 重画（参考 `ImportNoticeCard`）。
- 模块常量形式的主题色（如旧的 `CURSOR_MAX_MARKER_COLOR`）在 import 时就固定了，要改成取色函数。
- AST 看守只认 `qta.icon` 和 `Icons.x(color)`，以下两类写法它查不出，要人工留意：一是手绘 `QIcon(QPixmap)`，如检查器折叠箭头；二是按状态缓存的 QIcon，如 Batch 信号选择器箭头的 `_icon_cache`。修法相同：把绘制函数交给 `themed_icon`，缓存只存惰性 icon，不存像素。
- 同一次热切换验收还查出两处非图标漏网，一并记在这里：
  - `PlotDataItem.setPen` 会把外层 item 的 `antialias=False` 写回内层曲线，把画质管理器结算好的 AA 关掉，切主题后曲线一直保持锯齿。`theme_refresh.recolor_curve` 现在会保留内层 AA，由 `tests/ui/test_theme_refresh.py` 看守。
  - 坐标轴笔色只在构造时取一次，网格和刻度文字都派生自它，所以各画布的 `refresh_theme` 必须调用 `recolor_axis_frame`。
  - 构造时按 `decorative_effects()` 决定的 `QGraphicsEffect`（如导入提示卡阴影）不会跟着切换，要放进一个 `refresh_theme` 也调用的方法里，石墨下 `setGraphicsEffect(None)`。
  - 全局 repolish 会把「冷启动里从没重新测量过」的几何改正过来，表现为热切换与冷启动有差异，但错在冷启动一侧。例子：模式分段按钮 `:checked` 多 1 px 边框，点击后 Qt 不重新测量，新选中项一直停在未选中尺寸。修法是在状态变化时 repolish 该控件（`Toolbar._apply_mode`），而不是去改热切换。遇到几何差异，先查冷启动是不是旧状态。
  - 切换事务遍历 `allWidgets()` 时会触发循环 GC，回收 Python 持有的控件，sip 随之删掉手里引用的子控件（报错 `QLineEdit has been deleted`）。所以 `switch_theme` 在遍历期间关闭 GC。

Verification:
- `tests/ui_kit/test_themed_icon_sites.py` 用 AST 扫描所有取色图标调用。调用必须在 `themed_icon` 的 factory 里、在 `refresh_theme` 里，或者登记在只许缩小的 `BAKED` 表里。
- 同文件的子进程探针会实际切换主题，量图标像素颜色。
- 外观最终仍以冷启动对比热切换的截图矩阵为准。
