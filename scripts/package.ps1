# Run in a fresh build directory after build.cmd local.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Dir = Join-Path $Root 'dist\Kern8'
$Deps = Join-Path $env:VCPKG_INSTALLATION_ROOT 'installed\x64-windows'
New-Item -ItemType Directory -Path $Dir -Force | Out-Null
foreach ($Item in @('k8.exe','k8demo.exe','k8probe.exe','k8local.exe','k8live.dll','kern8.dll',
                     'k8live.lib','kern8.lib','Start-Kern8.ps1','README.md','PLANER.md','include','examples','kern8','docs')) {
    Copy-Item -LiteralPath (Join-Path $Root $Item) -Destination $Dir -Recurse -Exclude '__pycache__','*.pyc'
}
foreach ($Name in @('libcurl','cjson')) {
    Copy-Item -LiteralPath "$Deps\bin\$Name.dll" -Destination $Dir
}
Get-ChildItem -Path "$Deps\bin\zlib*.dll" | Copy-Item -Destination $Dir
foreach ($Name in @('curl','cjson','zlib')) {
    Copy-Item -LiteralPath "$Deps\share\$Name\copyright" -Destination "$Dir\$Name-license.txt"
}
Push-Location -LiteralPath $Dir
try {
    Remove-Item Env:VCPKG_ROOT -ErrorAction SilentlyContinue
    python -c "from kern8.native import load; assert load().k8_live_abi()==1"
    if ($LASTEXITCODE -ne 0) {throw 'Could not load packaged DLL'}
    python -m kern8 --help
    if ($LASTEXITCODE -ne 0) {throw 'Could not launch packaged CLI'}
    Get-ChildItem -File -Recurse | Where-Object { $_.Extension -ne '.pyc' } |
        Get-FileHash -Algorithm SHA256 | ForEach-Object {
            "$($_.Hash)  $($_.Path.Substring($Dir.Length + 1))"
        } | Set-Content -Encoding ASCII SHA256SUMS.txt
}
finally { Pop-Location }
