# Offline behavioral tests. No installers, live downloads, or model changes.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\scripts\windows\dependencies.ps1')
Add-Type -AssemblyName System.IO.Compression.FileSystem
$temp = Join-Path ([IO.Path]::GetTempPath()) ('SIO fixture ' + [Guid]::NewGuid())
New-Item -ItemType Directory -Path $temp | Out-Null
function Assert-True($Value, $Message) { if (!$Value) { throw $Message } }
$nodeArchive = 'node-v24.12.3-win-x64.zip'
$downloads = [Collections.Generic.List[string]]::new()
$publishers = [Collections.Generic.List[string]]::new()
$fixture = Join-Path $temp 'source'
$fixtureNode = Join-Path $fixture 'node-v24.12.3-win-x64'
New-Item -ItemType Directory -Path $fixtureNode -Force | Out-Null
Set-Content -LiteralPath (Join-Path $fixtureNode 'node.exe') -Value 'Not an executable'
$archive = Join-Path $temp 'fixture.zip'
[IO.Compression.ZipFile]::CreateFromDirectory($fixture,$archive)
$checksum = (Get-FileHash -LiteralPath $archive).Hash
function Get-SioDownload([string]$Url,[string]$File) {
    $downloads.Add($Url)
    if ($Url -eq 'https://nodejs.org/dist/latest-v24.x/SHASUMS256.txt') {
        Set-Content -LiteralPath $File -Value "$checksum  $nodeArchive"
    } elseif ($Url -eq "https://nodejs.org/dist/latest-v24.x/$nodeArchive") {
        Copy-Item -LiteralPath $archive -Destination $File
    } elseif ($Url -eq 'https://ollama.com/download/OllamaSetup.exe') {
        Set-Content -LiteralPath $File -Value 'Not an executable'
    } else { throw "Unexpected download $Url" }
}
function Test-SioNode($Directory) {
    return $Directory.StartsWith($temp) -and (Test-Path -LiteralPath (Join-Path $Directory 'node.exe'))
}
function Get-AuthenticodeSignature($LiteralPath) {
    $certificate = [pscustomobject]@{}
    $certificate | Add-Member -MemberType ScriptMethod -Name GetNameInfo -Value {
        param($kind, $issuer)
        return $script:publisher
    }
    $publishers.Add($script:publisher)
    return [pscustomobject]@{ Status='Valid'; SignerCertificate=$certificate }
}
$script:publisher = 'OpenJS Foundation'
$dest = Join-Path $temp 'app'
New-Item -ItemType Directory -Path $dest | Out-Null
$nodeDir = Install-SioNode $dest $temp
Assert-True ($nodeDir -eq (Join-Path $dest 'runtime')) 'Wrong private Node directory'
Assert-True ((Install-SioNode $dest $temp) -eq $nodeDir -and $downloads.Count -eq 2) 'Existing Node downloaded twice'
$checksum = '0' * 64
$bad = Join-Path $temp 'bad'
New-Item -ItemType Directory -Path $bad | Out-Null
try { Install-SioNode $bad $bad; throw 'Unexpected success' } catch {
    Assert-True ($_.Exception.Message -like '*verification failed*') 'Corrupt archive was accepted'
}
$script:ollama = $null
function Find-SioOllama { return $script:ollama }
function Start-Process($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru) {
    if ($ArgumentList -eq 'serve') { $script:running=$true; return }
    Assert-True ($ArgumentList -match '/VERYSILENT' -and $ArgumentList -match '/NORESTART') 'Unexpected installer flags'
    $script:ollama = 'C:\Test\Ollama\ollama.exe'
    $process = [pscustomobject]@{ExitCode=0}
    $process | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { return $true }
    return $process
}
try { Install-SioOllama $temp; throw 'Unexpected success' } catch {
    Assert-True ($_.Exception.Message -like '*signed by Ollama*') 'Wrong installer publisher accepted'
}
$script:publisher = 'Ollama Inc.'
$exe = Install-SioOllama $temp
Assert-True ($exe -and (Install-SioOllama $temp) -eq $exe -and $downloads.Count -eq 6) 'Ollama was not reused'
$script:running = $false
$script:pulls = 0
$script:models = @()
function Invoke-RestMethod($Uri,$Method,$Body,$ContentType,$TimeoutSec,$MaximumRedirection) {
    if (!$script:running) { throw 'Service stopped' }
    if ($Uri -eq 'http://127.0.0.1:11434/api/tags') { return @{models=$script:models} }
    if ($Uri -ne 'http://127.0.0.1:11434/api/pull' -or $Method -ne 'Post') { throw 'Unexpected model request' }
    $request = $Body | ConvertFrom-Json
    $script:pulls++
    $script:models = @([pscustomobject]@{name=$request.model})
    return @{status='success'}
}
Start-SioOllama $exe
Install-SioModel 'qwen3-vl:2b-instruct'
Install-SioModel 'qwen3-vl:2b-instruct'
Assert-True ($script:pulls -eq 1) 'Model download did not run exactly once'
Write-Output 'PASS: new and existing Node, checksum rejection, publisher rejection, Ollama install, start, model pull and reuse'
