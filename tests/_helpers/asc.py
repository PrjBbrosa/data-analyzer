"""Small ASC fixtures and an independent reader for legacy layout comparisons."""


def write_truncated_asc(path):
    path.write_text(
        "date Mon Jan 01 12:00:00 PM 2024\n"
        "base hex timestamps absolute\n"
        "no internal events logged\n"
        "Begin Triggerblock Mon Jan 01 12:00:00 PM 2024\n"
        "1.000000 1 123 Rx d 8 01 02 03 04 05 06 07 08\n"
        "1.010000 CANFD 1 Rx 123 1 0 8 8 01 02",
        encoding="ascii",
    )
    return path


def python_can_columns(path):
    from can.io import ASCReader
    from mf4_analyzer.io.can_columns import CanFrameColumns

    reader = ASCReader(str(path))
    frames, channels, extended = [], [], []
    try:
        for msg in reader:
            if msg.is_error_frame or msg.is_remote_frame:
                continue
            frames.append((float(msg.timestamp), int(msg.arbitration_id), bytes(msg.data)))
            channels.append(int(msg.channel))
            extended.append(bool(msg.is_extended_id))
    finally:
        reader.stop()
    return CanFrameColumns.from_frames(frames, channels=channels, extended=extended)
