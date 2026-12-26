#pragma once

#include <map>
#include <string>
#include <vector>

// argv excludes the executable path. True only for an ordinary GUI launch.
bool should_present_native_panel(
    const std::vector<std::string>& argv,
    const std::map<std::string, std::string>& env);

// Row of the theme table for this launch. TRACELAB_THEME wins, then the saved
// setting, then row 0. Unknown names are skipped, as in theme_choice.py.
int startup_theme_index(
    const std::map<std::string, std::string>& env,
    const std::string& saved,
    const char* const* ids,
    int count);

// Windows command-line quoting for one argument.
std::string quote_windows_argument(const std::string& arg);
