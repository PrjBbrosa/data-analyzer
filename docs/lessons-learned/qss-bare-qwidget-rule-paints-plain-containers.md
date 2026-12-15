---
id: qss-bare-qwidget-rule-paints-plain-containers
status: active
owners: [codex, claude]
keywords: [QWidget, WA_StyledBackground, QSS, 速查, quickref, 深色, graphite, 底色块, popup]
paths: [mf4_analyzer/ui/quickref_panel.py, mf4_analyzer/ui_kit/resources/qss/base/surfaces.qss]
checks:
  - ".venv/bin/python -m pytest tests/ui/test_quickref_theme.py -q"
tests: [tests/ui/test_quickref_theme.py]
---

# 全局的裸 QWidget 规则会盖住浮层里的普通容器

Trigger: 浮层、卡片或对话框里出现成条的底色块，常常只在深色主题看得见；给一个
普通 `QWidget` 容器设了 `WA_StyledBackground False`，颜色照样画出来。

Past failure: 操作速查的每一行是一个无名 `QWidget`。`base/surfaces.qss` 的
`QWidget { background-color: … }` 命中它，Qt 在 polish 时对类名恰好是 `QWidget`
的控件重新打开 `WA_StyledBackground`，构造时关掉的设置被覆盖。浅色主题下面板底色
和卡片都是白色，看不出来；石墨主题下每行盖成深色，而面板文字还是给白底配的深灰。

Rule: 自带样式表的浮层里，只用来排版的 `QWidget` 容器要给 objectName，并在浮层样式表
里写 `QWidget#名字 { background: transparent; }`。不要指望 `WA_StyledBackground False`。
判定看绘制出来的像素，在两个主题下都看。

Verification: `pytest tests/ui/test_quickref_theme.py`（子进程里按浅色、石墨两种启动
主题各切换一次，取样每一行和卡片底色）。
