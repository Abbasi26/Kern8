# Windows PowerShell 5.1 / PowerShell 7
[CmdletBinding()]
param(
    [string]$Server,
    [string]$Model,
    [ValidateRange(1,8)][int]$Workers = 1,
    [ValidateRange(64,32768)][int]$Context = 4096,
    [ValidateRange(1,65535)][int]$Port = 8787,
    [ValidateRange(1,65535)][int]$Backend = 8080,
    [ValidateRange(-1,255)][int]$MonitorGpu = -1,
    [switch]$Cpu,
    [switch]$NoThinking
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'k8live.dll'))) {
    throw 'k8live.dll missing. Use the Windows package or run build.cmd local first.'
}
if ($Server -or $Model) {
    if (-not ($Server -and $Model)) { throw 'Supply both -Server and -Model.' }
    $Server = (Resolve-Path -LiteralPath $Server).ProviderPath
    $Model = (Resolve-Path -LiteralPath $Model).ProviderPath
}
$Python = (Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$PreviousToken = $env:KERN8_TOKEN
Push-Location -LiteralPath $PSScriptRoot
try {
    if (-not $env:KERN8_TOKEN) {
        $env:KERN8_TOKEN = & $Python -m kern8 key
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.10+ required.' }
        Write-Host 'Temporary local token (keep private)' -ForegroundColor Yellow
        Write-Host $env:KERN8_TOKEN
    }
    $Arguments = @('-m','kern8','--port',"$Port",'serve','--backend',"$Backend",
                   '--workers',"$Workers",'--context',"$Context")
    if ($Server) { $Arguments += @('--server',$Server,'--model',$Model) }
    if ($MonitorGpu -ge 0) { $Arguments += @('--monitor-gpu',"$MonitorGpu") }
    if ($NoThinking) { $Arguments += '--no-thinking' }
    if ($Cpu) { $Arguments += '--cpu' }
    Write-Host "Open http://127.0.0.1:$Port/ after startup. Stop with Ctrl+C." -ForegroundColor Cyan
    & $Python @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Kern8 exited with code $LASTEXITCODE." }
}
finally {
    Pop-Location
    $env:KERN8_TOKEN = $PreviousToken
}
