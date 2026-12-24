---
id: disabled-icon-color-from-theme-not-palette
status: active
owners: [codex, claude]
keywords: [qtawesome, color_disabled, QPalette, disabled icon, theme switch, graphite, macOS]
paths:
  - mf4_analyzer/ui_kit/themed_icon.py
  - mf4_analyzer/ui_kit/stylesheet.py
checks:
  - "pytest tests/ui_kit/test_themed_icon_sites.py -q"
tests:
  - tests/ui_kit/test_themed_icon_sites.py
---

# 禁用图标的颜色取自主题，不取自当前 QPalette

Trigger: 禁用按钮看起来是空的，或者在切换主题的过程中生成图标、读取 `QApplication.palette()`。

Past failure: 以「夜曲」启动、再切到「浮光」后，频响页禁用的「图表选项」按钮是空白的。
- 图标其实画了，颜色是 25% 的白，叠在浅底上看不见。
- qtawesome 没有收到 `color_disabled` 时，会在第一次生成图标时读 `QPalette.Disabled/Text`，并按「名字 + 参数」缓存到进程退出。
- 浮光不安装自己的 palette。切换事务先换样式、最后才换 macOS 原生外观，所以生成图标那一刻读到的仍是系统的深色 palette。切换结束后 palette 已经正确，事后检查看不出问题。

Rule: `load_stylesheet` 通过 `install_icon_defaults()` 把 qtawesome 的默认禁用色设成取主题色的函数。切换过程中要固化成像素或会被缓存的颜色，一律从 `themes.active` 取，不从 palette 取。

Verification: `test_disabled_glyph_ignores_a_stale_dark_palette` 装一个深色 palette 后量禁用图标的像素。真机复现必须以石墨启动（`TRACELAB_THEME=graphite`）再切到浅色；从浅色启动来回切换不会出现。
