# 编辑通道 · 多通道计算第一阶段验收

2027-01-01 · macOS 源码工作树 · main `81c6c44b` · 未提交、未发版

[规格](../specs/2027-01-01-multi-channel-derive-spec.md) · [执行计划](../plans/2027-01-01-multi-channel-derive-plan.md) · [离线交互原型](../ui-prototypes/2027-01-01-multi-channel-derive.html)

同一逻辑来源的 2–24 路计算已接入通道树。macOS 源码实窗、离屏 Qt、数值和工程兼容的聚焦检查通过。Windows 显示和输入法待验，未构建 Full/Lite。没有开放跨文件计算。

## 实施范围

- 基线工作树仅有本次的规格、计划、离线 Demo。三名 agent 分别负责表达式与配方、对齐与帮助、编辑器。主协调者负责输入准备、重放、工程兼容和集成。按接口并行开发，合并后按功能路径验证。原版两步对照另从该基线的只读归档复核。
- `signal/expression.py` 与 `signal/channel_recipe.py` 处理受限语法、快捷式和有序绑定。`io/channel_edit_log.py` 统一准备、身份和重放，`io/native_derive_alignment.py` 求全部有效段交集。
- `ui/dialogs/channel_editor.py` 与新增的 `_channel_variables.py` 负责交互，`_expression_check.py` 管理试算任务。沿用现有主窗口应用事务、View、分析和导出路径。工程版本判定在 `ui/project_io.py`，首次保存提示在 `ui/main_window/_project_io_mixin.py`。
- 同步局部 QSS、表达式帮助、提示、快捷参考、启动提示、主帮助和两份指南。提示顺序测试一并补入已有的 `file.asc_counts`，没有修改 ASC 行为。模块路径相对 `mf4_analyzer/`。

## A1–A12 证据

| 项 | 结果与证据 |
|---|---|
| A1 | 旧版离屏编辑器输入 A+B+C 报未知 C。原六项仍由 ChannelMath 计算。快捷除零为 0，自定义除零为 NaN。旧样本 v4–9 可读、计算、重存。 |
| A2 | 在旧版先算 A²+B² 得 [25,0]，再和第三路合成得 [13,5]。新版一步得到同值，只有一条新配方。离屏继续用结果乘二得 [26,10]。实窗保存、重开后 50 组交替样点一致。 |
| A3 | 四路逐点平均 [4,6]、极差 [6,6]、整列均值广播、重复绑定和 24 路快捷展开通过。 |
| A4 | 删除 C 保留 D，重新添加补 C，第五行 F。只写 D 的配方保留 D，未引用的惰性列未进入缓存。指定 C 时钟后删去引用，若仍跨钟则要求重选。 |
| A5 | 严格数值、维度、精度、函数参数、失效掩码、只读输入和全无效阻止创建均有单测。 |
| A6 | 最快平手按 A 得 t=0.5、值 22。选 C 得 [14.5,29.5]，选 B 无点报错。固定 0.25 s 得 [14.5,22,29.5]，Cocoa 实窗验证取消设置、重新选择、创建、画图和工程重开。 |
| A7 | 重复、回退、无共同区间、固定相位、超小步长、跨缺口累计和分配前预算拦截有覆盖。补测发现表格重放曾保留上一条快照，现以弱引用验证释放，并模拟分配失败，后续独立项仍成功。 |
| A8 | 受控后台任务和离屏编辑器覆盖修改绑定、重复点击、迟到结果、待创建时冻结名称和单位、取消与切换。前台仅覆盖常规提交与取消，未手工穷举竞态。 |
| A9 | 同窗删除重建、折叠、上游失败、独立继续和 FFT 来源恢复通过。原生暂存结果在确定前导出 CSV，时间、数值和段号正确。图轴和项目保留 Nm。原生长表沿用既有六列，没有新增单位列。 |
| A10 | 仅保留新配方才触发 v12，优先于 v9–11。检查首次保存及覆盖的三项选择，默认取消。取消和副本不改原件，同版本重存不再问。基线读取器实际打开本次 v12 工程得到 UnsupportedProjectVersion。 |
| A11 | 实测合成 MF4 搬家后多路链及旧跨钟加平移链可重算。换内容或换 token 均拒绝。多来源默认操作组通过。未逐一实测所有厂商格式拆组。 |
| A12 | macOS 明暗两套主题、三种尺寸、滚至第 24 行和弹窗角像素见下。长名称提示与布局有离屏检查。Windows 100% / 150% 与输入法未验。 |

## 实窗和测量

