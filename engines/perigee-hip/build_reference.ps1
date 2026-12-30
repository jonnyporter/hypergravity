# Build the old engine exactly as stored in Git, with only the test
# harness and compiler settings borrowed from the working tree.
param(
    [Parameter(Mandatory = $true)]
    [string]$OutputDirectory,
    [string]$Revision,
    [switch]$CompareLookup
)

$ErrorActionPreference = "Stop"
$root = git -C $PSScriptRoot rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0) { throw "Run from a Git checkout." }
$relative = (git -C $PSScriptRoot rev-parse --show-prefix).TrimEnd('/')
if (-not $Revision) {
    $Revision = switch ($relative) {
        'perigee' { '540f0ef74e0965ee152b52358832992cbe6aaedc' }
        'engines/perigee-hip' { '038917bcf7c43e1e73dfaa4ff3b224a33697503b' }
        default { throw "Unknown checkout layout. Pass -Revision with the full reference commit ID." }
    }
}
if ($Revision -notmatch '^[a-fA-F0-9]{40}$') { throw "Expected a full commit ID." }
if (Test-Path -LiteralPath $OutputDirectory) { throw "Choose a new reference directory." }
$destination = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$archive = Join-Path $destination "reference.zip"
git -C $root archive --format=zip "--output=$archive" "$Revision^{tree}:$relative"
if ($LASTEXITCODE -ne 0) { throw "Cannot export the reference tree. Check local history." }
Expand-Archive -LiteralPath $archive -DestinationPath $destination
foreach ($file in @('trial.cpp','build.ps1','utf8.manifest')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $destination -Force
}
$Revision | Set-Content -LiteralPath (Join-Path $destination "revision.txt") -Encoding ascii
& (Join-Path $destination "build.ps1") -Target trial -OutputDirectory $destination
if ($CompareLookup) {
    $original = Get-Content (Join-Path $destination "guesser.hpp") -Raw
    $start = $original.IndexOf("static constexpr int GUESSER_MOST")
    $end = $original.IndexOf("class ProjectIndex")
    if ($start -lt 0 -or $end -le $start) { throw "Unrecognized reference lookup class." }
    ("namespace old {" + $original.Substring($start,$end-$start) + "}") |
        Set-Content -Encoding utf8 (Join-Path $destination "old_lookup.inc")
    $exe = Join-Path $destination "lookup_bench.exe"
    # The build script has configured PATH, INCLUDE and LIB for this process.
    & clang++.exe -std=c++20 -DNOMINMAX -D_CRT_SECURE_NO_WARNINGS -fuse-ld=lld -O3 "-I$destination" (Join-Path $PSScriptRoot "lookup_bench.cpp") -o $exe
    if ($LASTEXITCODE -ne 0) { throw "Lookup comparison did not compile." }
    & $exe | Tee-Object -FilePath (Join-Path $destination "lookup-results.txt")
    if ($LASTEXITCODE -ne 0) { throw "Lookup decisions diverged." }
}
