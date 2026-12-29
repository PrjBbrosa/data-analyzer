---
id: undo-toast-must-end-with-the-next-operation
status: active
owners: [codex, claude]
keywords: [toast, undo, 撤销, 提示条, prototype, 原型, mocked toast]
paths:
  - mf4_analyzer/ui/widgets/toast.py
  - mf4_analyzer/ui/main_window/time_align_coordinator.py
checks:
  - "grep -n '_drop_undo\\|dismiss_action' mf4_analyzer/ui/main_window/time_align_coordinator.py"
tests:
  - "tests/ui/test_time_align_flow.py -k 'undo_offer or newer_message or bottom_bar'"
---

# 撤销提示条要随下一步操作收起

Trigger: 用 `window.toast(..., actions=(("撤销", undo),))` 提供撤销，或照 HTML 原型实现一块界面。

Past failure: 两点对齐的撤销提示固定停留 8 秒。用户重新对齐、切 View、点「绘图」后它仍在，还盖住横坐标标题，看起来像“不消失”。用例夹具把 `w.toast` 换成了记录器，只断言过按钮文字，所以全绿。同一次交付的验收记录写了“对照原型”，实际只核对了功能状态，规格里也没有写样式。

Rule: 撤销的有效期到用户的下一步操作为止，不只看时间。提供撤销的一方保存回调，下一步操作开始时用 `Toast.dismiss_action(callback)` 收起；它只收自己那条，不会误关后来的提示。主窗口带按钮的提示放在底栏内。替换掉 `toast` 的夹具之外，至少留一条用真实提示条的用例。照原型实现时，规格要写明样式，验收要把真机截图和原型并排逐项比。

Verification: 跑 frontmatter 里的用例；改样式后用 `scripts/probe_time_align.py --theme precision_light` 和 `--theme graphite` 在 Cocoa 截图，与原型对照。
