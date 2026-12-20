---
id: import-rollback-before-cache-cleanup
status: active
owners: [codex]
keywords: [rollback, _commit_prepared_files, navigator_order, cache, project save]
paths: [mf4_analyzer/ui/main_window/_project_io_mixin.py]
checks: [git diff --check]
tests: [tests/ui/test_import_registration_contract.py::test_persistent_cache_error_rolls_back_all_mat_groups]
---

# 导入回滚先撤销本次全部来源

Trigger: 修改多来源注册、展示、缓存清理或失败后的工程保存。

Past failure: 第二个 MAT 分组在展示和回滚时都无法清理缓存。第一次异常被覆盖，第一个分组残留，随后写入工程。

Rule: 先从文件映射移除本次新增的全部 fid 并恢复活动文件。分别清理导航、缓存和界面，记录清理错误，向调用方报告原始错误。

Verification: 让同一操作持续失败。核对旧文件、导航行、顺序、范围和修改标记，再另存并检查工程的实际来源。
