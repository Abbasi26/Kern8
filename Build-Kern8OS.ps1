# Windows PowerShell 5.1 or later with Docker running Linux containers.
[CmdletBinding()]
param([string]$Destination = (Join-Path $PSScriptRoot 'dist'))
$ErrorActionPreference = 'Stop'
$Docker = (Get-Command docker -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$Target = [IO.Path]::GetFullPath($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination))
if ($Target.Contains(',') -or $PSScriptRoot.Contains(',')) { throw 'Docker mount paths must not contain commas.' }
if (Test-Path -LiteralPath (Join-Path $Target 'Kern8-OS')) { throw 'Choose a new output directory.' }
[IO.Directory]::CreateDirectory($Target) | Out-Null
& $Docker run --rm --platform linux/amd64 --mount "type=bind,src=$PSScriptRoot,dst=/src,readonly" --mount "type=bind,src=$Target,dst=/out" debian:trixie sh /src/os/build-container.sh
if ($LASTEXITCODE -ne 0) { throw 'OS build failed.' }
$Out = Join-Path $Target 'Kern8-OS'
$Image = Join-Path $Out 'kern8.img'
$Hash = ((Get-Content -LiteralPath (Join-Path $Out 'image.sha256') -Raw) -split '\s+')[0]
if ((Get-FileHash -LiteralPath $Image -Algorithm SHA256).Hash -ne $Hash) { throw 'Image digest mismatch.' }
Write-Host "Verified UEFI image $Image"
