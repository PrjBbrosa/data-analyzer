---
id: import-target-and-interrupted-restore
status: active
owners: [codex]
keywords: [ImportCoordinator, target_state, transfer_target, end_restore, UltraView]
paths: [mf4_analyzer/ui/main_window/import_coordinator.py, mf4_analyzer/ui/main_window/_project_io_mixin.py, mf4_analyzer/ui/main_window/wwt_import_coordinator.py, mf4_analyzer/ui/main_window/window.py, mf4_analyzer/ui/view_state.py]
checks: []
tests: [tests/ui/test_import_registration_contract.py, tests/ui/test_project_replacement_contract.py]
---

# 异步导入须核对接收对象与工程恢复终态

Trigger: 修改导入排队、View 原位替换、工程恢复中断或延迟关窗。

Past failure: 保留 UltraView 时新空页复用了旧 ID，迟到导入挂到了新页。工程恢复中断时，保护期内的修改标记被忽略，异常返回也可能保留有效请求和未完成的保存目标。

Rule: 提交时记录实际 View，重排后按对象核对。部分关闭重置原位、热图或 WWT 接管空页时，校验通过后、发信号前用 `transfer_target` 同时移交活动和排队请求。最后来源关闭仍让旧请求失效。用恢复是否完成判断工程接收结果，中断要解绑保存目标，退出恢复保护后再标记留存来源。延迟关窗复核确认后的新变化，会话重置须清掉旧确认。取消关窗只允许新请求。

Verification: 运行两份定向测试，覆盖同 ID 替换、重排、接管及拒绝、排队、部分恢复后的取消和异常、修改计数复用、关闭提示及原件字节不变。
