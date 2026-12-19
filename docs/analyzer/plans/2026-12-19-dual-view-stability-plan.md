# 双 View 分阶段修复计划

2026-12-19 · [行为规格与验收标准](../specs/2026-12-19-dual-view-stability-spec.md)

## 基线与分工

- 主协调者负责接口、恢复事务、联动组合、集成测试、提示文案及验收。基线为 f33a7f4d 上的当前工作区。保留未提交的通道预览等改动，不提交、推送或改动用户项目。
- 先使用上轮 Cocoa 探针的数值与操作作为基线。在 tests/ui 补可失败断言，各执行者只写约定文件或方法。共用文件由协调者按阶段整合，不并行重写同一方法。
- 每阶段先验证责任模块，再运行交界处测试。对比工程使用临时源文件、隔离 QSettings。Qt 控件在 GUI 线程构造与释放。避免重新计算及真实工程读写。

## 阶段一 · 坐标与持久化 D01～D03

1. 坐标 agent 负责 pg_canvas/viewbox.py 和独立的坐标回归测试。复现异宽、相互重叠、极窄、双向变化，确认分析跨画布只传值，保留同画布和时域既有路径。覆盖热图 Y 与频谱 X。
2. 回归 agent 负责新建 tests/ui 的 View 恢复集成测试。使用真实 MainWindow、绑定结果、切换标签、保存与重开验证四模块，覆盖手动和自动范围、频响 Hz、内部双窗格。先在旧行为上验证失败路径。
3. 协调者负责 _analysis_mixin.py 及页面结合处。复核挂载顺序，避免第二张图在恢复时反写，恢复完成再建立联动，保留用户的独立状态。验证空图与非空图、焦点和轴尺度兼容。
4. 关口为新增断言与 test_analysis_section_page.py、test_spectrum_interaction.py 中相关测试。用实际范围判定，通过后再集成组合开关。

## 阶段二 · 组合、编辑及色阶 D04～D06

1. 协调者负责跨 View 轴关系与两侧内部开关的重建和解绑。验证 1+1、1+2、2+1、2+2、重复开关与拆除。以实际移动后每个窗格的范围作为断言。
2. 编辑 agent 负责 _analysis_mixin.py 中右侧视口提交和色阶预览相关方法、对应测试，和协调者约定界面。测试保存后实际滚轮、临时色阶、释放及复位。预览与提交分开，不改变自动模式的默认值。
3. 关口为新增用例、test_analysis_view_comparison*.py、test_analysis_comparison_interaction_contract.py、test_heatmap_color_state_integration.py 中相关测试和工程修改提示。检查跨 View 开关不改写各自状态，切换后无陈旧连接。

## 阶段三 · 布局和交付 D07

1. 布局 agent 负责 analysis_section_page.py 的展开、尺寸、焦点及布局回归测试。实测宽窄窗口、焦点互换、分隔条比例、缩放窗口、重开对比。约束绘图区而非只测卡片。协调者同步 hints.py 与 quickref.py。
2. 协调者重跑原始 Cocoa 探针并对比图形、坐标和状态字段，覆盖时域对照，回归导航、焦点、历史、边界、信号和工程恢复的相关测试。执行 git diff --check、变更文件检查与经验库状态检查。无需全量测试。
3. 对失败项记录复现条件，修复后复跑受影响关口。最终记录执行结果、平台和未验证项。保留临时证据于 .state 下，不加入版本控制。

## 执行记录

### 第一阶段

- 旧实现的主图几何回归中 3 项失败，初版窗口集成回归 7 项失败。只修正坐标传递后，手动缩放在四模块中仍被后恢复的右图覆盖。最终在 `_present_comparison` 和 `_on_analysis_view_switched` 分别拆开恢复与联动。保留 pyqtgraph 原有连接与同一画布内的多行对齐。
- 复核发现右图发起缩放、空主图两组边界共 8 项仍会丢失范围，转入第二阶段与组合关系一起修复。四个模块均使用实际 ViewBox，频响额外读取物理 Hz。保存后读取重开工程的状态，不假定工程自动重算。

### 第二阶段

- 两侧各两个窗格的联动开关回归修复前 4 项失败。按各侧内部开关与跨 View 关系确定连通组，由组内首个有结果的窗格提供初始范围。右侧操作和左侧共享视口提交逻辑，频响在捕获时保留组内频率范围。D01～D04 的窗口恢复与联动组合合计 21 项离屏通过。
- 右侧滚轮与 Home 验证标题星号、再次保存清除、恢复期与已卸载信号。色阶预览覆盖同侧锁开关、非配对的第二窗格以及双击复位。实测 pyqtgraph 0.14 的手柄复位可重复发送结束信号，热图按一次拖动只提交一次。布局工作在坐标组合通过后与色阶复验并行。

### 第三阶段

- 旧布局新增 6 项均失败。宽窗热图展开时给另一侧保留 300 个逻辑像素，窄窗受可用空间约束。只在展开期间保留原分隔尺寸，返回时按比例恢复。更新提示与快捷参考。
- 在 macOS Cocoa 前台使用 499.976 Hz 的模拟信号走三通道实际计算。双图联动和色阶锁定同时开启，三次 A+B → C → A 后两图均为 0.004029～307.458787 s、0～249.988 Hz。右图缩放后往返保留约 23.065～284.401 s，Home 还原全范围。1800 px 主窗口中收窄侧绘图区实测 178 px。时频和阶次另用 Qt 鼠标事件在收窄侧拖动色阶，拖动中分隔条不动，目标图、色条与切片跟随，释放后切换展开侧，修改计数仅增加一次。

### 回归入口

| 文件（均在 tests/ui 下） | 覆盖内容 | 新增用例 |
|---|---|---:|
| `test_analysis_viewbox_link.py` | 临时重叠、双向坐标与同画布隔离 | 4 |
| `test_analysis_linked_view_restore.py` | 真实标签、工程重开、空主图、手动缩放、内部分屏 | 15 |
| `test_analysis_link_combinations.py` | 开关组合、拆除、非配对窗格 | 6 |
| `test_analysis_peer_edits.py` | 未保存提示、色阶预览与释放 | 11 |
| `test_analysis_comparison_expansion.py` | 宽度、焦点、拖动、比例、重开 | 6 |

复验命令如下。在 macOS 图形会话将 offscreen 换为 cocoa 可跑相同用例。

```bash
TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q \
  tests/ui/test_analysis_viewbox_link.py tests/ui/test_analysis_linked_view_restore.py \
  tests/ui/test_analysis_link_combinations.py tests/ui/test_analysis_peer_edits.py \
  tests/ui/test_analysis_comparison_expansion.py
```

新增 42 项在 Cocoa 下全部通过（52.06 秒）。最终离屏复验 60 项通过（含这 42 项，53.33 秒）。分阶段检查还包括既有对比与导航 217 项、时域分屏及依赖与状态边界 90 项、提示与视口 113 项。各轮有重叠，不累加为独立总数。未跑全量、Windows 打包或用户原文件验证。
