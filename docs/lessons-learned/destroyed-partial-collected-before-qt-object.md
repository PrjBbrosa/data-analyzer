---
id: destroyed-partial-collected-before-qt-object
status: active
owners: [codex, claude]
keywords: [destroyed, functools.partial, gc, 段错误, partial_vectorcall, PyQtSlotProxy, 标注, RemarkLabel]
paths:
  - mf4_analyzer/ui_kit/qt_lifecycle.py
  - mf4_analyzer/ui/pg_canvas/remarks.py
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui_kit/test_destroyed_hooks.py tests/ui/test_pg_timedomain_remarks.py"
tests:
  - tests/ui_kit/test_destroyed_hooks.py
  - tests/ui/test_pg_timedomain_remarks.py
---

# 不要把 partial 直接连到 destroyed

Trigger: 需要在 Qt 对象销毁时做清理，并给回调带上参数。

Past failure: 标注标签写了 `text.destroyed.connect(partial(...))`。标签、标注字典和这个 partial 在同一个
引用环里，垃圾回收先清空 partial，再析构 C++ 对象，析构发出 `destroyed`，又去调用已清空的 partial，
进程段错误。原生栈顶是 `partial_vectorcall`，下面是 `PyQtSlot::call` 和 `~QObject`。是否崩溃取决于
回收时机：2026-12-20 写入，到 12-21 一次无关的布局改动后才在单独运行该测试文件时稳定出现。

Rule: 用 `ui_kit.qt_lifecycle.on_destroyed(obj, callback)`，它让回调在触发前始终可达。回调不能强引用
`obj`；持有者能到达 `obj` 时传 `weak_bound(self.method)`。

Verification: 两份测试都通过；`test_no_partial_is_connected_to_destroyed_directly` 扫描全包。
