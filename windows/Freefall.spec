# Build both executables into one folder with one shared _internal runtime.
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parent
hidden = collect_submodules("freefall")
common = dict(
    pathex=[str(root / "src")],
    datas=[(str(root / "LICENSE"), "."), (str(root / "docs" / "Windows.md"), ".")],
    hiddenimports=hidden,
    excludes=["pytest", "IPython", "matplotlib", "numpy", "scipy"],
    noarchive=False,
)

desktop = Analysis([str(root / "windows" / "desktop_entry.py")], **common)
worker = Analysis([str(root / "windows" / "worker_entry.py")], **common)
desktop_pyz = PYZ(desktop.pure)
worker_pyz = PYZ(worker.pure)

gui = EXE(
    desktop_pyz, desktop.scripts, [], exclude_binaries=True,
    name="Freefall", console=False, debug=False, strip=False, upx=False,
    icon=str(root / "windows" / "Freefall.ico"),
    manifest=str(root / "windows" / "Freefall.manifest"),
)
task = EXE(
    worker_pyz, worker.scripts, [], exclude_binaries=True,
    name="FreefallWorker", console=True, debug=False, strip=False, upx=False,
    icon=str(root / "windows" / "Freefall.ico"),
    manifest=str(root / "windows" / "Freefall.manifest"),
)
bundle = COLLECT(
    gui, task, desktop.binaries, desktop.datas, worker.binaries, worker.datas,
    name="Freefall", strip=False, upx=False,
)
