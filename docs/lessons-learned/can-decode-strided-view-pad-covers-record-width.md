---
id: can-decode-strided-view-pad-covers-record-width
status: active
owners: [codex, claude]
keywords: [can, dbc, numpy, strided view, np.ndarray buffer, padding, msg.length, vectorised decode]
paths: [mf4_analyzer/io/can_decode.py]
checks:
  - "grep -n 'max(64, widest, longest)' mf4_analyzer/io/can_decode.py"
tests:
  - tests/test_can_decode.py::test_message_longer_than_the_padding_matches_cantools
---

# 向量化 CAN 解码：步长视图的补齐要盖住记录宽度，不只是帧宽

Trigger: 改 `can_decode.decode_can_columns` 的 payload 补齐、`_MessageFrames` 的
`np.ndarray(..., dtype=(np.void, width), buffer=..., strides=(1,))` 记录视图，或任何
「从每个起点切一段固定宽度」的 numpy gather。

Past failure: 补齐长度按**帧**算（`max(64, 最长帧) + 8`），而记录视图的宽度是 DBC 的
`msg.length`。DBC 声明 128 字节、实际帧只有 8 字节时，视图需要
`payload.size + 128` 字节的缓冲。症状随帧数变化，看起来像两个 bug：帧少时
`np.ndarray` 构造抛 `ValueError: strides is incompatible with shape...`（记录数算成 ≤0），
帧多时构造成功、取下标时抛 `IndexError: index 1552 is out of bounds`。cantools 逐帧
路径对短帧补 `0xFF`，照常解出信号，所以旧路径看不出问题。

Rule: 固定宽度的记录视图，补齐量取「所有可能的记录宽度」的上限：这里是
`max(64, 最长帧, 日志里出现的报文中最大的 msg.length) + 8`。新加的记录宽度来源（别的
协议、别的 DBC 字段）也要并进这个上限。测试要同时覆盖「很少行」和「很多行」，两种失败的
异常类型不同。

Verification: `.venv/Scripts/python.exe -m pytest tests/test_can_decode.py -q -k padding`
（1、2、200 帧三档，与 `_decode_blf_with_dbc` 逐位比较）。
