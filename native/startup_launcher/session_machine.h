#pragma once

#include <string>

enum class SessionApply {
    Applied,
    IgnoredTerminal,
    AlreadyHidden,
};

struct SessionState {
    // Position inside the weekly batch, not in the full tip table.
    int opening_index = 0;
    int tip_count = 20;
    int tip_batch = 0;
    bool presented = false;
    bool hidden = false;
    bool finish_requested = false;
    bool direct_runtime = false;
    std::string stage = "preparing";
    bool slow = false;
    bool stage_seen = false;
    int screen_x = 0;
    int screen_y = 0;
    int screen_w = 0;
    int screen_h = 0;
    std::string hidden_reason;
    long long animation_origin_ms = -1;
    int present_count = 0;
};

SessionApply session_present(SessionState& state, int x, int y, int w, int h, long long now_ms);
SessionApply session_stage(SessionState& state, const std::string& stage, bool slow);
SessionApply session_finish(SessionState& state);
SessionApply session_hide(SessionState& state, const std::string& reason);
SessionApply session_dpi(SessionState& state, int x, int y, int w, int h);
SessionApply session_present_failed(SessionState& state);
// EOF hides even when finish was requested. A second EOF does not replace the reason.
SessionApply session_pipe_eof(SessionState& state);
// Hide only after a stage arrived and finish has not been requested.
SessionApply session_handover_timeout(SessionState& state);
int session_tip_index(const SessionState& state, long long visible_elapsed_ms);
