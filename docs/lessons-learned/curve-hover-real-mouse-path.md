---
id: curve-hover-real-mouse-path
status: active
owners: [codex]
keywords: [pyqtgraph, MouseMove, drag, hover, mouseRateLimit, TouchBegin, MouseButtonDblClick]
paths: [mf4_analyzer/ui/pg_canvas/curve_hover.py]
checks: [git diff --check]
tests: [tests/ui/test_curve_hover_remark.py]
---

# 曲线标注要按实际鼠标路径和事件限流验证

Trigger: 调整悬停预览、单击与拖动判定、场景事件优先级时。

Past failure: 测试直接把鼠标移到文字中心，漏掉了移向文字边缘途中切到邻点的情况。关闭 pyqtgraph 移动限流后，拖动测试通过，默认 100 Hz 下快速拖动 8 px 却产生了单击。原地按下时增大搜索半径会改选邻峰，路径中提前返回还会留下旧坐标。只测贴顶的 × 和直接跳到按钮中心，也漏掉了普通标签斜向移动时 × 消失、从重叠角拖动会误删。直接发送 Leave 漏掉了松开后经过固定横轴时画布提前取消待确认单击的情况。松开后一律等满双击间隔，触摸开始、手势边界或滚轮就可能丢掉已变实心的点。

Rule: 冻结亮起时的样本和触发位置，按下不重新取点，提交前核对身份。分步移向读数左右两端，沿线停住后验证最新位置会自行重查。覆盖点边缘微移和弯折路径。逐像素从普通标签中央移到 ×，再越过并返回。移动保护区不能成为点击区，文字框重叠角归拖动。保留默认限流的短拖与正常平移对照，验证待确认单击期间的另一次点击和失焦。从实心点分步移过相邻行、固定横轴再离开，等真实定时器结束，核对原样本只写入一次。只在 Qt 仍可能判为双击时等待。按两轴分别核对系统距离，跨界立即提交，滚轮先提交再滚动。双击以第一次入口分流。

Verification: 运行 tests/ui/test_curve_hover_remark.py，用 Cocoa 和 Windows Qt 真实定时器核对原地点击、已有标注、移向正文、停滞和短拖。松开后夹入触摸、手势边界和滚轮，核对临界距离、折返时标注数与 FFT 选源、读数边缘双击、× 移出保护。注入事件和触控板实测分开记录。
