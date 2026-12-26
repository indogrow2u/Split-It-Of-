$ErrorActionPreference = 'Stop'

$model = 'qwen3-vl:2b-instruct'
$ollama = Get-Command ollama -ErrorAction SilentlyContinue

if (-not $ollama) {
    Write-Host 'Ollama is not installed. Opening the official Ollama download page.' -ForegroundColor Yellow
    Start-Process 'https://ollama.com/download'
    Write-Host 'Install Ollama, close and reopen PowerShell, then run this script again.'
    exit 2
}

$api = 'http://127.0.0.1:11434/api/tags'
$ready = $false
try {
    Invoke-RestMethod -Uri $api -TimeoutSec 3 | Out-Null
    $ready = $true
} catch {
    Write-Host 'Starting the local Ollama service...'
    Start-Process -FilePath $ollama.Source -ArgumentList 'serve' -WindowStyle Hidden
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        Start-Sleep -Seconds 1
        try {
            Invoke-RestMethod -Uri $api -TimeoutSec 2 | Out-Null
            $ready = $true
            break
        } catch { }
    }
}

if (-not $ready) {
    Write-Error 'Ollama did not start. Open the Ollama app and run this script again.'
    exit 3
}

Write-Host "Downloading the local vision model: $model (this is a one-time, multi-gigabyte download)..." -ForegroundColor Cyan
& $ollama.Source pull $model
if ($LASTEXITCODE -ne 0) {
    Write-Error "Ollama could not download $model. Check your internet connection and disk space, then retry."
    exit $LASTEXITCODE
}

$models = Invoke-RestMethod -Uri $api -TimeoutSec 5
$found = @($models.models | Where-Object { $_.name -eq $model -or $_.model -eq $model }).Count -gt 0
if (-not $found) {
    Write-Error "The model download finished, but Ollama did not list $model. Run 'ollama list' and retry."
    exit 4
}

Write-Host 'Setup complete. Ollama and the local vision model are ready for SIO.' -ForegroundColor Green
