# View 模板面板优化验收

2026-12-26 · [优化计划](../plans/2026-12-26-view-template-panels-polish-plan.md) · [面板规格](../specs/2026-12-26-view-template-panels-spec.md) · [A 版验收](2026-12-26-view-template-panels.md)

基线为 `main@1e6ba1f6` 加未提交的 A 版。保留工作区中其他改动，不包含通道编辑器、UltraView、共用下拉框和全局输入框样式。A 版差异、未跟踪文件副本、两套主题修前截图和测试日志保存在本机 `.state/vtp-polish/`。样本和截图均不入库。

**结论为部分通过。** 16 条复审问题均有对应修复和验证。20 个模板的菜单首开未稳定满足性能要求。另有一次石墨主题的替代通道检查中断，后续未复现。Windows 打包版未验收。

## 验收方法

- 用项目虚拟环境跑模板聚焦测试。新增用例先复现误删、误存、折角、图例重复和面板几何问题。
- 用 `scripts/probe_view_template.py` 启动可见的 macOS Cocoa 主窗口，隔离 QSettings。用合成 CSV 操作真实控件，检查焦点、可见矩形、实际图像像素、重画和重新取点次数。小工作区通过注入可用区域模拟。控件截图来自 `grab()`，不包括系统窗口外框。
- 布局参照[原型 A 列](../ui-prototypes/2026-12-26-view-template-panels-compare.html)，文字、颜色和缺项按优化后的规格验收。性能对照使用 A 版之前同平台、主题和像素比的 `.state/vtp/before-<主题>/report.json`。
- 浅色和石墨主题各逐张检查 39 张截图。收窄菜单分隔线选择器后，用 `final2`、`final4` 两轮截图与已检查的 `gate` 逐像素比较，均无差异。小图缓存升到 v2，旧版小图用色线占位，满足补取条件后重新生成。模板和工程格式不变。

## 复审问题

| # | 结果 | 依据 |
|---|---|---|
| 1 | 通过 | `test_select_then_delete_targets_template_and_undo_restores_channels` 将 Delete 发给真实焦点，鼠标、回车和空格选中后都只删除目标模板，撤销恢复全部通道。另测最后一行、删空、搜索阈值、通道表和按住删除。初始聚焦移到 showEvent，避免提前布局截断旧模板迁移警告。 |
| 2 | 通过 | `test_partial_preview_waits_for_filtered_redraw` 覆盖关闭滤波、恢复但未重画、重画后保存滤波曲线。另测纵轴范围不同不补取，缺项伴随排布差异仍可补取。 |
| 3 | 通过 | `test_filter_diff_lists_only_changed_fields`、`test_range_diff_lists_distinct_axes_once_despite_filter_companions` 和 `test_range_diff_groups_channels_on_same_axis` 覆盖滤波分项、纵轴计数和去重。两主题的 `order-only` 显示“阶数 4 → 2”，`range-changes` 在 336 px 宽度下换行保留完整数值。 |
| 4 | 通过 | 两千和百万点两档，椭圆最大转角 14.04°，8 字 29.74°。沿原曲线各取 2000 个位置检查，至折线的最大距离分别不超过图高的 0.641/254、0.840/254。时间正弦不超过 80 点，另测斜线墨量、尖峰、方波、断开和恒值。 |
| 5 | 通过 | 保存框、菜单、管理和多文件窗口的真实像素均包含两条曲线的取样色。另测自选颜色与文件默认颜色的区别、当前图优先、近色避让和 v1 或损坏记录降级。 |
| 6 | 通过 | `test_placeholder_lines_are_centered_equal_and_capped` 核对全缺时 6/12 条上限。部分缺失的叠加图不画占位线，分屏保留行位。33 通道保存框中有 12 条曲线，余下 21 条在图下说明。 |
| 7 | 通过 | `alias-difference` 只列两个主名，MotorTorque 的提示给出图上实际名称 FallbackTorque。30 个长名称图例上限 3 行，提示列全。 |
| 8 | 通过 | `test_alias_comparison_keeps_one_legend_entry_and_distinguishes_empty_plots` 分别检查模板、当前图、保存框及关闭横坐标时的说明。 |
| 9 | 通过 | 两个主题下，状态弹窗、管理、保存和多文件窗口的底部按钮实测均高 32 px。菜单的三枚图文按钮均高 56 px。`differences` 中“更新模板”和“另存…”有描边，“恢复成模板”保留主按钮样式。 |
| 10 | 通过 | `order-only` 和 `differences` 旧值颜色较淡，带删除线，箭头紧跟旧值。`test_status_popup_shows_changed_fields_and_unabridged_numbers` 检查长数字，`test_status_popup_aligns_footer_and_thumbnails` 检查标题与小图对齐。 |
| 11 | 通过 | `manager` 和 `manager-small` 中底栏上沿有分隔线，下沿无内部残留圆框。管理、导入和放弃修改对话框均已移除自绘外框，系统外框未做像素验收。 |
| 12 | 通过 | `manager-deleted`、`manager-small-deleted` 在 760×540 和 720×420 下逐项核对提示条与其他控件可见区域无交集，点击撤销后草稿完全恢复。`test_manager_undo_and_errors_stay_in_footer` 另测错误信息持续显示。 |
| 13 | 通过 | `manager-alias`、`manager-many` 和 `test_alias_counts_fit_and_menu_retains_full_names` 检查别名数量、完整菜单、空单位和通道状态。移除键仅在悬停或获得焦点时警示。 |
| 14 | 通过 | `manager-empty` 只显示新建和导入指引。`test_empty_library_hides_controls_until_created` 和 `test_no_search_hits_keep_active_template_details` 区分空库与搜索无结果。 |
| 15 | 通过 | `menu`、`menu-disabled` 可见横竖分隔线。`test_menu_action_icons_follow_disabled_text_on_theme_change` 检查切主题前后的禁用图标像素。分隔线样式限定在模板弹窗内。 |
| 16 | 通过 | `save-dialog` 和 `save-duplicate` 的四个选项在窗口内坐标相同。`multi` 与 `test_multi_footer_skips_zero_counts_and_emphasizes_missing_files` 检查非零计数和缺项警示色。 |

