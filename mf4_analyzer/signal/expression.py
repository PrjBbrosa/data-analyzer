"""Safe, numpy-vectorised evaluation of user-typed channel expressions.

Backs the channel editor's 自定义表达式 row: the user types something like
``sqrt(A^2 + B^2) * 0.5`` and gets a new channel. ``eval()`` is never used —
the string is parsed with :mod:`ast` and walked through a strict node/name
whitelist, so an expression can only do arithmetic on the variables it is
handed and call the functions listed in :data:`FUNCTIONS`.

Everything here is pure numeric (no PyQt5 / matplotlib import), per the
``mf4_analyzer/signal`` boundary enforced by
``tests/test_signal_no_gui_import.py``.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass

import numpy as np

from .numeric_precision import integers_exact_in_float64

__all__ = [
    "ExpressionError",
    "CHANNEL_VARIABLES",
    "channel_variables",
    "uses_cumulative",
    "workspace_copies",
    "CONSTANTS",
    "FUNCTIONS",
    "normalize",
    "referenced_names",
    "evaluate",
    "ExpressionCheck",
    "check_channel_expression",
]

# An expression is a one-liner typed into a narrow input; these caps exist to
# keep a pathological paste (deeply nested, or ``9**9**9``) from burning CPU
# inside the GUI thread, not as a security boundary (the whitelist is that).
MAX_LENGTH = 2000
MAX_NODES = 400
MAX_POW_EXPONENT = 1024

# Aliases are case insensitive. E and T already mean Euler's number and time.
CHANNEL_VARIABLES = "ABCDFGHIJKLMNOPQRSUVWXYZ"


class ExpressionError(ValueError):
    """Raised for anything the user can fix by editing the expression."""


def _min(*args):
    """``min(A)`` → scalar minimum; ``min(A, B, ...)`` → elementwise."""
    if len(args) == 1:
        return np.min(args[0])
    out = args[0]
    for other in args[1:]:
        out = np.minimum(out, other)
    return out


def _max(*args):
    if len(args) == 1:
        return np.max(args[0])
    out = args[0]
    for other in args[1:]:
        out = np.maximum(out, other)
    return out


def _rms(x):
    x = np.asarray(x, dtype=float)
    if x.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(x))))


CONSTANTS = {
    "pi": np.pi,
    "e": np.e,
    "inf": np.inf,
    "nan": np.nan,
}

#: Whitelisted callables. Keys are what the user types (lower-case lookup, so
#: ``SQRT`` works too). Elementwise unless noted.
FUNCTIONS = {
    # elementwise
    "sqrt": np.sqrt,
    "cbrt": np.cbrt,
    "abs": np.abs,
    "exp": np.exp,
    "log": np.log,
    "ln": np.log,
    "log2": np.log2,
    "log10": np.log10,
    "sin": np.sin,
    "cos": np.cos,
    "tan": np.tan,
    "asin": np.arcsin,
    "acos": np.arccos,
    "atan": np.arctan,
    "atan2": np.arctan2,
    "sinh": np.sinh,
    "cosh": np.cosh,
    "tanh": np.tanh,
    "sign": np.sign,
    "floor": np.floor,
    "ceil": np.ceil,
    "round": np.round,
    "clip": np.clip,
    "hypot": np.hypot,
    "deg": np.degrees,
    "degrees": np.degrees,
    "rad": np.radians,
    "radians": np.radians,
    "where": np.where,
    "cumsum": np.cumsum,
    "min": _min,
    "max": _max,
    # whole-signal scalars (useful for de-biasing / normalising)
    "mean": np.mean,
    "median": np.median,
    "std": np.std,
    "sum": np.sum,
    "rms": _rms,
}

# Only mathematical positional arguments belong to this language. In
# particular, NumPy ufuncs' optional ``out`` argument can mutate a source.
_FUNCTION_ARITY = {name: (1, 1) for name in FUNCTIONS}
_FUNCTION_ARITY.update({
    "atan2": (2, 2), "hypot": (2, 2), "round": (1, 2),
    "clip": (3, 3), "where": (3, 3), "min": (1, None), "max": (1, None),
})

_BIN_OPS = {
    ast.Add: np.add,
    ast.Sub: np.subtract,
    ast.Mult: np.multiply,
    ast.Div: np.divide,
    ast.FloorDiv: np.floor_divide,
    ast.Mod: np.mod,
    ast.Pow: np.power,
    ast.BitAnd: np.logical_and,   # boolean masks: (A > 0) & (B < 1)
    ast.BitOr: np.logical_or,
}

_CMP_OPS = {
    ast.Lt: np.less,
    ast.LtE: np.less_equal,
    ast.Gt: np.greater,
    ast.GtE: np.greater_equal,
    ast.Eq: np.equal,
    ast.NotEq: np.not_equal,
}

_UNARY_OPS = {
    ast.UAdd: lambda v: +v,
    ast.USub: lambda v: -v,
    ast.Invert: np.logical_not,
}

# Typographic characters users paste in from the UI labels / docs, mapped to
# their Python equivalents. ``^`` is power here (engineering convention), not
# bitwise xor — xor on float channels is meaningless, so nothing is lost.
_SUBSTITUTIONS = {
    "^": "**",
    "×": "*",
    "·": "*",
    "÷": "/",
    "−": "-",
    "–": "-",
    "π": "pi",
    "（": "(",
    "）": ")",
    "，": ",",
    "　": " ",
}


def normalize(expr: str) -> str:
    """Rewrite engineering/full-width notation into Python syntax."""
    text = str(expr)
    for src, dst in _SUBSTITUTIONS.items():
        text = text.replace(src, dst)
    return text


def _parse(expr: str) -> ast.Expression:
    text = normalize(expr).strip()
    if not text:
        raise ExpressionError("表达式为空")
    if len(text) > MAX_LENGTH:
        raise ExpressionError(f"表达式过长（上限 {MAX_LENGTH} 字符）")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        if "was never closed" in exc.msg:
            message = "括号未闭合，请补齐括号"
        elif "unmatched" in exc.msg:
            message = "括号不匹配，请检查多余的右括号"
        else:
            message = "请检查运算符、括号和函数参数"
        raise ExpressionError(f"表达式语法错误：{message}") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise ExpressionError("表达式过于复杂，请拆成多个通道分步计算")
    return tree


def referenced_names(expr: str) -> set:
    """Names the expression reads, excluding called functions and constants.

    Used by the UI to know which channels an expression actually needs (so an
    ``A``-only expression is not rejected because ``B`` has a different
    length).
    """
    tree = _parse(expr)
    called = {
        node.func
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    return {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name)
        and node not in called
        and node.id.lower() not in CONSTANTS
    }


def channel_variables(expr: str) -> tuple[str, ...]:
    """Actual input aliases, independent of the order in which they appear."""
    names = {n for n in referenced_names(expr) if n.lower() not in {"t", "time"}}
    unknown = sorted(n for n in names if len(n) != 1 or n.upper() not in CHANNEL_VARIABLES)
    if unknown:
        raise ExpressionError("未知变量 " + "、".join(unknown))
    return tuple(sorted({n.upper() for n in names}))


def uses_cumulative(expr: str) -> bool:
    """A cumulative operation must not carry state across acquisition gaps."""
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        and node.func.id.lower() == "cumsum"
        for node in ast.walk(_parse(expr))
    )


def workspace_copies(expr: str) -> int:
    """Bound simultaneously live float vectors, excluding inputs and masks.

    The evaluator visits operands left to right. Argument results remain live
    until the call returns. A reduction such as min(a,b,c) can hold both its
    previous accumulator and a new result in addition to its arguments.
    """
    def peak(node):
        if isinstance(node, (ast.Name, ast.Constant)):
            return 0
        held = high = 0
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                cost = peak(child)
                high = max(high, held + cost)
                held += int(cost > 0)
        return max(high, held + (2 if isinstance(node, ast.Call) else 1))

    return max(1, peak(_parse(expr).body))


def _lookup(name: str, variables, lowered):
    if name in variables:
        return variables[name]
    key = name.lower()
    if key in lowered:
        return lowered[key]
    if key in CONSTANTS:
        return CONSTANTS[key]
    available = ", ".join(sorted(variables)) or "无"
    raise ExpressionError(f"未知变量 “{name}”（可用变量：{available}）")


def _resolve_function(name: str):
    func = FUNCTIONS.get(name) or FUNCTIONS.get(name.lower())
    if func is None:
        raise ExpressionError(f"不支持的函数 “{name}”")
    return func


def _eval_node(node, variables, lowered, multi):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, variables, lowered, multi)

    if isinstance(node, ast.Constant):
        if multi and type(node.value) is int:
            # Promote before NumPy evaluates constant-only subtrees (e.g.
            # 2^64 in C*2^64). Converting their result cannot undo int64 wrap.
            number = float(node.value)
            if number != node.value:
                raise ExpressionError("整数常量不能精确表示为 float64")
            return number
        if isinstance(node.value, bool) or isinstance(node.value, (int, float)):
            return node.value
        raise ExpressionError("表达式只能包含数字常量")

    if isinstance(node, ast.Name):
        return _lookup(node.id, variables, lowered)

    if isinstance(node, ast.UnaryOp):
        op = _UNARY_OPS.get(type(node.op))
        if op is None:
            raise ExpressionError("不支持的一元运算符")
        return op(_eval_node(node.operand, variables, lowered, multi))

    if isinstance(node, ast.BinOp):
        op = _BIN_OPS.get(type(node.op))
        if op is None:
            raise ExpressionError("不支持的运算符")
        if isinstance(node.op, ast.Pow):
            _check_exponent(node.right)
        left = _eval_node(node.left, variables, lowered, multi)
        right = _eval_node(node.right, variables, lowered, multi)
        return op(left, right)

    if isinstance(node, ast.Compare):
        if len(node.ops) != 1:
            raise ExpressionError("暂不支持链式比较，请用 & / | 组合")
        op = _CMP_OPS.get(type(node.ops[0]))
        if op is None:
            raise ExpressionError("不支持的比较运算符")
        left = _eval_node(node.left, variables, lowered, multi)
        right = _eval_node(node.comparators[0], variables, lowered, multi)
        return op(left, right)

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ExpressionError("只能调用内置函数")
        if node.keywords:
            raise ExpressionError("函数调用不支持关键字参数")
        if any(isinstance(a, ast.Starred) for a in node.args):
            raise ExpressionError("函数调用不支持 * 展开")
        func = _resolve_function(node.func.id)
        minimum, maximum = _FUNCTION_ARITY[node.func.id.lower()]
        if len(node.args) < minimum or (maximum is not None and len(node.args) > maximum):
            raise ExpressionError(f"函数 “{node.func.id}” 参数数量不对")
        args = [_eval_node(a, variables, lowered, multi) for a in node.args]
        if multi and func is np.round and len(args) == 2:
            # Decimal places are a scalar integer parameter, not sample data.
            digits = args[1]
            if isinstance(digits, (float, np.floating)) and digits.is_integer():
                args[1] = int(digits)
        if not args:
            raise ExpressionError(f"函数 “{node.func.id}” 至少需要一个参数")
        try:
            return func(*args)
        except ExpressionError:
            raise
        except TypeError as exc:
            raise ExpressionError(f"函数 “{node.func.id}” 参数数量或类型不对") from exc

    if isinstance(node, ast.BoolOp):
        raise ExpressionError("请用 & / | 代替 and / or")

    if isinstance(node, ast.IfExp):
        raise ExpressionError("请用 where(条件, 值1, 值2) 代替 if/else")

    raise ExpressionError("表达式中含不支持的语法")


def _check_exponent(node):
    """Reject ``2 ** 10_000_000`` style literals before numpy sees them."""
    value = None
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        value = node.value
    elif (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, (ast.USub, ast.UAdd))
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, (int, float))
    ):
        value = node.operand.value
    if value is not None and abs(value) > MAX_POW_EXPONENT:
        raise ExpressionError(f"指数过大（上限 {MAX_POW_EXPONENT}）")


def evaluate(expr: str, variables, size=None, *, multi=False):
    """Evaluate ``expr`` against ``variables`` and return a float array.

    ``variables`` maps names (e.g. ``{"A": arr, "B": arr, "t": time}``) to
    array-likes. ``size`` — when given, a scalar result is broadcast to that
    length and a mismatched array length is rejected, so the caller always
    gets a channel-shaped array.

    Non-finite results (``inf`` from a divide-by-zero, ``nan`` from
    ``sqrt(-1)``) are normalised to ``nan`` so plotting breaks the line
    instead of collapsing the axis range.
    """
    tree = _parse(expr)
    lowered = {str(k).lower(): v for k, v in variables.items()}
    with np.errstate(all="ignore"):
        result = _eval_node(tree, variables, lowered, multi)
        try:
            arr = np.asarray(result, dtype=float)
        except (TypeError, ValueError) as exc:
            raise ExpressionError("表达式结果不是数值") from exc
        if arr.ndim > 1:
            raise ExpressionError("表达式结果必须是一维信号")
        if size is not None:
            if arr.ndim == 0:
                arr = np.full(int(size), float(arr))
            elif arr.size != int(size):
                raise ExpressionError(
                    f"表达式结果长度 {arr.size} 与通道长度 {int(size)} 不一致"
                )
        arr = np.array(arr, dtype=float, copy=True)
        arr[~np.isfinite(arr)] = np.nan
    return arr


@dataclass(frozen=True)
class ExpressionCheck:
    """One full-data trial; values are never registered by checking alone."""

    values: np.ndarray
    invalid_count: int
    first_invalid_index: int | None
    first_invalid_time: float | None
    input_invalid_counts: dict[str, int]

    @property
    def ok(self):
        return self.invalid_count == 0

    @property
    def can_create(self):
        return self.invalid_count < self.values.size


def _numeric_vector(value, label, *, strict=False, time_axis=False):
    try:
        if np.iscomplexobj(value):
            raise ExpressionError(f"{label} 必须是实数数值信号")
        if strict:
            raw = np.asarray(value)
            if raw.dtype.kind not in ("iuf" if time_axis else "biuf"):
                raise ExpressionError(f"{label} 必须是实数数值信号")
            if raw.ndim == 1 and not integers_exact_in_float64(raw):
                raise ExpressionError(f"{label} 整数不能精确表示为 float64")
        arr = np.asarray(value, dtype=float)
    except ExpressionError:
        raise
    except (TypeError, ValueError, OverflowError) as exc:
        raise ExpressionError(f"{label} 必须是数值信号") from exc
    if arr.ndim != 1:
        raise ExpressionError(f"{label} 必须是一维信号")
    return arr


def check_channel_expression(expr: str, time, channels, *, multi=False,
                             preserve_gaps=False) -> ExpressionCheck:
    """Check exactly the arrays used to create a derived channel.

    ``channels`` maps aliases to arrays (only referenced channels are required).
    The existing file time axis is retained without resampling or truncation.
    Empty/non-finite time, nonnumeric/multidimensional/misaligned inputs fail
    explicitly. A bound alias beyond A/B implies the new multi-input rules,
    preserving the union of input gaps. For legacy independent clocks,
    preserve_gaps masks known breaks without changing arithmetic semantics.
    """
    used = channel_variables(expr)
    multi = multi or any(k not in ("A", "B") and k in channels for k in used)
    t = _numeric_vector(time, "时间轴", strict=multi, time_axis=True)
    if not t.size:
        raise ExpressionError("时间轴为空，无法检查表达式")
    if not np.isfinite(t).all():
        raise ExpressionError("时间轴含无效值，无法定位表达式结果")
    variables = {"t": t, "time": t}
    input_invalid = {}
    gaps = None
    for key in used:
        if not multi and key not in ("A", "B"):
            raise ExpressionError(f"未知变量 “{key}”")
        if key not in channels:
            raise ExpressionError(f"通道{key} 不存在")
        values = _numeric_vector(channels[key], f"通道{key}", strict=multi)
        if values.size != t.size:
            raise ExpressionError(f"通道{key} 长度不匹配: {values.size} vs {t.size}")
        missing = ~np.isfinite(values)
        invalid = int(np.count_nonzero(missing))
        if invalid:
            input_invalid[key] = invalid
            if multi or preserve_gaps:
                if gaps is None:
                    gaps = missing.copy()
                else:
                    gaps |= missing
                if np.isinf(values).any():
                    values = values.copy()
                    values[missing] = np.nan
        variables[key] = values
    try:
        result = evaluate(expr, variables, size=t.size, multi=multi)
    except ExpressionError:
        raise
    except (ValueError, TypeError, OverflowError) as exc:
        raise ExpressionError(f"表达式计算失败，请检查函数参数或数值范围：{exc}") from exc
    if gaps is not None:
        result[gaps] = np.nan
    invalid_mask = ~np.isfinite(result)
    count = int(np.count_nonzero(invalid_mask))
    first = int(np.argmax(invalid_mask)) if count else None
    return ExpressionCheck(
        result, count, first, float(t[first]) if first is not None else None,
        input_invalid,
    )
