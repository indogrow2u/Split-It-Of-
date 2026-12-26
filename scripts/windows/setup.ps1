param([switch]$CheckOnly, [switch]$FromLauncher)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'dependencies.ps1')

function Test-SioPayload {
    $files = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'files.json') -Raw | ConvertFrom-Json
    foreach ($item in $files.PSObject.Properties) {
        $relative = $item.Name
        if ($relative -notmatch '^[a-zA-Z0-9_. /-]+$' -or $relative.StartsWith('/') -or $relative.Contains('..')) {
            throw 'Invalid package path. Extract a fresh copy of SIO.'
        }
        $sourceFile = Join-Path $sourceRoot $relative
        if ((Get-FileHash -LiteralPath $sourceFile).Hash -ne $item.Value) {
            throw "Package file changed or incomplete: $relative. Extract the ZIP again."
        }
    }
    return $files
}

function Test-SioEngine {
    & node.exe --input-type=module -e "import './src/index.js'; import ffmpeg from 'ffmpeg-static'; import {execFileSync} from 'node:child_process'; execFileSync(ffmpeg,['-version'],{windowsHide:true});"
    if ($LASTEXITCODE -ne 0) { throw 'The analyzer or FFmpeg could not start. Run the installer again.' }
}

try {
    $sourceRoot = Join-Path $PSScriptRoot 'app'
    $destination = Join-Path $env:LOCALAPPDATA 'SIO Video Assistant'
    $marker = Join-Path $destination '.sio-install'
    Write-Host 'Checking SIO package files...'
    $manifest = Test-SioPayload
    if ($CheckOnly) { Write-Output 'Package verified. Nothing installed.'; exit 0 }
    if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw 'This release requires 64-bit Windows on Intel or AMD.' }
    if (Get-Process -Name Resolve -ErrorAction SilentlyContinue) {
        throw 'Save your project and close Resolve before running Install SIO again.'
    }
    if (!$env:LOCALAPPDATA -or ($env:SIO_PACKAGE_DIR -and $env:SIO_PACKAGE_DIR -ne $destination)) {
        throw 'This account has a custom SIO location. Setup left it unchanged. Use the panel update for your existing installation.'
    }
    if ((Test-Path -LiteralPath $destination) -and !(Test-Path -LiteralPath $marker -PathType Leaf)) {
        throw "A folder already exists at $destination. No files were changed."
    }
    if (!(Test-Path -LiteralPath $destination)) {
        New-Item -ItemType Directory -Path $destination | Out-Null
        Set-Content -LiteralPath $marker -Value 'SIO Windows setup' -Encoding ASCII
    }
    $scratch = Join-Path $PSScriptRoot ('downloads-' + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $scratch | Out-Null
    Write-Output 'STEP 2 Preparing Node.js and npm'
    $nodeDir = Install-SioNode $destination $scratch
    $env:PATH = "$nodeDir;$env:PATH"
    $node = Join-Path $nodeDir 'node.exe'
    $npm = Join-Path $nodeDir 'node_modules\npm\bin\npm-cli.js'
    Write-Output 'STEP 3 Installing SIO, FFmpeg and text recognition'
    foreach ($item in $manifest.PSObject.Properties) {
        $target = Join-Path $destination $item.Name
        $parent = Split-Path -Parent $target
        if (!(Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        Copy-Item -LiteralPath (Join-Path $sourceRoot $item.Name) -Destination $target -Force
    }
    Push-Location -LiteralPath $destination
    try {
        if (!(Test-Path -LiteralPath '.env')) { Copy-Item -LiteralPath '.env.example' -Destination '.env' }
        $lock = (Get-FileHash -LiteralPath 'package-lock.json').Hash
        if ((Get-Content -LiteralPath $marker -Raw).Trim() -ne $lock -or
            !(Test-Path -LiteralPath 'node_modules\ffmpeg-static\ffmpeg.exe') -or
            !(Test-Path -LiteralPath 'node_modules\tesseract.js\package.json')) {
            & $node $npm ci --omit=dev --ignore-scripts --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { throw 'Dependency download failed. Check your internet connection and retry.' }
            & $node node_modules\ffmpeg-static\install.js
            if ($LASTEXITCODE -ne 0) { throw 'FFmpeg download failed. Check your connection and retry.' }
        }
        Test-SioEngine
        Set-Content -LiteralPath $marker -Value $lock -Encoding ASCII
        Write-Output 'STEP 4 Preparing Ollama on this computer'
        $ollamaExe = Install-SioOllama $scratch
        Start-SioOllama $ollamaExe
        Write-Output 'STEP 5 Checking and downloading the vision model'
        Install-SioModel 'qwen3-vl:2b-instruct'
    } finally { Pop-Location }
    if ($FromLauncher) { exit 0 }
    $installer = Join-Path $sourceRoot 'integrations\davinci\workflow-panel\install-workflow-panel.ps1'
    Write-Host 'Windows will request administrator approval to install the Resolve panel.'
    $panel = Start-Process -FilePath "$PSHOME\powershell.exe" -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File "' + $installer + '" -FromSetup')
    if ($panel.ExitCode -ne 0) { throw 'Resolve panel installation failed. Verify administrator access and retry.' }
    Write-Host 'SIO installed. Open Resolve > Workspace > Workflow Integrations > SIO Video Assistant.' -ForegroundColor Green
    Write-Host 'Click Integrate to choose your signed-in assistant.'
} catch {
    Write-Output "ERROR $($_.Exception.Message)"
    exit 1
}
