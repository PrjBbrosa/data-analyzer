---
id: can-dbc-parse-files-separately-key-by-frame
status: active
owners: [codex, claude]
keywords: [can, dbc, cantools, add_dbc_file, GenSigStartValue, Incompatible DBC attribute definition, multi dbc, extended frame, frame key, DbcSet, DbcConflictError]
paths: [mf4_analyzer/io/dbc_set.py, mf4_analyzer/io/blf_format.py, mf4_analyzer/io/can_decode.py, mf4_analyzer/io/can_columns.py, mf4_analyzer/io/asc_can_format.py]
checks:
  - "! grep -rn 'add_dbc_file' mf4_analyzer --include=*.py | grep -v 'io/dbc_set.py'"
  - "grep -n 'raise_for_conflicts' mf4_analyzer/io/can_decode.py mf4_analyzer/io/blf_format.py"
tests:
  - tests/test_can_multi_dbc.py
  - tests/test_import_process.py::test_can_log_complementary_dbcs_decode_through_real_children
---

# 多份 DBC 逐个解析、按帧身份建索引，别交给 cantools 合并

Trigger: 改 DBC 装载、候选探测、CAN 解码分组或帧读取；用户报「选两份 DBC 就打不开 /
初始化读取器内部错误」，日志里有 `Incompatible DBC attribute definition`；或升级 cantools。

Past failure: 2026-12-10，整车 DBC 与台架 DBC 报文毫无交集，单独都能用，一起选就失败。
cantools 45.2.0 起 `Database.add_dbc_file` 会合并数据库级属性定义，两份文件同名属性
（`GenSigStartValue` 一个 INT、一个 FLOAT）类型不同就整次拒绝。之前的提速把探测挪进扫描子进程，
这个异常还连带丢掉已读出的扫描摘要，界面只显示内部错误。同一套合并还有两处静默错：
cantools 的 `get_message_by_frame_id` 不分标准帧和扩展帧，同号定义按加入顺序后者覆盖前者，
所以 R1/R2 的错值随文件顺序变化。

Rule:
- 每份 DBC 单独 `parse_dbc_file` 成一个 `Database`，由 `DbcSet` 按**帧键**（29 位 ID +
  扩展位，`frame_keys`）保存所有定义；不要再往同一个 `Database` 里 `add_dbc_file` 多份文件。
- 读帧、摘要直方图、抽样、探测、正式解码都用帧键，不用裸 ID；ASC 两条解析路径都要带出扩展标志
  （`123x`）。
- 日志里实际出现的帧键若有多个不同定义，或两条报文会产出同一个输出名，就在探测和解码**之前**
  抛 `DbcConflictError` 列出文件、报文和通道。不按文件顺序挑一个，也不合并成一列。完全相同的
  重复定义只算一种解释；日志里没出现的重号不影响导入。
- 候选 DBC 读不了只记在它自己的槽位（`dbc_probe_failure`），扫描和其他候选照常；子进程用
  `dbc_input_error` / `dbc_conflict` 码上报，GUI 说明文件和原因并允许重选。

Verification:
- `.venv/bin/python -m pytest tests/test_can_multi_dbc.py tests/test_can_decode.py tests/test_dbc_cache.py -q`
- `.venv/bin/python -m pytest tests/test_import_process.py -q -k "complementary or candidate_dbc_fails or dbc_choice_errors"`
- `.venv/bin/python -m pytest tests/ui/test_blf_open.py -q -k "unreadable or ambiguous or reselect"`
