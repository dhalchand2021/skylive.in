# One analysis and one shared runtime for the GUI and console worker.
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata

root = Path(SPECPATH).parent
hidden = collect_submodules("freefall") + collect_submodules("comtypes", filter=lambda n: not n.startswith(("comtypes.test", "comtypes.gen")))
hidden += ["sounddevice", "_sounddevice", "_sounddevice_data", "uiautomation", "comtypes.client.dynamic"]
native = collect_dynamic_libs("uiautomation", search_patterns=["*X64.dll"])
native += collect_dynamic_libs("_sounddevice_data", search_patterns=["*64bit.dll"])
if not any("UIAutomationClient_VC140_X64.dll" in source for source, _ in native):
    raise RuntimeError("uiautomation x64 native DLL is missing; install the Windows dependencies")
if not any("libportaudio64bit.dll" in source for source, _ in native):
    raise RuntimeError("PortAudio x64 native DLL is missing; install the voice extra")
data = [(str(root / "LICENSE"), "."), (str(root / "docs" / "Windows.md"), ".")]
data += collect_data_files("uiautomation", includes=["bin/*.txt", "*.md", "*.txt"])
data += collect_data_files("_sounddevice_data", includes=["**/LICENSE*", "**/README*"])
for distribution in ("freefall", "sounddevice", "uiautomation", "comtypes", "mcp"):
    data += copy_metadata(distribution)
analysis = Analysis(
    [str(root / "windows" / "desktop_entry.py"), str(root / "windows" / "worker_entry.py")],
    pathex=[str(root / "src"), str(root / "windows")], binaries=native, datas=data,
    hiddenimports=hidden, runtime_hooks=[str(root / "windows" / "runtime_hook.py")],
    excludes=["pytest", "IPython", "matplotlib", "numpy", "scipy", "cv2", "comtypes.test"], noarchive=False,
)
pyz = PYZ(analysis.pure)
entry_names = {"desktop_entry", "worker_entry"}
hooks = [item for item in analysis.scripts if item[0] not in entry_names]
entries = {item[0]: item for item in analysis.scripts if item[0] in entry_names}
options = dict(exclude_binaries=True, debug=False, strip=False, upx=False,
               icon=str(root / "windows" / "Freefall.ico"), manifest=str(root / "windows" / "Freefall.manifest"))
gui = EXE(pyz, hooks + [entries["desktop_entry"]], [], name="Freefall", console=False, **options)
worker = EXE(pyz, hooks + [entries["worker_entry"]], [], name="FreefallWorker", console=True, **options)
bundle = COLLECT(gui, worker, analysis.binaries, analysis.datas, name="Freefall", strip=False, upx=False)
