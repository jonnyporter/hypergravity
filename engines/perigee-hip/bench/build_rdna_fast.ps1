# Build the same local gfx1100 server used in the Perigee comparisons.
# This script never downloads a model or changes the source checkout or SDK.
param(
  [Parameter(Mandatory=$true)][string]$Source,
  [Parameter(Mandatory=$true)][string]$OutputDirectory,
  [Parameter(Mandatory=$true)][string]$Rocm,
  [ValidateSet("configure","build","version")][string]$Phase="configure",
  [ValidateRange(1,64)][int]$Workers=3,
  [string]$Tools,
  [string]$Msvc='C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Tools\MSVC\14.29.30133',
  [string]$Sdk='C:\Program Files (x86)\Windows Kits\10',
  [string]$SdkVer='10.0.19041.0'
)
$ErrorActionPreference='Stop'
$Src=(Resolve-Path -LiteralPath $Source).Path
$Rocm=(Resolve-Path -LiteralPath $Rocm).Path
$expected='f4005fc5147c2f33e1ec85c7961bb82bf2212ef4'
$sha=& git -C $Src rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $sha -ne $expected) { throw "Use RDNA-FAST $expected" }
$dirty=& git -C $Src status --porcelain -uno
if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'The tracked files in RDNA-FAST must be clean' }
if ($Phase -eq 'configure') {
  if (Test-Path -LiteralPath $OutputDirectory) { throw 'Select a new build folder' }
  $null=New-Item -ItemType Directory -Path $OutputDirectory
}
$Out=(Resolve-Path -LiteralPath $OutputDirectory).Path
if ($Tools) {
  $tools=(Resolve-Path -LiteralPath $Tools).Path
  $env:PATH="$tools;$tools\cmake\data\bin;$env:PATH"
}
$env:HIP_PATH=$Rocm
$env:ROCM_PATH=$Rocm
$env:HIP_PLATFORM="amd"
$env:HIP_DEVICE_LIB_PATH="$Rocm\lib\llvm\amdgcn\bitcode"
$env:VCToolsInstallDir="$Msvc\"
$env:WindowsSdkDir="$Sdk\"
$env:WindowsSDKVersion="$SdkVer\"
$env:PATH="$Rocm\bin;$Rocm\lib\llvm\bin;$Msvc\bin\Hostx64\x64;$Sdk\bin\$SdkVer\x64;$env:PATH"
$env:INCLUDE="$Rocm\include;$Msvc\include;$Sdk\Include\$SdkVer\ucrt;$Sdk\Include\$SdkVer\shared;$Sdk\Include\$SdkVer\um;$Sdk\Include\$SdkVer\winrt"
if ($Phase -eq 'build' -and $Msvc -match '14\.29\.') {
  # Compatibility overlay for MSVC 14.29 STL, never edit the SDK or fork.
  $shim=Join-Path $Out 'msvc-1429'
  $null=New-Item -ItemType Directory -Force -Path $shim
  $header=Join-Path $shim 'functional'
  if (-not (Test-Path -LiteralPath $header -PathType Leaf)) {
    $srcFile=Join-Path $Msvc 'include\functional'
    $old='return reinterpret_cast<const _Fx*>(this->_Target(typeid(_Fx)));'
    $new='return reinterpret_cast<const _Fx*>(const_cast<void*>(this->_Target(typeid(_Fx))));'
    $text=[IO.File]::ReadAllText($srcFile)
    if (-not $text.Contains($old)) { throw 'Unexpected VS 2019 STL' }
    [IO.File]::WriteAllText($header,$text.Replace($old,$new))
  }
  $env:INCLUDE="$shim;$env:INCLUDE"
}
$env:LIB="$Rocm\lib;$Msvc\lib\x64;$Sdk\Lib\$SdkVer\ucrt\x64;$Sdk\Lib\$SdkVer\um\x64"
$env:CMAKE_PREFIX_PATH=$Rocm
$env:PYTHONDONTWRITEBYTECODE="1"
$cmake=(Get-Command cmake.exe -ErrorAction Stop).Source
$r=$Rocm.Replace('\','/')
$win=$Sdk.Replace('\','/')+"/bin/$SdkVer/x64"
$log=Join-Path $Out "rdna-$Phase.log"
if ($Phase -eq "configure") {
  $opts=@('-S',$Src,'-B',$Out,'-G','Ninja','-DCMAKE_BUILD_TYPE=Release',
    "-DCMAKE_C_COMPILER=$r/lib/llvm/bin/clang.exe","-DCMAKE_CXX_COMPILER=$r/lib/llvm/bin/clang++.exe",
    "-DCMAKE_RC_COMPILER=$win/rc.exe","-DCMAKE_MT=$win/mt.exe","-DCMAKE_PREFIX_PATH=$r",
    '-DGGML_HIP=ON','-DGPU_TARGETS=gfx1100','-DCMAKE_HIP_ARCHITECTURES=gfx1100',
    '-DGGML_HIP_GRAPHS=ON','-DGGML_HIP_NO_VMM=ON','-DGGML_HIP_FORCE_MMQ=ON',
    '-DGGML_CUDA_FA_ALL_QUANTS=ON','-DGGML_CUDA_GRAPHS=ON','-DGGML_NATIVE=ON',
    '-DGGML_OPENMP=ON','-DGGML_OPENMP_FETCH=OFF','-DGGML_SCHED_MAX_COPIES=4',
    '-DLLAMA_BUILD_SERVER=ON','-DLLAMA_BUILD_TOOLS=ON','-DLLAMA_BUILD_TESTS=OFF',
    '-DLLAMA_BUILD_EXAMPLES=OFF','-DLLAMA_BUILD_APP=OFF','-DLLAMA_OPENSSL=OFF',
    '-DLLAMA_BUILD_UI=OFF','-DLLAMA_USE_PREBUILT_UI=OFF','-DLLAMA_CONNECT=OFF',
    '-DFETCHCONTENT_FULLY_DISCONNECTED=ON')
  & $cmake @opts *> $log
} elseif ($Phase -eq "build") {
  & $cmake --build $Out --target llama-server --parallel $Workers *> $log
} else {
  & "$Out\bin\llama-server.exe" --version *> $log
}
$code=$LASTEXITCODE
Get-Content -LiteralPath $log -Tail 18
if ($code -ne 0) { throw "RDNA-FAST $Phase failed. See $log" }
