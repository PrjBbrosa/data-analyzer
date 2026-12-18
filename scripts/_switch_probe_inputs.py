"""Shared synthetic input and directed section route for GUI probes."""

import numpy as np
import pandas as pd


def make_csv(path, points, channels, fs, *, eps=False):
    t = np.arange(points) / fs
    rng = np.random.default_rng(7)
    data = {"time": t}
    for i in range(channels):
        f = 3 + 2 * i
        data[f"ch{i}"] = (
            np.sin(2 * np.pi * f * t) * (10 + i)
            + 0.3 * rng.standard_normal(points)
        )
    if eps:
        # Motor speed run-up with 2nd/6th order torque ripple, so COT and
        # the spectrogram have real content to draw.
        rpm = np.linspace(600.0, 3000.0, points)
        phase = 2 * np.pi * np.cumsum(rpm / 60.0) / fs
        data["motor_speed"] = rpm
        data["motor_torque"] = (
            2.0 + 0.4 * np.sin(2 * phase) + 0.15 * np.sin(6 * phase)
            + 0.05 * rng.standard_normal(points)
        )
    pd.DataFrame(data).to_csv(path, index=False)


def section_circuit(sections):
    """Eulerian circuit over every directed pair, starting at sections[0]."""
    edges = {a: [b for b in sections if b != a] for a in sections}
    stack, path = [sections[0]], []
    while stack:
        v = stack[-1]
        if edges[v]:
            stack.append(edges[v].pop(0))
        else:
            path.append(stack.pop())
    return path[::-1]