## 真实录制

两份本机 MF4 以转向角作横坐标，电机转矩作纵坐标。编码后重新解码，在两套主题下对照原曲线与 300×168、92×54、62×38 三档小图。153,721 点保留 1,754 点，中段近水平且提前结束。471,652 点保留 959 点，中段向右下延伸。两份回环在小图上仍可区分。单条采样分别为 19.87–20.23 ms、33.54–33.75 ms。记录保存在本机 `.state/vtp-polish/sampling-<主题>/`。

## Cocoa 操作和性能

两套主题均在 2 倍屏上运行。每轮点击 5 次，保留全部耗时。表中单位为 ms，使用本机 `.state/vtp-polish/目录名-主题/report.json`。取图列为 4 条各 100 万点，分别列出 5 次中最慢的时间曲线和回环。

| 主题 | 目录名 | 菜单首次 | 菜单中位 | 比 T0 多用，首次 / 中位 | 取图最慢，时间 / 回环 |
|---|---|---:|---:|---:|---:|
| 浅色 | gate | 481.95 | 20.38 | +464.06 / −5.52 | 16.90 / 71.54 |
| 浅色 | final2 | 16.31 | 16.31 | −1.58 / −9.59 | 16.43 / 70.08 |
| 浅色 | final3 | 9.70 | 13.40 | −8.19 / −12.50 | 17.21 / 72.84 |
| 浅色 | final4 | 11.34 | 14.09 | −6.55 / −11.81 | 16.60 / 68.65 |
| 石墨 | gate | 398.25 | 12.06 | +381.58 / −12.84 | 18.85 / 80.16 |
| 石墨 | final2 | 478.75 | 13.85 | +462.08 / −11.05 | 17.07 / 70.56 |
| 石墨 | final4 | 479.68 | 19.58 | +463.01 / −5.32 | 19.24 / 69.59 |

- **取图通过**。最大 80.16 ms，限值 150 ms。两套主题切换时重新取点 0 次。
- **菜单未稳定达标**。T0 浅色首次 17.89、中位 25.90，石墨首次 16.67、中位 24.90。允许各增加 60 ms。浅色最后三轮首次通过，但第二次耗时 497.23–517.14 ms。石墨首次仍超限。探针保留原点击、计时和断言，只将报告写入提前到耗时断言之前。
- 同机用修前 A 版副本复测，首开 482.89 和 489.62 ms（`baseline-1.log`、`baseline-2.log`）。附加一轮 Qt 事件循环后，石墨 A 版 494.23 ms，修订版 494.64 ms。单独清理延迟销毁事件也不能消除等待。系统采样 `native3.txt` 在 `_Popup.popup → self.show() → NSWindow` 创建期间有 62 个样本落在 `SLSConnectionSynchronizeSLSCATransaction`。尚不能确定系统等待的触发条件。计时菜单的曲线只有 65 和 62 点，计划中超过 1000 点才启用的绘制回退不适用。
- 所有生成报告的轮次中，手动套用、自动套用和选择替代通道各重画 1 次。石墨 `final3` 在替代通道的“重画 1 次且仅 1 个坐标轴”联合断言处中断，未记录是哪一项失败，该轮未通过。随后 `final4` 通过这项检查，另在石墨主题连续执行 10 次替代与撤销，每次替代均为 1 次重画、1 个坐标轴，状态为一致（`replacement.log`）。未放宽判据。

## 回归范围

- 改前模板测试 226 项通过。文件、焦点、保存与重开等边界及自动、多文件套用合计 72 项通过，180 项未选中。画布、导入、颜色和主题边界 82 项通过。两份帮助已同步，帮助测试 48 项通过。各轮存在重叠，数量不累加。
- 以本次改动清单运行 `scripts/select_test_gate.py --files`，分组执行。共用控件和主题组 354 项通过。模板及样式集成组选测初次发现两个 QSS 作用域失败，收窄选择器后同组选测 `584 passed, 19 warnings in 86.87s`。未改作用域检查或白名单。交互入口不变，已核对 `hints.py` 和 `quickref.py`。
- 未跑全量测试。画布取样模块只增加取色，未改拖动或页面切换，未跑目录关联的 `first_pan` 和 `section_switch` 性能基准。Windows Full / Lite 打包版未验收。
