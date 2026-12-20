---
id: curve-hover-real-mouse-path
status: active
owners: [codex]
keywords: [pyqtgraph, MouseMove, drag, hover, mouseRateLimit]
paths: [mf4_analyzer/ui/pg_canvas/curve_hover.py]
checks: [git diff --check]
tests: [tests/ui/test_curve_hover_remark.py]
---

# 曲线标注要按实际鼠标路径和事件限流验证

Trigger: 调整悬停预览、单击与拖动判定、场景事件优先级时。

Past failure: 测试直接把鼠标移到文字中心，漏掉了移向文字边缘途中切到邻点的情况。关闭 pyqtgraph 移动限流后，拖动测试通过，默认 100 Hz 下快速拖动 8 px 却产生了单击。原地按下时增大搜索半径会改选邻峰，路径中提前返回还会留下旧坐标。只测贴顶的 × 和直接跳到按钮中心，也漏掉了普通标签斜向移动时 × 消失、从重叠角拖动会误删。

Rule: 冻结亮起时的样本和触发位置，按下不重新取点，提交前核对身份。分步移向读数左右两端，沿线停住后验证最新位置会自行重查。覆盖点边缘微移和弯折路径。逐像素从普通标签中央移到 ×，再越过并返回。移动保护区不能成为点击区，文字框重叠角归拖动。保留默认限流的短拖与正常平移对照，验证待确认单击期间的另一次点击和失焦。窗口内事件测试要同时检查标注数量和 FFT 选源副作用。

Verification: 运行 tests/ui/test_curve_hover_remark.py，用 Cocoa 和 Windows Qt 真实定时器核对原地点击、已有标注、移向正文、停滞和短拖。
