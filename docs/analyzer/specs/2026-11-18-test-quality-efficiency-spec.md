# Analyzer 测试质量与效率 Spec

日期：2026-11-18。状态：**首批已实施并通过定向验收（2026-11-19）；可选项保留现状**。依据：[本轮审查](../reviews/2026-11-18-test-quality-efficiency-review.md)；执行：[Plan](../plans/2026-11-18-test-quality-efficiency-plan.md)。2026-11-18 完成设计；用户于 2026-11-19 授权执行。实际范围与结果见 Plan 第 10 节。

## 1. 目标与范围

让日常修改更快获得可信反馈，同时保留真实回归的发现能力。成功不是测试行数/item 数下降，而是：应选 owner 不漏、关键错误仍能被捕获、准备成本与测试目标相称、失败原因能定位。

第一批只处理审查 R1–R4 的明确问题；R5–R6 是有停止条件的候选。产品算法、UI 行为和新功能不在范围内。R2 的当前帮助/提示修复复用同日大提交计划的 owner，不重复编辑。

禁止以删场景、扩大 skip/xfail/slow、自动重跑直到绿、放宽容差或取消 Qt 清理来换速度。真正重复/失效节点可在证明目标被等价或更强节点保留后合并/替换，必须记录旧→新映射；不得凭相似名字或总通过数删除。

## 2. 测试层次与使用边界

这是选择测试环境的指导，不要求新建一套目录或批量改名。

| 层次 | 保护什么 | 最小环境 | 必须保留的证据 |
| --- | --- | --- | --- |
| 静态架构合同 | import 方向、state ownership、公开兼容符号 | AST/文件；已确认纯静态 UI 节点使用 `static_source` | 违反合同能失败；注释/无关格式不影响判断 |
| 数值/数据 owner | 采样、频率、幅值、预算、身份、DTO 状态 | 小型 NumPy/真实数据对象；无 MainWindow | 独立 oracle、边界和错误路径 |
| Qt 控件/协调者 | 信号、参数提交、geometry、生命周期 | 最小真实控件；必要时 QApplication | 真实信号/布局/清理，正确 parent 与 owner |
| 产品接线 | 打开、绘图、View/pane、缓存、保存恢复 | 少量完整 MainWindow 流程 | 用户动作进入真实消费者，输出及身份正确 |
| 进程/产物/平台 | broker、退出、文件格式、渲染、Cocoa/frozen | 真实 subprocess/文件/目标平台 | 有界回收、独立文件/像素/数值证据；平台分别签收 |

同一数学输入矩阵主要放 owner 层；在产品层保留有代表性的接线组合和历史回归。跨层重复只有在保护不同风险时保留，不能以单元测试通过代替接线验证。

## 3. 选测合同（R1）

1. 继续使用 `scripts/select_test_gate.py`、`test_gate_routes.json` 和 `run_test_gate.py`，不新建另一套 runner。
2. 本轮已知反例必须覆盖：仅修改 import_limits/native_signal_store 也会选中各自直接 owner；analysis_signal_prepare 有明确 owner 与适用消费者；line_canvas 的选择能说明每个额外画布/边界的原因。
3. 路由区分经过核验的具体 owner 和宽目录 fallback。仅命中旧的宽目录条目不能证明 owner 已覆盖；未映射或未审核的 fallback 保持需人工检查。
4. 具体路由与共享边界的合并规则必须显式。不能为减少数量遮掉 Pin/Canvas 等交叉责任，也不能让宽父目录无条件吞回全部测试使细化无效。
5. 继续支持 changed-test、test-helper 传递消费者、rename/delete、缺失节点与 collector re-entry。基于 import 图补充线索，不能将它等同于产品语义覆盖。
6. 选测结构保留可解释的原因、遗漏/未知项和额外平台 gate；兼容既有消费者，`coverage_sufficient` 的含义须有测试。任何 focused 结果都不代表 full PASS。

## 4. 断言与用例写法（R2、R3）

- 每个修改节点先明确：哪个真实错误应该让它失败？assert 非空/shape/调用发生，仅在这本身就是合同的情况下足够。结果正确性另检查值、单位、时间、identity、状态归属及副作用。
- 预期值来自解析例子、经核验的独立样本或独立参考。GUI/Batch parity 保护不分叉，但共享 helper 同时错误时仍可能都通过；必须配 owner oracle。
- dB reference 校验不能在测试中预先纠正非法值，再声称 caller 会纠正。给真实 owner 非法输入，按当前合同断言拒绝/反馈；有效 reference 独立核对预期 dB。
- 禁止导入的合同，应检查实际 owner。需要运行时/传递依赖保证时，复用 fresh 子进程禁导入模式，触发实际 resolver 的有效、fallback 路径；不能只查旧 facade 中的一串文字。
- 帮助测试保留用户必须知道的能力、限制、版本与入口合同；改产品语义时同步维护相关断言。确属逐字承诺的按钮名/标识可精确匹配，一般解释文字不绑定整句。
- 为重点合同做少量受控错误注入，例如错误固定采样率、丢结果、错误 source/pane、绕过真实导入边界。注入必须进入被保护的产品边界并使目标节点失败；不把测试内部另写一个错误函数当生产 mutation 覆盖。用 finally/monkeypatch 恢复，禁止对共享源码就地变异。

