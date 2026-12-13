# Signs the executables inside a Windows release zip with the code signing
# certificate available on this machine (Certum SimplySign virtual card) and
# writes the signed zip, with the same file name, into OutDir.
#
# Runs on the self-hosted runner labelled "codesign". The runner's .env file
# must define CODESIGN_SHA1 (certificate thumbprint) and may define SIGNTOOL
# (full path to signtool.exe).
param(
    [Parameter(Mandatory = $true)] [string]   $Zip,
    [Parameter(Mandatory = $true)] [string]   $OutDir,
    [Parameter(Mandatory = $true)] [string[]] $Files   # paths relative to the zip root
)
$ErrorActionPreference = 'Stop'

if (-not $env:CODESIGN_SHA1) {
    throw "CODESIGN_SHA1 is not set: add it to the .env file in the runner folder."
}

$signtool = $env:SIGNTOOL
if (-not $signtool) {
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        $signtool = $cmd.Source
    } else {
        $signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin" -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -like '*\x64\*' } |
            Sort-Object FullName -Descending |
            Select-Object -First 1 -ExpandProperty FullName
    }
}
if (-not $signtool) { throw "signtool.exe not found: install the Windows SDK Signing Tools." }
Write-Host "signtool: $signtool"

$work = Join-Path $env:RUNNER_TEMP ("sign-" + [guid]::NewGuid().ToString('N'))
Expand-Archive -LiteralPath $Zip -DestinationPath $work

foreach ($f in $Files) {
    $p = Join-Path $work $f
    if (-not (Test-Path -LiteralPath $p)) { throw "File to sign not found in the zip: $f" }

    $ok = $false
    for ($i = 1; $i -le 3 -and -not $ok; $i++) {
        & $signtool sign /sha1 $env:CODESIGN_SHA1 /fd sha256 /tr http://time.certum.pl /td sha256 /v $p
        if ($LASTEXITCODE -eq 0) { $ok = $true } else { Write-Host "signtool sign failed (attempt $i), retrying..."; Start-Sleep -Seconds 10 }
    }
    if (-not $ok) { throw "signtool sign failed for $f (is SimplySign Desktop open and logged in?)" }

    & $signtool verify /pa /v $p
    if ($LASTEXITCODE -ne 0) { throw "signtool verify failed for $f" }
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$dest = Join-Path (Resolve-Path $OutDir).Path (Split-Path $Zip -Leaf)
$top = Get-ChildItem -LiteralPath $work | Select-Object -ExpandProperty Name
& tar.exe -a -c -f $dest -C $work @top
if ($LASTEXITCODE -ne 0) { throw "Could not create the signed zip" }

Remove-Item -Recurse -Force -LiteralPath $work
Write-Host "Signed package: $dest"
