# 2026-12-06 既有红修复：Cocoa 真机前后对比

- 对应计划：`docs/analyzer/plans/2026-12-06-full-suite-known-red-triage-plan.md` Task 8b（QSS 色值棘轮）/ 8c（FRF「异采样」行高）。
- 采集：`scripts/capture_known_red_visual.py`，macOS Cocoa 平台（非 offscreen），dpr 2.0，三张图的窗口都已 exposed。
  与 `app.main` 相同的样式装配：`apply_global_chart_font` + `Fusion` + `load_stylesheet`。
- 改前：`HEAD 8cd9c4ed` 的独立 worktree；改后：同一 HEAD 上的工作区（本批未提交改动）。
- 每张 `*_side.png` 左边是改前，右边是改后（洋红是拼接底色，弹层四角透明处也显示为洋红）。
- 数值：`compare.json`（PNG 哈希、改变的像素数和占比、最大通道差、改变区域外接框，单位为设备像素）。

| 画面 | 改了什么 | 结果 |
| --- | --- | --- |
| 游标设置弹层 `cursor_popover_side.png` | 8 个新色值里的 7 个都在这里：选项边框 `#dce5ef→#dde5f0`（dE 0.6）、勾选底色 `#edf4ff→{{VIEW_MENU_SELECTED_BG}}`（同值）、勾选边框 `#bed3f6→#bfd4f8`（dE 0.6）、勾选文字 `#2455ac→{{VIEW_MENU_CURRENT_TEXT}}`（dE 4.7）、悬停/焦点边框 `#7d9cd5→#93b4ef`（dE 8.9）、说明文字 `#52657a→#556378`（dE 1.8）、圆圈图标 `#168b81→#007d65`（dE 10.4） | 4.1% 像素有变化，最大通道差 28/255；肉眼几乎看不出，圆圈图标略偏绿，焦点边框略浅 |
| 状态栏取消按钮 `status_cancel_side.png` | 文字 `#1f3b5b→#2a3f5b`（dE 3.6） | 2.0% 像素变化，最大通道差 11/255，看不出 |
| FRF 参数卡 `frf_card_side.png` | 「异采样」行放到 32 px 外壳里 | 卡片高 846→874 设备像素（+14 逻辑像素 = 32−18）；该行与上下行的间距同为 36 px，标签与复选框垂直居中对齐 |

色值合并规则依 `docs/analyzer/specs/2026-08-15-qss-consolidation-spec.md` §3.3：dE ≤ 1.0 的直接并入簇内常用写法；
其余 5 个没有 dE ≤ 1.0 的邻居，并入语义对应的既有 token 或最近的既有写法。`MAX_DISTINCT_HEX_LITERALS` 保持 208，没有调高。
