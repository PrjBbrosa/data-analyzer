#include "tip_clock.h"

int tip_batch_for_date(int year, int month, int day, int batch_count) {
    if (batch_count <= 0 || year < 1 || month < 1 || month > 12 || day < 1 || day > 31) {
        return -1;
    }
    // Days since 0001-01-01, a Monday. January and February belong to the
    // previous year here so the leap day comes last.
    long long y = month <= 2 ? year - 1 : year;
    int shifted = month <= 2 ? month + 9 : month - 3;
    long long days = y * 365 + y / 4 - y / 100 + y / 400 + (153 * shifted + 2) / 5 + day - 1 - 306;
    return static_cast<int>(days / 7 % batch_count);
}

int tip_index_for_elapsed(int initial_index, long long visible_elapsed_ms, int count, int interval_ms) {
    if (count <= 0 || interval_ms <= 0 || initial_index < 0 || initial_index >= count) {
        return -1;
    }
    long long elapsed = visible_elapsed_ms < 0 ? 0 : visible_elapsed_ms;
    long long steps = elapsed / interval_ms;
    long long index = (static_cast<long long>(initial_index) + steps) % count;
    if (index < 0) {
        index += count;
    }
    return static_cast<int>(index);
}

int slow_status_active(long long visible_elapsed_ms, int slow_flag, int slow_after_ms) {
    if (slow_flag) {
        return 1;
    }
    long long elapsed = visible_elapsed_ms < 0 ? 0 : visible_elapsed_ms;
    return elapsed >= slow_after_ms ? 1 : 0;
}
