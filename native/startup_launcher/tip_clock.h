#pragma once

// Weekly batch for a local calendar date. Weeks start on Monday.
// Same rule as tip_batch_for_date in startup_visual_contract.py. -1 if invalid.
int tip_batch_for_date(int year, int month, int day, int batch_count);

// Tip rotation from the first successful present. One opening index per session.
int tip_index_for_elapsed(int initial_index, long long visible_elapsed_ms, int count, int interval_ms);

// 1 when the slow-start line should replace the stage line.
int slow_status_active(long long visible_elapsed_ms, int slow_flag, int slow_after_ms);
