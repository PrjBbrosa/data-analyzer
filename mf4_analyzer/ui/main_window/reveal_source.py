"""Read-only source checks shared by the Time and FFT reveal paths."""

from ...io.channel_frame import frame_for_column_reads, is_pandas_dataframe
from ...render_profile import source_revision_for
from .heatmap_targets import heatmap_source_revision


def source_facts(fd, channel):
    """Return None if a source version cannot be checked without loading data."""
    if fd is None or getattr(fd, "source_closed", True):
        return None
    revision = heatmap_source_revision(fd, channel)
    if revision[-1] is None:
        return None
    if channel in fd.logical_channels:
        return revision
    if channel in fd.logical_hidden:
        return None
    if fd.is_native:
        return revision
    data = fd.data
    # In particular, do not accidentally materialize a lazy ZOH ChannelFrame.
    if not is_pandas_dataframe(data) or channel not in data.columns:
        return None
    column = frame_for_column_reads(data)[channel]
    if column.ndim != 1 or fd.time_array is None:
        return None
    values = column.to_numpy(copy=False)
    if values.ndim != 1 or values.dtype.kind not in "fiub":
        return None
    # A fresh pandas view can have a different Python id each time. Compare
    # the backing storage plus existing bounded mutation probes instead.
    return revision + (fd.fs, values.ctypes.data, values.strides,
                       source_revision_for(fd.time_array, values)[3:])
