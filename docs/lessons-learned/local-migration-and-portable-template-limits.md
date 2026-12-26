---
id: local-migration-and-portable-template-limits
status: active
owners: [codex]
keywords: [view-template, migration, qsettings, channel-config, import]
paths: [mf4_analyzer/ui/view_template_store.py, mf4_analyzer/ui/view_template_transfer.py]
checks: []
tests:
  - tests/ui/test_view_template_store.py::test_unbounded_local_migration_edits_and_reopen
  - tests/ui/test_view_template_apply.py::test_upgrading_legacy_template_through_manager_survives_reopen
  - tests/ui/test_view_template_transfer.py::test_transfer_limits_explain_both_import_and_export
---

# 区分本机历史配置和外部模板的限制

Trigger: 迁移本机配置、复用导入校验或新增可选设置。

Past failure: 用外部模板的数量和长度限制读取旧键，合法的历史配置被藏在未解析列表里。首次保存还会把旧格式原样带进新键。只测正常记录的读取，漏掉了管理窗口无法补录和再次打开的问题。

Rule: 本机记录和外部文件分别校验数量与长度。保留未知记录并说明原因。迁移还要能识别早期版本已经写入新键的旧格式。

Verification: 分别从旧键和混合格式的新键开始，覆盖超限、补录、保存、重开、旧键不变及外部文件仍拒绝超限。
