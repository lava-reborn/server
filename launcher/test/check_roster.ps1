# TCP roster validation and the launcher's character selection controls.
param([string]$Work = "")
$ErrorActionPreference = "Stop"
$launcher = Split-Path -Parent $PSScriptRoot
if (-not $Work) { $Work = Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString()) }
New-Item -ItemType Directory -Force $Work | Out-Null
$exe = Join-Path $Work "TestRoster.exe"
$sources = @("GameProbe.cs", "Panels.cs", "Controls.cs", "Theme.cs", "Icons.cs") | ForEach-Object { Join-Path $launcher $_ }
& "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:exe /codepage:65001 `
    /reference:System.dll /reference:System.Core.dll /reference:System.Drawing.dll /reference:System.Windows.Forms.dll `
    "/out:$exe" (Join-Path $PSScriptRoot "TestRoster.cs") $sources
if ($LASTEXITCODE -ne 0) { throw "TestRoster compilation failed" }
& $exe
exit $LASTEXITCODE
