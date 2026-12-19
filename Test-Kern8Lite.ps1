# PowerShell 5.1+ · optional test model download, no installation.
[CmdletBinding(DefaultParameterSetName='Local')]
param(
    [Parameter(ParameterSetName='Local')][string]$Model = (Join-Path $PSScriptRoot 'tiny.gguf'),
    [Parameter(ParameterSetName='Online', Mandatory=$true)][switch]$Download
)
$ErrorActionPreference = 'Stop'
$Expected = '047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b'
$Exe = Join-Path $PSScriptRoot 'k8lite.exe'
$TempFile = $null
try {
    if ($Download) {
        $TempFile = [IO.Path]::GetTempFileName()
        $Model = $TempFile
        $Url = 'https://huggingface.co/ggml-org/models-moved/resolve/7ae2acaf51ef0706af00804d8fdd6ae9e70829ae/tinyllamas/stories260K.gguf'
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Model -TimeoutSec 90
    }
    if ((Get-FileHash -LiteralPath $Model -Algorithm SHA256).Hash -ne $Expected) {
        throw 'This test requires the verified stories260K.gguf fixture.'
    }
    $Prompt = 'Once upon a time'
    $Reference = '432 383 286 261 376 298 315 421 395 317 426 338 401 396 267 337 410 408 419 292'
    foreach ($Mode in @('full','q8','q4')) {
        $Lines = @(& $Exe $Model --kv $Mode --ids --tokens 20 $Prompt $Prompt)
        if ($LASTEXITCODE -ne 0 -or $Lines.Count -ne 2 -or $Lines[0].Trim() -ne $Reference -or $Lines[1].Trim() -ne $Reference) {
            throw "Unexpected result for $Mode"
        }
    }
    $Long = (@($Prompt) * 18) -join ' '
    $Plain = & $Exe $Model --kv q4 --ids --tokens 20 $Long
    if ($LASTEXITCODE -ne 0 -or -not $Plain) { throw 'Long prompt failed' }
    $Draft = & $Exe $Model --kv q4 --ids --tokens 20 --draft 8 $Long
    if ($LASTEXITCODE -ne 0 -or $Draft -ne $Plain) { throw 'Draft mismatch' }
    Write-Output 'Kern8 Lite OK (CPU, full, Q8, Q4, draft)'
}
finally {
    if ($TempFile) { Remove-Item -LiteralPath $TempFile -Force }
}
