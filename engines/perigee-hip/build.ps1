# Perigee-HIP Build Script (Windows + ROCm/LLVM clang++ targeting gfx1100 RDNA3)
param(
    [ValidateSet("all", "bench", "engine", "trial", "tests", "control", "text", "lexical")]
    [string]$Target = "all",
    [switch]$DebugBuild,
    [string]$LlamaHeaders,
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "bin"),
    [string]$Rocm = $env:HIP_PATH,
    [string]$Msvc = $env:VCToolsInstallDir,
    [string]$Sdk = $env:WindowsSdkDir,
    [string]$SdkVer = $env:WindowsSDKVersion
)

$ErrorActionPreference = "Stop"

if (-not $Rocm -and $env:PERIGEE_RUNTIME) {
    $config = Join-Path $env:PERIGEE_RUNTIME 'executables.json'
    if (Test-Path -LiteralPath $config) {
        $core = (Get-Content -Raw -LiteralPath $config | ConvertFrom-Json).rocm_core
        if ($core) { $Rocm = Split-Path -Parent $core }
    }
}
if (-not $Rocm) {
    $root = $PSScriptRoot
    for ($level = 0; $level -lt 4; $level++) {
        $config = Join-Path $root 'hypergravity-runtime\executables.json'
        if (Test-Path -LiteralPath $config) {
            $core = (Get-Content -Raw -LiteralPath $config | ConvertFrom-Json).rocm_core
            if ($core) { $Rocm = Split-Path -Parent $core; break }
        }
        $root = Split-Path -Parent $root
        if (-not $root) { break }
    }
}
if (-not $Rocm) { throw 'Set HIP_PATH or pass -Rocm with the ROCm SDK root.' }
if (-not $Msvc) { $Msvc = 'C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Tools\MSVC\14.29.30133' }
if (-not $Sdk) { $Sdk = 'C:\Program Files (x86)\Windows Kits\10' }
if (-not $SdkVer) { $SdkVer = '10.0.19041.0' }

$env:PATH    = "$rocm\bin;$rocm\lib\llvm\bin;$sdk\bin\$sdkVer\x64;$env:PATH"
$env:INCLUDE = "$rocm\include;$msvc\include;$sdk\Include\$sdkVer\ucrt;$sdk\Include\$sdkVer\shared;$sdk\Include\$sdkVer\um"
$env:LIB     = "$rocm\lib;$msvc\lib\x64;$sdk\Lib\$sdkVer\ucrt\x64;$sdk\Lib\$sdkVer\um\x64"

$clang = "$rocm\lib\llvm\bin\clang++.exe"
$dir   = $PSScriptRoot
$outDir = $OutputDirectory
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

# Keep the build machine's path out of __FILE__ diagnostics in distributed binaries.
$optFlags = if ($DebugBuild) {
    @("-O2", "-g")
} else {
    @("-O3", "-fno-math-errno", "-fno-trapping-math", "-ffile-prefix-map=$dir=.", "-Xlinker", "/Brepro")
}
$manifest = Join-Path $dir "utf8.manifest"
$commonFlags = @(
    "-std=c++20",
    "--offload-arch=gfx1100",
    "--rocm-path=$rocm",
    "--rocm-device-lib-path=$rocm\lib\llvm\amdgcn\bitcode",
    "-D__HIP_PLATFORM_AMD__",
    "-D_CRT_SECURE_NO_WARNINGS",
    "-DNOMINMAX",
    "-I$rocm\include",
    "-I$dir",
    "-L$rocm\lib",
    "-lamdhip64",
    "-Xlinker", "/manifest:embed", "-Xlinker", "/manifestinput:$manifest",
    "-fuse-ld=lld"
) + $optFlags

function Build-HipExe {
    param([string]$Name, [string[]]$Sources)
    $outExe = Join-Path $outDir "$Name.exe"
    Write-Host "Building $Name.exe ..." -ForegroundColor Cyan
    $args = @("-x", "hip") + $Sources + $commonFlags + @("-o", $outExe)
    & $clang @args
    if ($LASTEXITCODE -ne 0) {
        throw "Build failed for $Name.exe (exit code $LASTEXITCODE)"
    }
    Write-Host "Built: $outExe" -ForegroundColor Green
}

