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
if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Force }
# Write the zip entry by entry with "/" separators: ZipFile.CreateFromDirectory in
# Windows PowerShell 5.1 (.NET Framework) stores "\" in entry names, which is not
# valid ZIP and breaks extraction outside Windows.
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$root = (Resolve-Path -LiteralPath $work).Path.TrimEnd('\') + '\'
$stream = [System.IO.File]::Open($dest, [System.IO.FileMode]::CreateNew)
$archive = New-Object System.IO.Compression.ZipArchive($stream, [System.IO.Compression.ZipArchiveMode]::Create)
try {
    Get-ChildItem -LiteralPath $work -Recurse -File | ForEach-Object {
        $entryName = $_.FullName.Substring($root.Length) -replace '\\', '/'
        [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $archive, $_.FullName, $entryName, [System.IO.Compression.CompressionLevel]::Optimal)
    }
} finally {
    $archive.Dispose()
    $stream.Dispose()
}

# Check the new zip: "/" separators only, and the signed executables are inside
$zipCheck = [System.IO.Compression.ZipFile]::OpenRead($dest)
try {
    $names = @($zipCheck.Entries | ForEach-Object { $_.FullName })
    if ($names | Where-Object { $_.Contains('\') }) { throw "Signed zip has '\' in entry names" }
    foreach ($f in $Files) {
        if (($f -replace '\\', '/') -notin $names) { throw "Signed zip is missing $f" }
    }
    Write-Host ("Signed zip: {0} files" -f $names.Count)
} finally { $zipCheck.Dispose() }

Remove-Item -Recurse -Force -LiteralPath $work
Write-Host "Signed package: $dest"
