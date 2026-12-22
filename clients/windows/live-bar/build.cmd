@echo off
rem Builds FreefallLive.exe from FreefallLive.cs and Glass.cs with the C# compiler that comes with Windows.
set "FW=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319"
set "ICON="
if exist "%~dp0FreefallLive.ico" set ICON=/win32icon:"%~dp0FreefallLive.ico"
"%FW%\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /out:"%~dp0FreefallLive.exe" %ICON% /lib:"%FW%\WPF" /r:PresentationFramework.dll /r:PresentationCore.dll /r:WindowsBase.dll /r:"%FW%\System.Xaml.dll" /r:System.Web.Extensions.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll "%~dp0FreefallLive.cs" "%~dp0Glass.cs"
