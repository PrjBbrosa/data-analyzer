"""Assemble the folder that measure_windows_machine.py expects, as one zip.

  python tools/make_windows_measure_kit.py --app DIST/TraceLabAnalyzerX \
      [--old-app OLD/TraceLabAnalyzerY] \
      --python-zip PY.zip --source-zip SRC.zip --commit HASH --out KIT.zip

With --old-app the kit compares the two packages instead of package and source.

PY.zip holds py/python.exe with the build environment's packages. SRC.zip is a
git archive of the commit the package was built from. The current measurement
tools are laid over it; product files are never replaced.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = [*sorted((ROOT / "tools").glob("fluency_*")), *sorted((ROOT / "tools").glob("measure_*.py"))]
# Build and test packages that neither the app nor the measurement imports.
UNUSED = ("PyInstaller", "_pyinstaller_hooks_contrib", "matplotlib", "mpl_toolkits", "pip", "setuptools",
          "fontTools", "_pytest", "pytest", "pyxcp", "pya2l", "sqlalchemy", "pygments", "kiwisolver", "contourpy")
UNUSED_PYTHON = ("Doc", "include", "libs", "tcl", "Scripts", "Lib/test", "Lib/idlelib", "Lib/tkinter", "Lib/ensurepip")

START = """@echo off
chcp 65001 >nul
cd /d "%~dp0"
"py\\python.exe" -B -X utf8 "src\\tools\\measure_windows_machine.py" %*
echo.
pause
"""
RESTORE = START.replace("%*", "--restore")

GUIDE = """TraceLab 实体机测量包

1. 把整个压缩包解压到电脑的本地硬盘，例如 C:\\TraceLabMeasure。
   路径只能用英文，不要放在 U 盘、网络盘或同步盘里。
2. 接通电源，关闭正在运行的 TraceLab，保存并关闭其他程序。
3. 双击“一键测量.bat”，按提示回车开始，窗口里会写预计时间，最多约 45 分钟。
   想连自己的 MF4 一起测，就把那个 MF4 文件拖到“一键测量.bat”上松开。
4. 期间会自动打开和操作 TraceLab，先测启动和操作，再测打开文件。
   不要碰鼠标和键盘，不要锁屏。提示打不开文件时也不用点，工具会自己关掉并继续。
5. 结束后把 results 里最新的 zip 发回来。

默认只用自动生成的数据，也不联网。拖上去的 MF4 只在本机打开；结果只记它的大小和耗时，
不记文件名、不截图、不带数据。
结果里有电脑型号、处理器、系统版本和屏幕缩放，用户名、电脑名和文件路径会先去掉。
测量会临时改动 TraceLab 的界面设置，结束时恢复原样。如果中途断电或窗口被关掉，
关闭 TraceLab 后双击“恢复设置.bat”，或者下次测量时会先自动恢复。
要提前停止，点一下黑色窗口再按 Ctrl+C，等它收尾。
"""


def _wanted(name):
    parts = name.split("/")
    if "__pycache__" in parts:
        return False
    if parts[:4] == ["py", "Lib", "site-packages", *parts[3:4]]:
        return parts[3].split("-")[0] not in UNUSED
    return not any(name.startswith(f"py/{folder}/") for folder in UNUSED_PYTHON)


def build(app, python_zip, source_zip, commit, out, old_app=None):
    overlay = {f"src/{path.relative_to(ROOT).as_posix()}": path for path in OVERLAY if path.is_file()}
    with zipfile.ZipFile(out, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as kit:
        for folder, package in (("app", app), ("app_old", old_app)):
            for path in sorted(package.rglob("*")) if package else ():
                if path.is_file() and path.name != ".DS_Store":
                    kit.write(path, f"{folder}/{path.relative_to(package).as_posix()}")
        with zipfile.ZipFile(python_zip) as source:
            for name in filter(_wanted, source.namelist()):
                kit.writestr(name, source.read(name))
            # A name of its own, so the driver can tell it from other Python processes.
            kit.writestr("py/TraceLabSource.exe", source.read("py/python.exe"))
        with zipfile.ZipFile(source_zip) as source:
            for name in source.namelist():
                if not name.endswith("/") and f"src/{name}" not in overlay:
                    kit.writestr(f"src/{name}", source.read(name))
        for name, path in overlay.items():
            kit.write(path, name)
        kit.writestr("commit.txt", commit + "\n")
        kit.writestr("一键测量.bat", START.replace("\n", "\r\n"))
        kit.writestr("恢复设置.bat", RESTORE.replace("\n", "\r\n"))
        kit.writestr("说明.txt", ("\ufeff" + GUIDE).replace("\n", "\r\n"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("app", "python-zip", "source-zip", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--old-app", type=Path, help="earlier package to compare with")
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    build(args.app, args.python_zip, args.source_zip, args.commit, args.out, args.old_app)
    print(args.out, round(args.out.stat().st_size / 1e6), "MB")


if __name__ == "__main__":
    main()
