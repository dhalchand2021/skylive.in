$f="C:\Windows\Microsoft.NET\Framework64\v4.0.30319"
$speech=(Get-ChildItem C:\Windows\Microsoft.NET\assembly\GAC_MSIL\System.Speech -Recurse -Filter System.Speech.dll | Select-Object -First 1).FullName
Set-Location $PSScriptRoot
& "$f\csc.exe" /nologo /target:winexe /optimize+ /out:FreefallNotch.exe /resource:ui.xaml /reference:"$f\WPF\PresentationCore.dll" /reference:"$f\WPF\PresentationFramework.dll" /reference:"$f\WPF\WindowsBase.dll" /reference:System.Xaml.dll /reference:System.Security.dll /reference:"$speech" Notch.cs
exit $LASTEXITCODE
