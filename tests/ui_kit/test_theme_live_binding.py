"""Keep themed values live across a change of the application theme."""
import ast
from pathlib import Path

from mf4_analyzer.ui_kit.themes import active

PACKAGE = Path(__file__).resolve().parents[2] / "mf4_analyzer"
GROUPS = frozenset((*active.COLOR_GROUP_NAMES, *active.ALPHA_GROUP_NAMES,
                    "CONTROL_THEME_COLORS", "CONTROL_QSS_TOKENS",
                    "ULTRAVIEW_PALETTE", "ULTRAVIEW_TITANIUM", "ULTRAVIEW_QSS_TOKENS"))
ACCESSORS = {"theme_text", "theme_qcolor", "titanium_color", "ultraview_color",
             "display_data_color", "app_palette", "theme_id", "theme_name",
             "decorative_effects", "native_frame", "_build_chrome_table"}
SCALARS = {"THEME_ID", "THEME_NAME", "APP_PALETTE", "DECORATIVE_EFFECTS", "NATIVE_FRAME"}


def _modules():
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE).as_posix()
        if not relative.startswith("ui_kit/themes/"):
            yield relative, ast.parse(path.read_text(encoding="utf-8"))


def _reads_color(expression):
    return expression is not None and any(
        isinstance(node, ast.Name) and node.id in GROUPS | ACCESSORS for node in ast.walk(expression)
    )


def _snapshots(module, namespace=""):
    for node in module.body:
        if isinstance(node, ast.ClassDef):
            yield from _snapshots(node, f"{namespace}{node.name}.")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defaults = (*node.args.defaults, *node.args.kw_defaults)
            for arg in defaults:
                if _reads_color(arg):
                    yield node, f"{namespace}{node.name} default {ast.unparse(arg)}"
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and _reads_color(node.value):
            targets = node.targets if isinstance(node, ast.Assign) else (node.target,)
            # A reference to the live group retains the shared object.
            if not isinstance(node.value, ast.Name):
                yield node, namespace + ", ".join(ast.unparse(target) for target in targets)


def test_theme_colors_are_read_at_use_time():
    actual = {f"{path}:{name}" for path, module in _modules()
              for _, name in _snapshots(module)}
    assert actual <= SNAPSHOTS, sorted(actual - SNAPSHOTS)
    assert SNAPSHOTS <= actual, f"Remove resolved snapshots: {sorted(SNAPSHOTS - actual)}"


def test_theme_scalar_imports_use_accessors():
    offenders = [
        f"{path}:{node.lineno}:{alias.name}"
        for path, module in _modules()
        for node in ast.walk(module)
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("themes.active")
        for alias in node.names
        if alias.name in SCALARS
    ]
    assert not offenders, offenders


SNAPSHOTS = frozenset()
