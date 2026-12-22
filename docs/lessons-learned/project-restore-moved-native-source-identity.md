---
id: project-restore-moved-native-source-identity
status: active
owners: [codex, claude]
keywords: [source_revision, source_changed, stable_source_id, PhysicalKey, MF4, 来源已变化, 移动工程, 旧工程]
paths:
  - mf4_analyzer/io/native_signal_store.py
  - mf4_analyzer/io/channel_edit_log.py
  - mf4_analyzer/ui/main_window/_project_io_mixin.py
  - tests/fixtures/projects/
checks:
  - "TMPDIR=/tmp QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python -m pytest -q tests/ui/test_legacy_project_samples.py tests/test_channel_edit_log.py"
tests:
  - tests/ui/test_legacy_project_samples.py
  - tests/test_channel_edit_log.py
---

# 工程换文件夹后，不能把“路径变了”当成“来源变了”

Trigger: 修改 MF4 原采样率来源的标识、派生通道的校验，或给工程文件新增任何“内容指纹”字段。

Past failure: `NativeSignalStore.revision` 和物理通道标识都把来源文件的绝对路径算了进去，派生通道
保存时又记下了这个标识。工程和 MF4 一起移到别的文件夹后，内容没变，派生通道却被判为“来源已变化”
而丢弃，View 里对它的引用也一起删掉。已有用例都在原目录里保存、原目录里重开，所以一直没有发现；
2026-12-22 用旧版代码写出的工程样本在新目录打开时才暴露。

Rule: 写进工程的标识如果包含路径，恢复时要用工程里记录的旧路径重算一次再比较（`rebase_moved_edits`）。
内容一致就接受，并改写成新路径的标识，否则再保存一次又会失效；内容不同仍然拒绝。保存重开的用例至少
有一条换目录打开。

Verification: `test_moved_mf4_keeps_its_derived_channels_but_changed_content_does_not` 同时覆盖
“移动后保留”和“内容变了仍拒绝”；`test_legacy_project_samples.py` 覆盖格式 4–9 换目录打开并保存两轮。
