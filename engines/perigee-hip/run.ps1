# Run a local build without changing machine or user environment settings.
# Pass native CLI flags through, e.g. .\run.ps1 --ctx 131072 --plan
$ErrorActionPreference = "Stop"
if ($args.Count -gt 0 -and $args[0] -eq '--lexical') {
    $textExe = Join-Path $PSScriptRoot 'bin\perigee_text.exe'
    if (-not (Test-Path -LiteralPath $textExe -PathType Leaf)) {
        throw "Run .\build.ps1 -Target lexical first."
    }
    $textArgs = @($args | Select-Object -Skip 1)
    & $textExe @textArgs
    exit $LASTEXITCODE
}
$program = Join-Path $PSScriptRoot 'bin\perigee.exe'
if (-not (Test-Path -LiteralPath $program -PathType Leaf)) {
    throw "Run .\build.ps1 -Target engine first."
}
$runtime = $env:PERIGEE_RUNTIME
if (-not $runtime) {
    $base = $PSScriptRoot
    for ($i=0; $i -lt 4 -and $base; ++$i) {
        $candidate = Join-Path $base 'hypergravity-runtime'
        if (Test-Path -LiteralPath (Join-Path $candidate 'models') -PathType Container) {
            $runtime = $candidate
            break
        }
        $base = Split-Path -Parent $base
    }
}
$oldPath = $env:PATH
$oldRoot = $env:PERIGEE_RUNTIME
try {
    if ($runtime) {
        $env:PERIGEE_RUNTIME = $runtime
        $config = Join-Path $runtime 'executables.json'
        if (Test-Path -LiteralPath $config -PathType Leaf) {
            $rocm = Get-Content -Raw -LiteralPath $config | ConvertFrom-Json
            $dirs = @($rocm.rocm_core, $rocm.rocm_lib) | Where-Object {
                $_ -and (Test-Path -LiteralPath $_ -PathType Container)
            }
            if ($dirs) { $env:PATH = (@($dirs) + $oldPath) -join ';' }
        }
    }
    if ($env:HIP_PATH) {
        $env:PATH = (Join-Path $env:HIP_PATH 'bin') + ';' + $env:PATH
    }
    if ($args.Count -gt 0 -and $args[0] -eq '--check') {
        if ($args.Count -ne 1) { throw "Run .\run.ps1 --check by itself." }
        $tests = Join-Path $PSScriptRoot 'bin\perigee_tests.exe'
        $bench = Join-Path $PSScriptRoot 'bin\perigee_bench.exe'
        foreach ($file in @($tests,$bench)) {
            if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
                throw "Missing $file. Run .\build.ps1 -Target all."
            }
        }
        $root = if ($runtime) { $runtime } else { 'C:\Developer\hypergravity-runtime' }
        $model = Join-Path $root 'models\Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf'
        $draft = Join-Path $root 'models\dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf'
        foreach ($file in @($model,$draft)) {
            if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
                throw "Missing $file. Set PERIGEE_RUNTIME to the folder containing models."
            }
        }
        Write-Host 'Checking both model layouts and the default allocation plan...'
        & $program --plan
        if ($LASTEXITCODE -ne 0) { throw "Model validation failed." }
        & $tests $model $draft
        if ($LASTEXITCODE -ne 0) { throw "CPU or tokenizer tests failed." }
        Write-Host 'Checking GPU calculations with real model weights...'
        & $bench $model --check
        if ($LASTEXITCODE -ne 0) { throw "GPU verification failed." }
        Write-Host 'Perigee passed the model, CPU, tokenizer and GPU checks.'
    } elseif ($args.Count -gt 0 -and $args[0] -eq '--vote') {
        $voteArgs = @($args | Select-Object -Skip 1)
        & python (Join-Path $PSScriptRoot 'vote.py') @voteArgs
    } else {
        & $program @args
        if ($args.Count -eq 1 -and $args[0] -eq '--help') {
            Write-Host '  .\run.ps1 --check     Verify both models and run the CPU and GPU tests'
        }
    }
    $status = $LASTEXITCODE
} finally {
    $env:PATH = $oldPath
    $env:PERIGEE_RUNTIME = $oldRoot
}
exit $status
