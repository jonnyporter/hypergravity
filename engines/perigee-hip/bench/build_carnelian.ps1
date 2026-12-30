# Compile the tagged upstream strata-glimmer sources with Windows ROCm.
# GPU and CPU translation units mirror engine/src/glimmer/CMakeLists.txt.
param(
    [Parameter(Mandatory=$true)][string]$Source,
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [Parameter(Mandatory=$true)][string]$Rocm,
    [string]$Msvc='C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Tools\MSVC\14.29.30133',
    [string]$Sdk='C:\Program Files (x86)\Windows Kits\10',
    [string]$SdkVer='10.0.19041.0',
    [string]$BlasHeaders,
    [switch]$Resume
)
$ErrorActionPreference='Stop'
$commit=(git -C $Source rev-parse HEAD).Trim()
if ($commit -ne "efc077c9c56449efb5ed4a1ab2e0df322d9572dc") { throw 'Use Carnelian v2026.12.15' }
$dirty=& git -C $Source status --porcelain -uno
if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'Use an unmodified Carnelian checkout' }
$engine=Join-Path $Source 'engine'
$src=Join-Path $engine 'src\glimmer'
$out=$OutputDirectory
$env:PATH="$Rocm\bin;$Rocm\lib\llvm\bin;$Sdk\bin\$SdkVer\x64;$env:PATH"
$env:INCLUDE="$Rocm\include;$Msvc\include;$Sdk\Include\$SdkVer\ucrt;$Sdk\Include\$SdkVer\shared;$Sdk\Include\$SdkVer\um"
$env:LIB="$Rocm\lib;$Msvc\lib\x64;$Sdk\Lib\$SdkVer\ucrt\x64;$Sdk\Lib\$SdkVer\um\x64"
$clang="$Rocm\lib\llvm\bin\clang++.exe"
$manifest="$engine\cmake\strata-utf8.manifest"
$base=@('-std=c++20','-O3','-DNDEBUG','-DSTRATA_GLIMMER_HIP=1','-DSTRATA_VISION_CUDA=1',
        '-DSTRATA_GLIMMER_HAS_HIPBLASLT=0','-D_CRT_SECURE_NO_WARNINGS','-DNOMINMAX',
        '-DGLIMMER_VERSION="0.1.95"','-D__HIP_PLATFORM_AMD__','-Wno-unused-value',
        "-I$src","-I$engine\third_party\stb","-I$engine\include","-I$Rocm\include")
if ($BlasHeaders) {$base+=@('-idirafter',$BlasHeaders)}
$gpu=@('-x','hip','-DSTRATA_USE_HIP=1','--offload-arch=gfx1100',"--rocm-path=$Rocm",
       "--rocm-device-lib-path=$Rocm\lib\llvm\amdgcn\bitcode")
$avx2=@('-mavx2','-mfma','-mf16c')
$avx512=@('-mavx512f','-mavx512bw','-mavx512vl','-mavx512dq','-mavx512vnni')+$avx2
$files=@('glimmer_main.cpp','glimmer_cpu_ffn_base.cpp','glimmer_cpu_ffn_avx2.cpp','glimmer_cpu_ffn_avx512.cpp',
         'glimmer_vision.cpp','glimmer_vision_avx2.cpp','glimmer_vision_avx512.cpp',
         'hip\glimmer_hip_engine.cu','hip\glimmer_hip_quant.cu','hip\glimmer_vision_hip.cu')
New-Item -ItemType Directory -Force -Path $out | Out-Null
$objects=@()
foreach ($file in $files) {
    $obj=Join-Path $out ([IO.Path]::GetFileNameWithoutExtension($file)+'.obj')
    $objects+=$obj
    if ($Resume -and (Test-Path -LiteralPath $obj)) {continue}
    if ($file.EndsWith('.cu')) {
        $opts=$base+$gpu
    } else {
        $opts=$base+@('-ffp-contract=off')
        if ($file.EndsWith('_avx512.cpp')) {$opts+=$avx512}
        elseif ($file.EndsWith('_avx2.cpp')) {$opts+=$avx2}
        else {$opts+=@('-msse4.2','-mno-avx','-mno-fma','-mno-f16c')}
    }
    Write-Output "Compiling $file"
    & $clang @opts -c (Join-Path $src $file) -o $obj
    if ($LASTEXITCODE) {throw "Failed to build $file"}
}
$libs=@("-L$Rocm\lib",'-lamdhip64','-ldxgi','-fuse-ld=lld','-Xlinker','/manifest:embed',
        '-Xlinker',"/manifestinput:$manifest",'-Xlinker','/STACK:33554432')
& $clang @objects @libs -o (Join-Path $out 'strata-glimmer.exe')
if ($LASTEXITCODE) {throw 'Failed to link strata-glimmer'}
Get-FileHash -LiteralPath (Join-Path $out 'strata-glimmer.exe') | Format-List
