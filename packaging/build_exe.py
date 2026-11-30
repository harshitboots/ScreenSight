"""Build dist/ScreenSight.exe: one self-installing file, Python bundled.

    pip install -e ".[app]" pyinstaller
    python packaging/build_exe.py

The exe needs nothing else on the user's PC (Edge, built into Windows,
renders the chat window). Run on Windows.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "exe"
sys.path.insert(0, str(ROOT / "src"))

from screensight import __version__  # noqa: E402
from screensight.app import icons  # noqa: E402

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'ScreenSight'),
      StringStruct('FileDescription', 'ScreenSight - ask AI about your screen'),
      StringStruct('FileVersion', '{v}'),
      StringStruct('InternalName', 'ScreenSight'),
      StringStruct('LegalCopyright', 'MIT License'),
      StringStruct('OriginalFilename', 'ScreenSight.exe'),
      StringStruct('ProductName', 'ScreenSight'),
      StringStruct('ProductVersion', '{v}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main() -> None:
    import PyInstaller.__main__

    BUILD.mkdir(parents=True, exist_ok=True)
    ico = icons.write_ico(BUILD / "ScreenSight.ico")
    nums = [int(x) for x in __version__.split(".")[:3]] + [0]
    version_file = BUILD / "version_info.txt"
    version_file.write_text(VERSION_INFO.format(t=tuple(nums), v=__version__), encoding="utf-8")

    static = ROOT / "src" / "screensight" / "app" / "static"
    PyInstaller.__main__.run(
        [
            str(ROOT / "packaging" / "entry.py"),
            "--name=ScreenSight",
            "--onefile",
            "--windowed",
            "--noconfirm",
            "--clean",
            f"--icon={ico}",
            f"--version-file={version_file}",
            f"--add-data={static}{';' if sys.platform == 'win32' else ':'}screensight/app/static",
            "--hidden-import=pystray._win32",
            "--collect-submodules=screensight",
            # The exe is the desktop app only: keep the MCP server and audio
            # stacks out (pip install screensight for those).
            "--exclude-module=fastmcp",
            "--exclude-module=mcp",
            "--exclude-module=numpy",
            "--exclude-module=soundcard",
            "--exclude-module=tkinter",
            f"--workpath={BUILD / 'work'}",
            f"--specpath={BUILD}",
            f"--distpath={ROOT / 'dist'}",
        ]
    )
    exe = ROOT / "dist" / "ScreenSight.exe"
    print(f"\nBuilt {exe} ({exe.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
