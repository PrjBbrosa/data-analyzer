---
id: consumed-release-leaves-scene-press
status: active
owners: [codex, claude]
keywords: [pyqtgraph, GraphicsScene, eventFilter, clickEvents, mouseRelease, 标注, 第一次拖动, 跳动, rubber band]
paths:
  - mf4_analyzer/ui/pg_canvas/remarks.py
  - mf4_analyzer/ui/pg_canvas/annotations.py
  - mf4_analyzer/ui/pg_canvas/viewbox.py
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_canvas_contract.py -k remark"
  - "grep -rn 'clickEvents' mf4_analyzer/ui --include='*.py'"
tests:
  - tests/ui/test_canvas_contract.py
---

# 场景收到了按下，就必须也收到松开

Trigger: 在画布视口的 `eventFilter` 里处理鼠标按下或松开，并返回 `True` 吃掉其中一个。

Past failure: 标注模式放行左键按下，加完标注后吃掉松开。pyqtgraph 场景在按下时把事件记进 `clickEvents`，只在松开时清空。于是旧的按下一直留着，下一次拖动取 `clickEvents[0]` 当起点，画面先跳过“标注到新按下点”的整段距离（实测拖 40 px 走了约 376 px），第二次拖动才正常。四种画布都有。

同一处还有一个变体：移动 5 px 后场景已经开始拖动，标注却按 10 px 判定仍是单击。松开被吃掉后，框选的虚线框留在图上，时域的交互计数停在 1，曲线不再恢复精细显示。

Rule: 按下和松开要么都给场景，要么都不给。已经放行的按下，在吃掉松开之前要调用 `finish_scene_click(view, event)`：它先去掉这次单击或关闭虚线框，再把松开交给场景自己收尾。不要手工重置 `dragButtons`、`lastDrag`。

Verification: 发送真实的 `QMouseEvent` 到视口，不要直接调用处理函数。加标注后连续拖动两次，两次的位移都要等于指针位移。再测 5 到 9 px 的抖动，平移和框选两种模式都要测。
