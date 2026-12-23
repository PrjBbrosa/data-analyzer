"""Checks shared by the analysis View tests."""


def assert_controls_show_view(window, section):
    """The parameter controls and the View they show hold the same request."""
    from mf4_analyzer.ui.analysis_view_bridge import requested_params_from_context

    state = window._analysis_state_for_capture(section)
    shown = requested_params_from_context(window._analysis_ctx(section), state)
    assert shown == state.params, {
        key: (state.params.get(key), shown.get(key))
        for key in {*shown, *state.params} if shown.get(key) != state.params.get(key)
    }


def set_view_params(window, section, params):
    """Give the shown View these parameters. Computing reads them from there."""
    state = window._analysis_state_for_capture(section)
    state.params = dict(state.params, **params)


def edit_params(window, section, params):
    """Set controls and commit them to the View, as an edit does."""
    window._analysis_ctx(section).apply_params(dict(params))
    assert window._sync_active_analysis_params(section) is not None
