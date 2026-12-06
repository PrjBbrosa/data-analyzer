---
id: test-pytest-approx-no-nested
status: active
owners: [codex, claude]
keywords: [pytest, approx, nested, TypeError, "9.2", upgrade]
paths: [tests/_helpers/approx_nested.py]
checks:
  - "grep -rnE 'pytest\\.approx\\(\\[\\([^()]*,|pytest\\.approx\\(\\(\\(' tests --exclude=test_approx_nested_helper.py"
tests:
  - ".venv/bin/python -m pytest tests/test_approx_nested_helper.py -q"
---

# pytest 9.2 的 approx 不接受嵌套序列，用 `approx_nested`

Trigger: 写「列表里套元组/列表」的数值比较（多轴 ylim、多 pane 时间窗、刻度三元组），或升级
pytest 后一批测试报 `TypeError: pytest.approx() does not support nested data structures`。

Past failure: `.venv` 2026-12-04 升到 pytest 9.2.0，`_pytest/approx.py` 新增
`_is_nested_container`，序列里只要有 list/tuple 元素就直接抛 `TypeError`。全量里 7 条既有用例
（multiview 时间窗、overlay 刻度、工具栏 ylim 快照）同时变红，看起来像产品回归；12-05 游标跟进
已经手工逐轴改过 3 条同类，没有抽成工具，剩下 7 条漏网到 12-06 分诊。用递归比较替换后 7/7 通过，
数值本身没有问题。

Rule: 嵌套数值比较用 `tests._helpers.approx_nested.approx_nested(expected, **tol)`：
它要求两侧嵌套形状和每层长度一致（list/tuple 可互换），叶子用一次普通 `pytest.approx`
带调用方的容差比较。不要为了过关把嵌套比较改成只比第一个元素或放宽容差。
升级 pytest 后先看是否是这类 `TypeError`，再判断是不是产品回归。

Verification: `.venv/bin/python -m pytest tests/test_approx_nested_helper.py -q`
（含一条「普通 approx 仍拒绝嵌套」的哨兵：pytest 放宽规则时它会红，届时可以删掉工具）；
`grep -rnE 'pytest\.approx\(\[\([^()]*,|pytest\.approx\(\(\(' tests --exclude=test_approx_nested_helper.py`
应无输出（只抓字面嵌套；变量形式要靠运行时的 `TypeError` 暴露）。
