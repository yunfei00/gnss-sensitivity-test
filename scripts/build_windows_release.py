"""Build a versioned portable Windows executable from a checked-out release tag."""
import argparse
from pathlib import Path
import re
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    args = parser.parse_args()
    match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", args.tag)
    if not match:
        parser.error("expected vMAJOR.MINOR.PATCH")
    parts = tuple(map(int, match.groups())) + (0,)
    if any(p > 65535 for p in parts):
        parser.error("version component exceeds Windows limit")
    version = args.tag[1:]
    root = Path.cwd()
    init = root / "desktop/__init__.py"
    source = init.read_text(encoding="utf-8")
    source, count = re.subn(r'^__version__\s*=.*$', f'__version__ = "{version}"', source, flags=re.M)
    if count != 1:
        raise RuntimeError("desktop version declaration not found")
    init.write_text(source, encoding="utf-8")
    # Backfill GUI version display for old tags that predate the release workflow.
    app = root / "desktop/app.py"
    source = app.read_text(encoding="utf-8")
    if 'self.setWindowTitle("GNSS 灵敏度测试 · 操作台")' in source:
        source = source.replace("from .usb_debug import UsbDebugPage",
                                "from . import __version__\nfrom .usb_debug import UsbDebugPage")
        source = source.replace('self.setWindowTitle("GNSS 灵敏度测试 · 操作台")',
                                'self.setWindowTitle(f"GNSS 灵敏度测试 · 操作台 · v{__version__}")')
    if "v{__version__}" not in source:
        raise RuntimeError("desktop GUI version display not found")
    if "app.setApplicationVersion(" not in source:
        source = source.replace("app = QApplication([])",
                                'app = QApplication([])\n    app.setApplicationVersion(__version__)')
    app.write_text(source, encoding="utf-8")
    build = root / "release-build"
    build.mkdir(exist_ok=True)
    entry = build / "entry.py"
    entry.write_text(
        'import os\nimport sys\n'
        'if sys.stdout is None: sys.stdout = open(os.devnull, "w", encoding="utf-8")\n'
        'if sys.stderr is None: sys.stderr = open(os.devnull, "w", encoding="utf-8")\n'
        'from desktop.__main__ import main\n'
        'if __name__ == "__main__": raise SystemExit(main())\n', encoding="utf-8")
    resource = build / "version.txt"
    resource.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={parts}, prodvers={parts}, mask=0x3f, flags=0,
    OS=0x40004, fileType=0x1, subtype=0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('FileDescription', 'GNSS Sensitivity Test'),
    StringStruct('FileVersion', '{version}'),
    StringStruct('ProductName', 'GNSS Sensitivity Test'),
    StringStruct('ProductVersion', '{version}'),
    StringStruct('OriginalFilename', 'GNSS-Sensitivity-Test-{args.tag}-windows-x64.exe')
  ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)""", encoding="utf-8")
    name = f"GNSS-Sensitivity-Test-{args.tag}-windows-x64"
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--onefile", "--windowed", "--name", name, "--paths", str(root),
                    "--version-file", str(resource),
                    "--add-data", "protocol/v1.schema.json:protocol",
                    str(entry)], check=True)


if __name__ == "__main__":
    main()