真实 macOS Cocoa 主窗口，隔离 QSettings，从通道树按钮打开抽屉，Qt 驱动实际控件并捕获渲染。DPR 2，precision_light 与 graphite 两套主题。下表为抽屉内逻辑像素 (x, y, w, h)，窄窗记录在外层滚动条起点。

| 尺寸 | C | 创建通道 | 确定 | 外层垂直 / 水平滚动范围 |
|---|---|---|---|---|
| 1000×680 | 367,262,147,32 | 347,561,306,32 | 890,632,86,36 | 0 / 0 |
| 1060×560 | 386,252,169,32 | 366,449,328,32 | 950,512,86,36 | 0 / 0 |
| 850×710 | 47,648,629,32 | 27,830,788,32 | 740,662,86,36 | 625 / 0 |

- 24 路末行初测裁去 14 px。修复后 Z 行 y=111，高 32，视口高 143。浅色检查提示四角 alpha 均为 0，内部为 255。截图、临时工程和探针只留在本地 `.state/multi-0101/`。
- 另将第三路 t=0.5 设为 NaN。图中 0.25 至 0.75 s 断开，原生长表导出 (时间, 值, 段) 为 (0,12,0)、(0.25,19.5,0)、(0.75,34.5,1)、(1,46,1)。重开后段为 [0,2)、[2,4)，值与单位保持一致。
- 只读实际 MF4 的三路同轴扭矩共 6,590 点，逐点平均试算与 JSON 重放对照 NumPy，最大绝对误差 0，时间逐点相同。采样状态保留 unknown / not_strictly_uniform。源文件大小和修改时间不变。多钟验证用合成文件，未将其外推到实测异钟数据。
- Windows 11 虚拟机恢复报告 `PRL_WARN_TPM_NVRAM_INVALID`，仍为挂起状态，未重置或丢弃现场。未做 Windows 缩放、输入法与 Full/Lite 冻结包验收。

### 对齐开销

相同基轴 `t = arange(100001)/1000`，从 i=0 起每路用 `t[::2**(i%3)]` 和对应的正弦，最快栅格、线性取值，均输出 100,001 点。预热一次取五次中位数，另测 tracemalloc 峰值。仅含对齐过程，排除已持有的输入、表达式求值和 GUI，不能作为整窗响应时间或进程总内存。

| 输入数 | 耗时 ms | 峰值 MiB |
|---|---:|---:|
| 2，原双路 | 1.18 | 4.20 |
| 4 | 2.47 | 5.35 |
| 12 | 6.79 | 11.46 |
| 24 | 13.66 | 20.63 |

## 聚焦回归

在仓库根目录用项目解释器执行。各组有重叠，不累加。未运行全套 pytest，默认多来源组按仓库配置排除 180 个 slow 参数。打包组跳过 1 项，当前没有生成的 PyInstaller spec。

```bash
export TMPDIR=/tmp MPLCONFIGDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=.
# 101 passed
.venv/bin/python -m pytest -q tests/signal/test_{expression,expression_check,channel_recipe}.py tests/test_signal_no_gui_import.py
# 123 passed，89 deselected
.venv/bin/python -m pytest -q tests/ui/test_{channel_editor_expression,channel_expression_check,channel_editor_recipes,channel_editor_create_labels,channel_editor_export,native_derived_followup,multi_channel_editor,drawers,expression_help_popup,dialogs,standard_desktop_interactions}.py -k 'channel or derived or expression or three_clock or stable_variables or large_variable or pending_multi or removed_source or three_axis or two_input'
# 150 passed
.venv/bin/python -m pytest -q tests/ui/test_{expression_help_popup,hint_nudges,quickref,hints}.py tests/test_startup_visual_contract.py
# 104 passed
.venv/bin/python -m pytest -q tests/test_help_content.py tests/test_multi_derive_alignment.py tests/test_channel_edit_log.py -k 'not multi_expression'
# 34 passed
.venv/bin/python -m pytest -q tests/test_project_io.py tests/ui/test_{project_session,frf_project_compat_prompt,mf4_native_project_migration,frf_output_sources,table_layout_import}.py -k 'multi_expression or schema or format or save_copy or compat_prompt or native_project_migration'
# 74 passed，另补样本自身格式 6 passed
.venv/bin/python -m pytest -q tests/test_project_io.py tests/ui/test_{legacy_project_samples,project_session}.py -k 'schema or derive or channel_edit or multi_expression or format or old_project or test_project_io'
.venv/bin/python -m pytest -q tests/ui/test_legacy_project_samples.py -k sample_was_written
# 20 passed
.venv/bin/python -m pytest -q tests/ui/test_multisource_operations.py
# 53 passed，1 skipped
.venv/bin/python -m pytest -q tests/test_{native_import_boundaries,packaging_imports,broad_except_ratchet}.py tests/ui/test_{import_boundaries,main_window_state_ownership,no_lambda_signal_connections}.py tests/ui_kit/test_{qss_border_shorthand,radius_scale,type_scale}.py
# 最后补测暂存导出、保存提示和快照释放后的集成组，88 passed
.venv/bin/python -m pytest -q tests/test_{channel_edit_log,multi_derive_alignment,signal_no_gui_import,native_import_boundaries}.py tests/ui/test_{native_derived_followup,multi_channel_editor}.py tests/ui/test_project_session.py::test_multi_expression_format_cancel_copy_and_reopen
git diff --check
```

