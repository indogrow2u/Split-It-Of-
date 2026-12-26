# Runtime setup runs as the current user. Only the panel copy needs elevation.
function Get-SioDownload([string]$Url, [string]$File) {
    $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
    & $curl --disable --fail --location --silent --show-error --proto '=https' --proto-redir '=https' --connect-timeout 25 --retry 2 --max-time 3600 --output $File $Url
    if ($LASTEXITCODE -ne 0) { throw "Download failed from $([uri]::new($Url).Host). Check your connection and retry." }
}

function Assert-SioPublisher([string]$File, [string]$Publisher) {
    $signature = Get-AuthenticodeSignature -LiteralPath $File
    if ($signature.Status -ne 'Valid' -or
        $signature.SignerCertificate.GetNameInfo('SimpleName', $false) -ne $Publisher) {
        throw "The downloaded file could not be verified as signed by $Publisher. Setup stopped."
    }
}

function Test-SioNode([string]$Directory) {
    if (!$Directory) { return $false }
    $exe = Join-Path $Directory 'node.exe'
    if (!(Test-Path -LiteralPath $exe -PathType Leaf) -or
        !(Test-Path -LiteralPath (Join-Path $Directory 'node_modules\npm\bin\npm-cli.js') -PathType Leaf)) { return $false }
    try {
        $version = & $exe --version
        return ($LASTEXITCODE -eq 0 -and [version]$version.TrimStart('v') -ge [version]'22.9.0')
    } catch { return $false }
}

function Install-SioNode([string]$Destination, [string]$Scratch) {
    $private = Join-Path $Destination 'runtime'
    $system = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (Test-SioNode $private) { return $private }
    if (Test-Path -LiteralPath $private) {
        throw "The private Node.js folder is incomplete. Check $private before retrying."
    }
    if ($system -and (Test-SioNode (Split-Path -Parent $system.Source))) {
        return (Split-Path -Parent $system.Source)
    }
    $url = 'https://nodejs.org/dist/latest-v24.x'
    $list = Join-Path $Scratch 'node-checksums.txt'
    Get-SioDownload "$url/SHASUMS256.txt" $list
    $entry = @(Get-Content -LiteralPath $list | Where-Object { $_ -match '^[a-fA-F0-9]{64}\s+node-v24\.\d+\.\d+-win-x64\.zip$' })
    if ($entry.Count -ne 1) { throw 'Could not identify the Windows Node.js download.' }
    $digest, $fileName = $entry[0] -split '\s+'
    $zip = Join-Path $Scratch $fileName
    Get-SioDownload "$url/$fileName" $zip
    if ((Get-FileHash -LiteralPath $zip).Hash -ne $digest) { throw 'Node.js download verification failed.' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $Scratch)
    $extracted = Join-Path $Scratch ([IO.Path]::GetFileNameWithoutExtension($fileName))
    Assert-SioPublisher (Join-Path $extracted 'node.exe') 'OpenJS Foundation'
    if (!(Test-SioNode $extracted)) { throw 'The downloaded Node.js runtime did not start.' }
    # Publish only after verification, without replacing a system Node installation.
    $stage = Join-Path $Destination ('runtime-' + [guid]::NewGuid())
    Copy-Item -LiteralPath $extracted -Destination $stage -Recurse
    [IO.Directory]::Move($stage, $private)
    return $private
}

function Find-SioOllama {
    $installed = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
    if (Test-Path -LiteralPath $installed -PathType Leaf) { return $installed }
    $command = Get-Command ollama.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Source }
}

function Install-SioOllama([string]$Scratch) {
    $exe = Find-SioOllama
    if ($exe) { return $exe }
    $installer = Join-Path $Scratch 'OllamaSetup.exe'
    Get-SioDownload 'https://ollama.com/download/OllamaSetup.exe' $installer
    Assert-SioPublisher $installer 'Ollama Inc.'
    $process = Start-Process -FilePath $installer -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-' -WindowStyle Hidden -PassThru
    if (!$process.WaitForExit(900000)) { throw 'Ollama setup is taking longer than expected. Let it finish before retrying.' }
    if ($process.ExitCode -ne 0) { throw "Ollama setup failed with code $($process.ExitCode)." }
    $exe = Find-SioOllama
    if (!$exe) { throw 'Ollama setup finished but its executable was not found.' }
    return $exe
}

function Get-SioModelList {
    try {
        $response = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3 -MaximumRedirection 0
        if ($null -ne $response.models) { return $response }
    } catch { return $null }
}

function Start-SioOllama([string]$Exe) {
    if (Get-SioModelList) { return }
    $env:OLLAMA_HOST = '127.0.0.1:11434'
    Start-Process -FilePath $Exe -ArgumentList 'serve' -WorkingDirectory (Split-Path -Parent $Exe) -WindowStyle Hidden
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        Start-Sleep -Milliseconds 750
        if (Get-SioModelList) { return }
    }
    throw 'Ollama did not start on this computer. Check that port 11434 is available and retry.'
}

function Install-SioModel([string]$Model) {
    $available = Get-SioModelList
    if (!$available) { throw 'The local Ollama service stopped responding.' }
    if ($available.models.name -contains $Model) { return }
    $body = @{model=$Model; stream=$false} | ConvertTo-Json -Compress
    $reply = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/pull' -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 7200 -MaximumRedirection 0
    if ($reply.status -ne 'success' -or (Get-SioModelList).models.name -notcontains $Model) {
        throw 'The local vision model did not finish downloading. Check disk space and internet, then retry.'
    }
}
