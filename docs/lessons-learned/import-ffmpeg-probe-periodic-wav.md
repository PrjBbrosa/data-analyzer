---
id: import-ffmpeg-probe-periodic-wav
status: active
owners: [codex, claude]
keywords: [av, pyav, ffmpeg, wav, probe, demuxer, audio, EOFError]
paths: [mf4_analyzer/io/loader.py, tests/test_audio_loader.py]
checks:
  - "grep -n 'AUDIO_VIDEO_DEMUXERS' mf4_analyzer/io/loader.py"
tests:
  - ".venv/bin/python -m pytest tests/test_audio_loader.py -q"
---

# FFmpeg 内容探测会拒收严格周期的 WAV，按扩展名的 demuxer 重试一次

Trigger: 改 `DataLoader.load_audio_video`、升级 `av` / FFmpeg，或音频导入报
`av.error.EOFError` / `InvalidDataError`（「初始化读取器」阶段）而文件用别的播放器能打开。

Past failure: 2026-12-04 `.venv` 升到 PyAV 19.0.2（FFmpeg libavformat 63）后，
`av.open(path)` 对 1 kHz @ 48 kHz、-12 dBFS（幅值 0.25）的 16-bit PCM WAV 抛 `EOFError`：
FFmpeg 的内容探测把严格周期的样本误判成了别的格式。幅值 0.5、997 Hz、噪声都正常，
`av.open(path, format='wav')` 全部能开。现有单测的信号恰好幅值 0.5，没发现；全量里
`test_load_one_registers_wav_as_audio_source_with_fs` 红了两天才被分诊出来。
现场的声级校准器 / 信号发生器标定音正是这种文件。

Rule: 先按默认方式探测（扩展名标错的文件仍按字节内容解码）；探测抛
`av.error.FFmpegError` 且扩展名在 `AUDIO_VIDEO_DEMUXERS` 里时，用 `format=` 重试**一次**；
重试也失败就抛**探测的原始错误**。不要改成「总是强制格式」，也不要吞异常。
新增媒体扩展名时同时补 `AUDIO_VIDEO_DEMUXERS`。写音频回归用例时，至少有一条
严格周期、整周期的低幅值正弦。

Verification: `.venv/bin/python -m pytest tests/test_audio_loader.py -q`
（`test_load_audio_video_opens_strictly_periodic_calibration_tone` 在修复前红；
`test_load_audio_video_format_fallback_is_one_retry_and_keeps_original_error` 钉住只重试一次、
保留原始错误、未知扩展名不盲试）。
