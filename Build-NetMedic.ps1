$ErrorActionPreference = 'Stop'
$Image = 'ghcr.io/scottmcintosh35/netmedic:local-1.15.1'
$Output = Join-Path (Split-Path -Parent $PSScriptRoot) 'netmedic-1.15.1.tar'
if (Test-Path -LiteralPath $Output) { throw "Move the existing $Output before exporting another copy." }
docker build --tag $Image "$PSScriptRoot"
if ($LASTEXITCODE -ne 0) { throw 'Docker build failed.' }
$Version = docker run --rm $Image --version
if ($LASTEXITCODE -ne 0 -or "$Version" -notmatch 'netmedic 1\.13\.2') { throw "Unexpected version: $Version" }
docker run --rm --entrypoint /bin/sh $Image -c 'test -x /usr/bin/ssh && test -x /usr/bin/ssh-keygen'
if ($LASTEXITCODE -ne 0) { throw 'OpenSSH check failed.' }
docker save --output "$Output" $Image
if ($LASTEXITCODE -ne 0) { throw 'Docker image export failed.' }
Write-Host "Ready for Portainer: $Output"