if ($Target -in @("control", "text")) {
    $bench = Join-Path $dir "bench"
    if (-not (Test-Path -LiteralPath $bench)) { $bench = Join-Path (Split-Path -Parent $dir) "bench" }
}
if ($Target -in @("all", "lexical")) {
    $textExe = Join-Path $outDir 'perigee_text.exe'
    & $clang -std=c++20 -DNOMINMAX -D_CRT_SECURE_NO_WARNINGS -fuse-ld=lld -Xlinker /manifest:embed -Xlinker "/manifestinput:$manifest" -O3 (Join-Path $dir 'lexical_main.cpp') -o $textExe
    if ($LASTEXITCODE -ne 0) { throw "Build failed for perigee_text" }
    Write-Host "Built: $textExe" -ForegroundColor Green
}

if ($Target -eq "text") {
    $control = Join-Path $outDir 'text_control.exe'
    & $clang -std=c++20 -DNOMINMAX -D_CRT_SECURE_NO_WARNINGS -fuse-ld=lld -Xlinker /manifest:embed -Xlinker "/manifestinput:$manifest" -O3 (Join-Path $bench 'text_control.cpp') -o $control
    if ($LASTEXITCODE -ne 0) { throw "Build failed for TF-IDF control" }
    Write-Host "Built: $control" -ForegroundColor Green
}

# The independently linked llama.cpp comparison is optional and has no role
# in engine builds. Check its headers against the pinned DLL revision.
if ($Target -eq "control") {
    if (-not $LlamaHeaders) { throw 'Pass -LlamaHeaders with a checked b13741 include directory.' }
    & python (Join-Path $bench 'llama_headers.py') $LlamaHeaders
    if ($LASTEXITCODE -ne 0) { throw 'Could not verify llama.cpp headers' }
    $control = Join-Path $outDir 'llama_queue.exe'
    & $clang -std=c++20 -DNOMINMAX -D_CRT_SECURE_NO_WARNINGS -fuse-ld=lld -Xlinker /manifest:embed -Xlinker "/manifestinput:$manifest" -O3 "-I$LlamaHeaders" (Join-Path $bench 'llama_queue.cpp') -o $control
    if ($LASTEXITCODE -ne 0) { throw "Build failed for native llama.cpp control" }
    Write-Host "Built: $control" -ForegroundColor Green
}

if ($Target -eq "all" -or $Target -eq "tests") {
    $testExe = Join-Path $outDir 'perigee_tests.exe'
    & $clang -std=c++20 -DNOMINMAX -D_CRT_SECURE_NO_WARNINGS -fuse-ld=lld -Xlinker /manifest:embed -Xlinker "/manifestinput:$manifest" -O2 (Join-Path $dir "tests.cpp") -o $testExe
    if ($LASTEXITCODE -ne 0) { throw "Build failed for CPU tests" }
    & $testExe
    if ($LASTEXITCODE -ne 0) { throw "Perigee CPU tests failed" }
}

if ($Target -eq "all" -or $Target -eq "bench") {
    $benchSrc = Join-Path $dir "bench_main.hip"
    if (Test-Path $benchSrc) {
        Build-HipExe -Name "perigee_bench" -Sources @($benchSrc)
    } else {
        Write-Warning "bench_main.hip not found yet"
    }
}

if ($Target -eq "all" -or $Target -eq "engine") {
    $mainSrc = Join-Path $dir "main.cpp"
    if (Test-Path $mainSrc) {
        Build-HipExe -Name "perigee" -Sources @($mainSrc)
    } else {
        Write-Warning "main.cpp not found yet"
    }
}

if ($Target -eq "all" -or $Target -eq "trial") {
    Build-HipExe -Name "perigee_trial" -Sources @((Join-Path $dir "trial.cpp"))
}
