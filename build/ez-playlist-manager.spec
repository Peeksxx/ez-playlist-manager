# Builds out/EZ-Playlist-Manager. Run from the repo folder: pyinstaller build/ez-playlist-manager.spec --distpath out --workpath out/work
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

ROOT = Path(SPECPATH).parent
NAME = "EZ-Playlist-Manager"
VERSION = re.search(r'"(.+)"', (ROOT / "src/version.py").read_text()).group(1)
LIBRARIES = ["PySide6_Essentials", "shiboken6", "requests", "urllib3", "certifi", "idna", "charset-normalizer", "keyring",
             "jaraco.classes", "jaraco.context", "jaraco.functools", "more-itertools", "pywin32-ctypes"]
# Parts of Qt that PyInstaller adds but the app never loads.
UNUSED = re.compile(r"opengl32sw|Qt6(Pdf|Qml|Quick|VirtualKeyboard|OpenGL)|translations|plugins[\\/](tls|networkinformation|"
                    r"platforminputcontexts|generic)|platforms[\\/]q(offscreen|minimal|direct2d)|sboms", re.IGNORECASE)

datas = [(str(ROOT / "build/icon.ico"), "build"), (str(ROOT / "build/logo.svg"), "build")]
for library in LIBRARIES:
    datas += copy_metadata(library)

code = Analysis([str(ROOT / "src/main.py")], pathex=[str(ROOT / "src")], datas=datas,
                hiddenimports=["keyring.backends.Windows"], excludes=["tkinter", "unittest", "pydoc", "setuptools"])
code.binaries = [entry for entry in code.binaries if not UNUSED.search(entry[0])]
code.datas = [entry for entry in code.datas if not UNUSED.search(entry[0])]

numbers = tuple(map(int, VERSION.split("."))) + (0,)
(Path(workpath) / "version.txt").write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}),
  kids=[StringFileInfo([StringTable("040904B0", [
    StringStruct("CompanyName", "Peeksxx"), StringStruct("FileDescription", "{NAME}"),
    StringStruct("FileVersion", "{VERSION}"), StringStruct("ProductName", "{NAME}"),
    StringStruct("ProductVersion", "{VERSION}"), StringStruct("LegalCopyright", "Copyright (c) 2026 Peeksxx")])]),
    VarFileInfo([VarStruct("Translation", [1033, 1200])])])
""")
program = EXE(PYZ(code.pure), code.scripts, exclude_binaries=True, name=NAME, console=False, upx=False,
              icon=str(ROOT / "build/icon.ico"), version=str(Path(workpath) / "version.txt"))
COLLECT(program, code.binaries, code.datas, name=NAME, upx=False)

licenses = Path(DISTPATH) / NAME / "licenses"
licenses.mkdir(exist_ok=True)
for source, name in [(ROOT / "LICENSE", "LICENSE.txt"), (Path(sys.base_prefix) / "LICENSE.txt", "Python.txt"),
                     *((file, file.name) for file in (ROOT / "licenses").iterdir())]:
    (licenses / name).write_bytes(source.read_bytes())
