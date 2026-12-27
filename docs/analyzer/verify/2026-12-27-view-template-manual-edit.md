# 在管理窗口里直接改 View 模板：验收记录

2026-12-27 · 基线 `main@97df0f00` 加工作区未提交改动 · [规格](../specs/2026-12-27-view-template-manual-edit-spec.md)

**Mac 通过，Windows 未验收。** 没有跑全量测试。

| 规格 §10 | 证据 |
|---|---|
| 1 三种纵轴状态 | `test_view_template_apply.py::test_applied_ranges_on_a_second_amplitude`，真实窗口，数据幅值放大 50 倍 |
| 2 套用后立即一致 | `test_view_template_edit.py::test_random_ranges_never_differ_right_after_apply`，300 组 |
| 3 旧模板内容不变 | 同文件 `test_existing_templates_keep_their_exact_record` |
| 4 导出再导入 | 同文件 `test_flag_is_stored_only_when_used_and_survives_transfer`；旧版行为在 `97df0f00` 上用解析代码实测，结果见规格 §2.3 |
| 5 更新后仍自动 | 同文件 `test_update_keeps_automatic_unless_it_joined_a_fixed_axis` |
| 6 入组再离组 | `test_view_template_editors.py::test_joining_and_leaving_a_group_is_not_an_edit` |
| 7 点弹窗外 | 同文件 `test_clicking_elsewhere_*`；Cocoa 上另用事件记录核对：没有改动时按下会传给下面的开关，有改动时不会 |
| 8 撤销 | 同文件 `test_every_direct_action_undoes_to_the_same_draft`，7 种操作比较整份草稿 |
| 9 没有 View | 同文件 `test_without_a_view_a_blank_field_asks_for_its_value` |
| 10 不保存 | `scripts/probe_view_template.py` 比较模板库和全部小图键 |
| 11 小图更新 | `test_view_template_apply.py::test_edited_template_redraws_its_curves_on_the_next_apply`，纵轴和滤波各一次 |
| 12 外观 | `scripts/probe_view_template.py` 在 Cocoa 2 倍屏上跑两套主题，含六个弹窗、30 个通道和 720×420 工作区 |

## 和规格不同或需要知道的

- 模板同时显示原始和滤波后曲线时，小图画的是原始曲线（原有规则）。此时改滤波频率，小图仍提示「曲线在下次套用后更新」，更新后形状不变。
- 差异列表沿用 4 位有效数字，表格和弹窗用 6 位。`-12000.5` 在差异列表里写作 `-1.2e+04`。
- 菜单首次打开 427 和 488 ms，与[上次记录](2026-12-26-view-template-panels-polish.md)的 483–494 ms 相当，仍未达标，不是这次引入的。
