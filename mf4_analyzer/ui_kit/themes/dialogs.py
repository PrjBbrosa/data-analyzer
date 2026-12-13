"""Feature colors for DBC selection and expression-validation feedback."""
from types import MappingProxyType


DBC_COLORS = MappingProxyType({
    "DBC_MATCH_SUCCESS_TEXT": "#15803d",
    "DBC_FILE_ROW_HOVER_BG": "#f6f8fb",
    "DBC_FILE_AUTO_INK": "#1e40af",
})


EXPRESSION_COLORS = MappingProxyType({
    "EXPR_CHECK_OK": "#248653",
    "EXPR_CHECK_OK_BG": "#f5fcf7",
    "EXPR_CHECK_ERROR": "#ca414b",
    "EXPR_CHECK_ERROR_BG": "#fff7f7",
    "EXPR_CHECK_BORDER": "#cdd9e9",
    "EXPR_CHECK_BG": "#f8faff",
    "EXPR_CHECK_TEXT": "#516b8b",
    "EXPR_CHECK_HOVER_BG": "#edf4ff",
    "EXPR_CHECK_OK_BORDER": "#9ccbb0",
    "EXPR_CHECK_ERROR_BORDER": "#e3acb1",
})
