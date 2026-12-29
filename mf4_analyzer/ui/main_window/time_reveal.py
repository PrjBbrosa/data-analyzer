"""Short-lived departure facts for the two mounted Time panes."""
from copy import deepcopy
from dataclasses import dataclass
from weakref import ref

from ..time_xaxis import CustomXAxisSpec, CHANNEL_MODE, EXACT_SOURCE
from .reveal_source import source_facts


def _source_facts(files, state):
    """Read metadata and bounded probes only. Never materialize a lazy series."""
    keys = list(state.checked)
    axis = CustomXAxisSpec.from_axis_opts(state.axis_opts.get("x_axis"))
    if axis.mode == CHANNEL_MODE:
        if axis.resolver == EXACT_SOURCE:
            keys.append((axis.source_fid, axis.channel))
        else:
            keys.extend((fid, axis.channel) for fid in dict.fromkeys(k[0] for k in state.checked))
    result = []
    for fid, channel in keys:
        fd = files.get(fid)
        revision = source_facts(fd, channel)
        if revision is None:
            return None
        result.append((fid, channel, fd.short_name, fd.channel_units.get(channel), revision))
    return result


@dataclass(frozen=True)
class TimePicture:
    owner: ref
    canvas: ref
    intent: tuple
    sources: list
    revision: int

    @staticmethod
    def _intent(state):
        return (state.attached_file_ids, state.checked, state.hidden_channels, state.colors,
                state.plot_mode, state.overlay_primary, state.axis_opts, state.time_filter,
                state.curve_bindings, state.hidden_curve_binding_ids, state.chart_appearance,
                state.xlim, state.ylims, state.time_alignment)

    @classmethod
    def capture(cls, files, state, canvas):
        if not state.checked or state.curve_bindings or not canvas.has_plotted_result():
            return None
        facts = _source_facts(files, state)
        if facts is None:
            return None
        return cls(ref(state), ref(canvas), deepcopy(cls._intent(state)), facts,
                   canvas.cursor_data_revision())

    def matches(self, files, state, canvas):
        return (self.owner() is state and self.canvas() is canvas
                and canvas.has_plotted_result()
                and canvas.cursor_data_revision() == self.revision
                and self.intent == self._intent(state)
                and self.sources == _source_facts(files, state))
