"""Text fixtures with independently sized WinWert metadata and samples."""


def winwert_text(*, metadata_width=17, data_width=21, count=10,
                 names=("MotorTorqueActual", "Speed", "Pressure"),
                 units=("Nm", "rpm", "bar")):
    lines = ["WinWertASCIIDaten", "2026-12-02\tcapture.asc", "capture",
             "", "", "", "0.0005", "0", str(len(names))]
    for value in (count, 0):
        lines.append(f"{value:>{metadata_width}}" * len(names))
    for fields in (names, units):
        lines.append("".join(f"{field:>{data_width}}" for field in fields))
    for index in range(count):
        values = (index + 1, index + 20, index + 300)
        lines.append("".join(f"{value:{data_width}.6E}" for value in values[:len(names)]))
    return "\n".join(lines) + "\n"
