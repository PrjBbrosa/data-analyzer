# 双游标悬停预览画吸附圆 Plan（2026-12-05）

> 状态：2026-12-05 已实施并提交。T1–T3 完成。T4 结果：focused 用例 1498 passed；有 3 条 `test_overlay_grid_ticks` 红，在 HEAD 版 `cursor.py` 上单独跑同样红，属于既有问题。修复前把新用例去掉 fix 跑过，确认它会红。Cocoa（dpr 2）下 `grab()` 截图确认：悬停吸附时两行都画通道色空心圆，按住 Alt 自由停放时不画。

## 1. 问题

双游标模式下，跟随鼠标的悬停预览虚线不画空心圆。只有点击放下 A/B 之后才出现圆。
用户在点下之前看不出这一下会不会吸到测量点。

根因：`cursor.py` 的 `_render_hover` 在双游标分支里只调用 `_snap_cursor_x`，并移动
`_cursor_line_items`，不计算取样点，也不画圆。双游标的圆只由 `_sync_dual_sample_markers`
根据已放下的 `_ax` / `_bx` 绘制。`set_dual_cursor_mode(True)` 又通过
`_retire_single_cursor_markers` 收掉了单游标悬停的那组圆（`_native_sample_markers`）。
`2026-12-05-cursor-snap-and-keyboard-step-plan.md:39` 约定了悬停与放置走同一个吸附函数、
A/B 处画圆，但没有约定悬停预览要不要画圆，看守用例也就没有覆盖这一点。

## 2. 决策

| # | 主题 | 决定 | 放弃的方案 |
|---|---|---|---|
| D1 | 画圆规则 | 悬停预览和 A/B 用**同一条规则**：在吸附后的 x 上按 `exact_measured` 逐通道判断，只给精确落在测量点上的通道画圆。有圆表示点下去会吸到该点；没圆表示会落在指针处，差值会带 `≈` | 照搬单游标的「最近测量点」规则：会出现预览有圆、点下却没圆的情况，误导用户（用户 2026-12-05 选定 D1） |
| D2 | 用哪组 marker | 复用 `_native_sample_markers`，即「悬停那组圆」。单游标和双游标不会同时悬停，生命周期也一样：收起入口仍只有 `_retire_single_cursor_markers` 一个（覆盖切单/双、关游标、`reset_cursor_state`、`restore_placement`、`hide_live_cursor_items`） | 新开第三组 `_dual_hover_markers`：要多一个归属名和一处收起入口，却没有收益 |
| D3 | 圆的规则只写一处 | 把 `_sync_dual_sample_markers` 里「对一组 x 求精确命中」的循环抽成 `_exact_sample_rings(xs)`，A/B 与悬停共用 | 两处各写一份 |
| D4 | Custom-X / Option·Alt | Custom-X 不画（与 A/B 一致）。按住 Option/Alt 时虚线落在指针处，通常不命中测量点，自然不画圆 | — |
| D5 | 显示开关 | 「吸附点圆圈」开关已经覆盖 `_native_sample_markers`，不用另接 | — |

点击放下 A/B 后，悬停圆和 A/B 圆会画在同一个位置，样式也相同，所以视觉上没有差别，不做额外去重。

## 3. Task

### T1 代码（`mf4_analyzer/ui/pg_canvas/cursor.py`）

- 新增 `_exact_sample_rings(xs)`：如果是 Custom-X，或者 xs 中没有有限值，返回 `[]`；
  否则对每个可见通道、每个 x 读 `exact_measured`，返回 `(key, t, value, color)` 列表。
- `_sync_dual_sample_markers` 改为调用该函数。
- `_render_hover` 的双游标分支在移动虚线之后调用
  `self._sync_native_sample_markers(self._exact_sample_rings([x]))`。
- 不新增状态，不改动 `_owned_names` / `_delegate_names`，状态归属白名单不扩大。

### T2 测试（`tests/ui/test_pg_timedomain_canvas.py`）

新增 `test_dual_cursor_hover_previews_rings_where_a_click_snaps`：

- 悬停在 MF4 测量行 1 附近：MF4 那一行画圆 (1, 10)。CSV 在 x=1 也是测量点，所以 CSV 行同样画圆。
- 按住 Alt 悬停在 1.8：虚线落在指针处，两行都不画圆。
- 关闭「吸附点圆圈」开关：隐藏；重新打开：恢复。
- 点击放下 A 之后，悬停圆仍然存在，与 A 圆重合。
- `set_dual_cursor_mode(False)` / `hide_live_cursor_items` / `set_cursor_visible(False)`：圆被收起。

### T3 文档

- `mf4_analyzer/help/time-domain-guide.html` 的游标段：在「双游标只在 A/B 精确命中测量点的通道画圆」之后补一句「悬停虚线吸到测量点时预先画同样的圆」。
- `mf4_analyzer/ui/quickref.py` 的双游标行：补一句「悬停虚线吸到点时预先画圆」。
  该行不超过 160 字，由 `test_quickref` 看守。

### T4 验证

- Owner 用例：`tests/ui/test_pg_timedomain_canvas.py -k "cursor or ring or snap"`，并按
  `scripts/select_test_gate.py --files` 选出的 owner 用例跑，包括 quickref / help 相关用例。
- 边界护栏：`test_pg_canvas_backref_invariants.py`（归属不变）、
  `test_no_lambda_signal_connections.py`。
- 真机：在 Cocoa 下开双游标悬停，截图确认圆出现在吸附点上，按住 Option 时消失
  （offscreen 不能当视觉验收）。
- 性能：悬停每个通道只多做一次 `exact_measured` 查询（searchsorted 级），
  与单游标悬停的开销相当。本轮不跑 `benchmark_timedomain_interaction`，理由：热路径新增的
  是 O(通道数·log n) 的查询，与单游标悬停已有路径同量级。
