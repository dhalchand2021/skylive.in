# Issue #2357 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2357
- Status: **needs a platform**

## Verdict

Windows installer: Freefall-windows-x64.msi (WiX) always installs to
C:\Program Files\Freefall - license, progress, done - with no directory
choice. WiX can add a WixUI_InstallDir-style dialog with a directory
picker (Property Id="WIXUI_INSTALLDIR" Value="INSTALLFOLDER" plus a
Directory search), but the .wxs and the MSI build live in the Windows
packaging pipeline, which this environment cannot build.

## Response draft

Needs the Windows packaging toolchain - the sketch is a standard WiX WIXUI_INSTALLDIR dialog wired to INSTALLFOLDER; apply it in the .wxs and rebuild the MSI to verify.