数值场景沿用 empty、short、non-finite、dtype、shape、时间对齐、失效/segment 与精度合同；不为提速改变原有容差或隐藏 X/Y 不匹配。

参数化用清楚的场景 id 减少复制，便于定位失败；参数化仍会执行每个 item，不自动节省 fixture 成本，也不应将所有维度做无意义笛卡尔积。[pytest 参数化文档](https://docs.pytest.org/en/stable/how-to/parametrize.html)

示意写法（不是本轮新增测试）：

```python
@pytest.mark.parametrize("reference, expected", [
    pytest.param(1.0, [0.0, 20.0], id="unit-reference"),
    pytest.param(10.0, [-20.0, 0.0], id="scaled-reference"),
])
def test_db_values(reference, expected):
    actual = SpectrogramAnalyzer.amplitude_to_db(
        np.array([1.0, 10.0]), reference=reference,
    )
    np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-10)
```

这里的数字独立于被测 helper；无需构建 MainWindow。已有等价强测试时直接复用，不因为示例再增加重复节点。

## 5. fixture、等待与资源合同（R4、R5）

先优化确认不需要 UI 的静态节点。`test_view_appearance_boundary.py` 是首个确定试点；混合文件只给纯静态节点标记，不能模块级关闭真实 UI 的 QSettings、模态、Pin 或对象清理。保留根 collector 修复与既有 autouse 设计，首轮不修改共享 conftest。

UI 状态矩阵可以复用构造数据的 builder，但每个测试获得独立可变对象。只读、不可变的输入生成产物可扩大 fixture scope；可变 MainWindow/canvas/store 不做 session 复用。资源在可能失败前登记清理，不能只在断言后的尾部 close。[pytest fixture 文档](https://docs.pytest.org/en/stable/how-to/fixtures.html)

comparison 试点将“真实打开文件”与“已注册两个真实 source 后的状态行为”分开表达，保留真实导入和保存/reopen 代表节点。源身份、来源元数据、时间轴、channel 集合、revision、派生状态与关闭行为须等价；禁止只给 `window.files` 填一个过于宽松的 mock 便宣称产品链路等价。

正向异步完成用有 deadline 的信号/条件等待，超时报告最后实际状态。可用断言 callback 得到更有用的失败原因。[pytest-qt waitUntil 文档](https://pytest-qt.readthedocs.io/en/latest/wait_until.html)

```python
def settled():
    assert view.current_id == expected_id
    assert view.pending is False

qtbot.waitUntil(settled, timeout=1500)
```

“一段时间内没有发生”仍须覆盖时间窗口。保留 side-panel grace、150ms quiet-window、真实 Qt timer/paint 与生命周期验证；不能用立即成立的布尔条件替代负向时间合同。也不能调用产品私有 settle/强制 layout 来绕过真正要检验的事件路径。

## 6. 成本与失败口径（R6）

计量同时记录 wall、setup/call/teardown、选择节点、run_id、HEAD/相关内容指纹、Python/pytest/Qt 平台与负载。一次样本只有观察值；相同环境少量 A/B 交替运行才用于局部比较，不将此比例外推全仓。

慢节点报告区分累计工时与每次成本，保留样本数、median/p95 的实际样本规模；小样本不宣传尾延迟。不同快照/平台/marker 集合不混算优化收益。中断/缺 phase 的运行保留为不完整，不填零。

失败分类至少区分产品回归、合同过时、替身漂移、fixture/生命周期、样本或平台缺失、UNKNOWN。保留首个 traceback 和失败阶段。修复只重跑受影响 owner/边界；不得把所有红测一律归“历史问题”，也不持续全套重跑寻找随机绿色。

## 7. 验收与停止条件

- R1 反例被真实 selector 回归捕获；具体选择和边界可解释，未知输入不假充分。
- R2 明确合同 owner；同日修复完成后复用有效证据，否则保持待关闭。
- R3 每个替换节点都有原目标→新节点映射及对应反例，不降低断言能力。
- R4 同一纯静态集合保持全部断言、无 QApplication、fixture 成本降低；真实 UI 清理不变。
- R5 先试一个 owner。只有前置状态等价且少量 A/B 反复显示收益才扩至直接消费者；无收益则停止并记录保持现状。
- R6 用合成 logs 验证分组/缺失/失败口径，不为统计功能运行全套。

不设未经实测的“全套缩短 50%”目标。第一批 focused/boundary 通过即完成该批；只有实际修改共享 fixture 或跨测试执行语义才需要稳定集成门，主套件和 acquisition_ui 使用两个串行 fresh 进程，唯一执行者负责一次全套。Cocoa/Windows/性能专项只在相应合同受影响时执行并独立报告。
