---
id: theme-repaint-widget-caches
status: active
owners: [codex]
keywords: [theme, palette, QSS, graphite, cache, UltraView, selection indicator]
paths:
  - mf4_analyzer/ui_kit/theme_runtime.py
  - mf4_analyzer/ui_kit/widgets/selection_indicator.py
  - mf4_analyzer/ui/chart_stack/ultraview/canvas_host.py
checks:
  - "Compare cold and hot captures at the same geometry and device pixel ratio"
tests:
  - tests/ui_kit/test_theme_live_binding.py
  - tests/ui_kit/test_theme_hot_switch.py
---

# Refresh Widget-Owned Caches When The Theme Changes

Trigger: A theme change affects a custom painter, a palette, or a pre-rendered image.

Past failure: The UltraView board still painted its previous background after a switch. The painter used live colors, but the cached pixmap was keyed by size and device pixel ratio. Selection plates also retained construction-time colors when the page controller predated a switch but its plate first appeared later.

Rule: Trace each color through to the object that paints it. Rebuild cached visual values from current tokens, or include theme in the cache key. For deferred painters, resolve the current style on first creation and recreation as well as during live refresh. Preserve widget state and the input and layout contracts while replacing the cached appearance.

Verification: Use the live-binding AST check for import-time values. Compare actual cold and hot widget pixels after preloading a hidden page, switching themes in both directions and visiting the page for the first time. See `test_first_visit_to_preloaded_fft_after_switch`.