## 2027-01-01 独立评审后的修复与复验

上文记录首次实现。评审后按时间轴、计算、工程和导出三批修复，再做集成复验。各组先用会失败的用例复现，针对性测试保留在仓库内。旧双路对齐策略和旧表达式的常量算术维持原规则。

| 路径 | 修复与回归证据 |
|---|---|
| 固定栅格 | 非零起点 10 至 10.1 s 保留闭端点。0.7 至 0.8 s 正确取到保持值的变化点，真正晚于目标的变化不会提前。覆盖缺口后仅一个目标点。 |
| 最快时钟 | 仅使用连续有效段内的相邻点估计间隔。排除无效点、重复点和段间距离，孤立点不足以判定最快。 |
| 逐点派生的缺口 | 绝对值、缩放、旧双路子配方保留两段，再次对齐不跨缺口补点，跨段累计被拒，选定单段后的索引从零开始。 |
| 表格时间来源 | 拒绝无可靠采样依据的默认生成轴和未换算的毫秒轴。覆盖显式采样率、手动指定采样率和有效单点。 |
| 重新绑定 | 解绑、删除变量或同名重建时，原先选中的时钟和该输入的方法失效，保留未受影响的设置。覆盖 A/B 与多路切换。 |
| 常量计算 | 多路整数常量先验证能精确表示再转成 float64 运算，覆盖 2 的 64 次幂、整除零、round 位数及超精度常量。 |
| 列身份 | 保留源列键的尾空格。Excel 中同时有“x”和“x ”时，选后者做逐点平均，试算、创建、重放均得 [55,55]。删除也按原键匹配。 |
| 检查与创建 | 旧独立轴表达式在条件分支和整列归约前统一无效掩码。快捷计算无论是否先检查，结果全无效时都不发布。 |
| 暂存导出 | Excel、WWT、紧凑 WWT 覆盖只导新列、混选、同名替换、范围筛选及单位。替换列导出 [12,24]，取消编辑后原值仍为 [100,200]。 |
| 另存副本 | 同时保护已打开工程和首次选择的保存目标，覆盖省略扩展名及同文件硬链接。拦截后原始字节、打开路径及未保存状态不变。 |
| 迁移与混合重放 | 仅对核实为同一内容的源，按每一步成功重放后的真实时间轴重建身份。新旧配方两种顺序均连续移动两次，结果 [6,16,38]、[8,18,44]，错误轴仍被拒。另以主窗口保存、移动整个临时目录、打开和重存，核对 View 勾选和新轴。 |
| 错误反馈 | 表格和原生重放遇到损坏绑定时指出输出、变量 C 和缺失字段或错误表示，后续独立配方继续执行。 |

本轮测试组有重叠，按组列出。离屏 Qt 的保存对话框用受控选择替代，移动工程用磁盘上的真实临时 MF4 和 tlproj。

- 表达式、配方及信号层导入边界 120 passed。
- 编辑器、暂存导出、原生派生、日志重放和多时钟对齐 185 passed。
- 历史工程、工程格式、FRF 兼容提示、工程恢复与保存保护 60 passed，另增主窗口混合配方随工程移动 1 passed。
- 多来源默认组 20 passed，180 个 slow 参数未运行。导入边界、主窗口状态归属、信号连接、View 捕获及异常处理约束 46 passed。
- macOS Cocoa 浅色实窗复验三种尺寸、24 行、导出、图形断线和重开。原生导出仍为上文的四点两段。实际 MF4 同轴三路 6,590 点再次与独立 NumPy 计算逐点一致，最大绝对误差 0。
- 未运行全量 pytest，未新增 Windows 和冻结包验收。异钟仍用合成 MF4 验证。
