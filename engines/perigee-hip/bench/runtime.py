"""Pinned llama.cpp server, always bound to loopback. No downloads on startup."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile

from fetch import ROOT, MODEL
from gpu import Monitor

RUNTIME = ROOT.parent
LOGS = RUNTIME / 'logs'
BUILDS = {
    'vulkan': ('Vulkan0', '8e1d647036d8b755c55bcba6d0fd826a0cfed07acfe918573f5dd42f0866b615'),
    'rocm-10.0': ('ROCm0', 'cca0ad564e328add05a1438f5e8f15c58fd6480f2b4dd8fcbf0d689c7f92b77f'),
}
# Keep the original pinned distribution for reproducible historical runs.
# Alternate servers share the same local GGUF and use their own backend files.
NEXT = {
    'vulkan': '160ac9b063b8063ce18e9b60c392f868a93806221f6881d2e2072bd0421b0a3b',
    'rocm-10.0': 'fa30c3a299400ef762f2f30f4d3e9ff5d5f93b9d380f00b3405942b85abcc14d',
}
RDNA = 'rdna1216'
RDNA_COMMIT = 'f4005fc5147c2f33e1ec85c7961bb82bf2212ef4'
RDNA_BUILD = Path(os.environ.get('PERIGEE_RDNA_BUILD',RUNTIME/'perigee-lab'/'rd-build'))
ROCM102 = Path(os.environ.get('PERIGEE_ROCM102',RUNTIME/'perigee-lab'/'rocm102'))
LM_STUDIO = {
    'llama-server.exe':'2a19855bc62455d4c0acce004683473d0b02f5891b287c6363f7e55dca5a2074',
    'llama.dll':'285a2265e05af82eeea1c275d1ba7ffabd51fbb119cc8eaa3562b9dd9a8165f6',
    'llama-server-impl.dll':'6752fd0c04aada61e7c4ba0a4cf76ce509a8c668d80f66bd4404af5c309daeaa',
    'ggml-vulkan.dll':'2066a289f4b0e8fb20d39e4f68799ee6feb2a439a56285718dda0ae68f27f1cb',
    'ggml-base.dll':'48e823d3c3c4300c0cfba6f564e80632ab45280233376520c3fa6fb48504c30d',
    'llama-common.dll':'4afdcc559b165077a0a9d5797e7455e64bf1f82c195dc6b1fe8d5ce2b2c0e4d0',
}
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def verify(path, expected):
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != expected:
            raise ValueError(f'SHA-256 mismatch for {path.name}')


def environment(backend,build='b13741'):
    env = {k: v for k, v in os.environ.items() if not k.startswith('LLAMA_ARG_')}
    if build==RDNA:
        if backend!='rocm-10.0':
            raise ValueError('RDNA-FAST uses the HIP backend')
        env.update(GGML_CUDA_NO_PINNED='1',LLAMA_MAX_QUEUED='3')
        env['PATH'] = os.pathsep.join((str(ROCM102/'bin'), env['PATH']))
        return env
    if backend == 'rocm-10.0':
        # Prefer the explicitly configured wheel paths. The process-local app
        # data directory can differ from the one used to install the SDK.
        config = RUNTIME / 'executables.json'
        if config.is_file():
            settings = json.loads(config.read_text(encoding='utf-8-sig'))
            lib = Path(settings.get('rocm_lib') or '.')
            core = Path(settings.get('rocm_core') or '.')
            if (lib.is_absolute() and core.is_absolute() and (lib / 'hipblas.dll').is_file()
                    and (lib / 'rocblas/library/TensileLibrary_lazy_gfx1100.dat').is_file()
                    and (core / 'amdhip64_7.dll').is_file()):
                env['PATH'] = os.pathsep.join((str(lib), str(core), env['PATH']))
                return env
        packages = Path(os.environ['LOCALAPPDATA']) / 'uv/cache/archive-v0'
        # The upstream ZIP omits hipBLAS. Use installed AMD wheels for this child only.
        lib = next(p.parent for p in packages.glob('*/_rocm_sdk_libraries_custom/bin/hipblas.dll')
                   if (p.parent / 'rocblas/library/TensileLibrary_lazy_gfx1100.dat').exists())
        core = next(p.parent for p in packages.glob('*/_rocm_sdk_core/bin/amdhip64_7.dll'))
        env['PATH'] = os.pathsep.join((str(lib), str(core), env['PATH']))
    return env


def server_exe(backend,build='b13741'):
    if backend in BUILDS:
        if build=='b13741':
            return RUNTIME/backend/'llama-server.exe'
        if build=='b13802':
            return RUNTIME/'llama-b13802'/backend/'llama-server.exe'
        if build==RDNA and backend=='rocm-10.0':
            return RDNA_BUILD/'bin/llama-server.exe'
        if build=='lms290' and backend=='vulkan':
            return (Path.home()/'.lmstudio/extensions/backends'/
                    'llama.cpp-win-x86_64-vulkan-avx2-2.90.0/llama-server.exe')
    raise ValueError('Unsupported build or backend')


def verify_distribution(backend,build):
    folder=server_exe(backend,build).parent
    if build==RDNA:
        # A local build has no release ZIP. Check the source checkout and
        # compare its version to the running binary in preflight().
        cache=(RDNA_BUILD/'CMakeCache.txt').read_text(encoding='utf-8')
        source,=[line.split('=',1)[1] for line in cache.splitlines()
                 if line.startswith('CMAKE_HOME_DIRECTORY:INTERNAL=')]
        def git(*args):
            return subprocess.check_output(['git','-C',source,*args],text=True,timeout=20).strip()
        if git('rev-parse','HEAD')!=RDNA_COMMIT or git('status','--porcelain','-uno'):
            raise ValueError('Use a clean RDNA-FAST v1.2.16 checkout')
        if not all((folder/name).is_file() for name in
                   ('llama-server.exe','llama.dll','ggml-base.dll','ggml-hip.dll')):
            raise ValueError('Incomplete RDNA-FAST build')
        return
    if build=='lms290':
        for filename,sha in LM_STUDIO.items():
            verify(folder/filename,sha)
        return
    archive=folder.parent/f'llama-{build}-bin-win-{backend}-x64.zip'
    verify(archive,BUILDS[backend][1] if build=='b13741' else NEXT[backend])
    with zipfile.ZipFile(archive) as dist:
        for name in ('llama-server.exe','llama.dll','ggml-base.dll',
                     'ggml-vulkan.dll' if backend=='vulkan' else 'ggml-hip.dll'):
            with dist.open(name) as f:
                verify(folder/name,hashlib.file_digest(f,'sha256').hexdigest())


def preflight(backend,build='b13741'):
    device = BUILDS[backend][0]
    exe = server_exe(backend,build)
    verify_distribution(backend,build)
    def info(option):
        return subprocess.check_output([exe, option], env=environment(backend,build), text=True,
                                       stderr=subprocess.STDOUT, timeout=60)
    version, available, help_text = info('--version'), info('--list-devices'), info('--help')
    marker='commit 63cce87' if build=='lms290' else ('build '+build[1:])
    if build==RDNA:
        marker=RDNA_COMMIT[:7]
    if marker not in version or device + ': AMD Radeon RX 7900 XTX' not in available:
        raise RuntimeError(version + available)
    for param in ('draft-dflash' if build==RDNA else 'draft-dflash2', '--spec-draft-n-max', '--spec-draft-ngl', '--spec-draft-model',
                  '--reasoning-effort', '--cache-type-k', '--cache-type-v', '--fit',
                  '--spec-draft-p-min', '--slot-save-path', '--spec-ngram-simple-size-n',
                  '--spec-ngram-simple-size-m', '--spec-ngram-simple-min-hits'):
        if param not in help_text:
            raise RuntimeError(f'Unsupported flag {param}')
    return version.strip() + '\n' + available.strip()


def flags(backend, n, port, smoke=False, *, slot_path=None, lookup=False, p_min=None,
          host_embeddings=False, ubatch=None, parallel=1, context=32768, swa_full=False,
          build='b13741',kv='f16',draft_kv='f16',mixed=False,load_mode=None,draft_ubatch=None):
    if not (1 <= parallel <= 64 and 1024*parallel <= context <= 1048576):
        raise ValueError('Invalid slot or context count')
    if ubatch is not None and ubatch not in (64,128,256,512,1024,2048):
        raise ValueError('Unexpected physical batch size')
    if kv not in ('f16','q8_0') or draft_kv not in ('f16','q8_0'):
        raise ValueError('Unsupported cache')
    if (mixed and not n) or (draft_kv!='f16' and not n):
        raise ValueError('A mixed or quantized draft requires DFlash')
    if load_mode not in (None,'mmap','none'):
        raise ValueError('Invalid loading mode')
    if draft_ubatch is not None and (not n or draft_ubatch not in (64,128,256,512,1024)):
        raise ValueError('Invalid draft batch size')
    if smoke and (load_mode or draft_ubatch or slot_path or lookup or p_min is not None or host_embeddings or ubatch or swa_full):
        raise ValueError('Embedding checks cannot test text optimizations')
    if lookup and n:
        raise ValueError('Measure prompt lookup independently')
    if p_min is not None and (not n or not 0 <= p_min <= 1):
        raise ValueError('A cutoff requires a positive DFlash-2 length and a valid probability')
    dev = BUILDS[backend][0]
    tables = 'CPU' if host_embeddings else dev
    args = [str(server_exe(backend,build)), '--host', '127.0.0.1', '--port', str(port),
            '--offline', '--no-webui', '--no-mmproj', '--fit', 'off', '--parallel', str(parallel),
            '--device', dev, '--gpu-layers', 'all', '--cache-ram', '0', '--log-timestamps',
            '--verbosity', '4', '--perf', '--log-colors', 'off', '--cors-origins', 'localhost',
            '--no-cache-idle-slots', '--override-tensor', f'token_embd.weight={tables}']
    if smoke:
        local = Path.home() / '.lmstudio/.internal/bundled-models'
        return args + ['--model', str(next(local.rglob('nomic-embed*.gguf'))),
                       '--embeddings', '--pooling', 'mean', '--ctx-size', '512']
    args += ['--model', str(ROOT / MODEL), '--ctx-size', str(context), '--flash-attn', 'on',
             '--cache-type-k', kv, '--cache-type-v', kv, '--jinja',
             '--reasoning-effort', 'medium', '--alias', 'muse', '--no-context-shift']
    if load_mode is not None or build==RDNA:
        args+=['--load-mode',load_mode or 'mmap']
    if build==RDNA:
        args+=['--gpu-keepalive-ms','2000','--batch-size','2048']
        if n:
            args+=['--spec-draft-sampling','greedy']
    if n and (draft_ubatch or build==RDNA):
        args+=['--spec-draft-n-ubatch',str(draft_ubatch or 256)]
    if swa_full:
        args.append('--swa-full')
    if ubatch:
        args += ['--ubatch-size',str(ubatch)]
    if slot_path is not None:
        args += ['--slots', '--slot-save-path', str(slot_path)]
    if lookup or mixed:
        args += ['--spec-ngram-simple-size-n','8','--spec-ngram-simple-size-m','32',
                 '--spec-ngram-simple-min-hits','1']
        if lookup:
            return args+['--spec-type','ngram-simple']
    if n == 0:
        return args + ['--spec-type', 'none']
    if p_min is not None:
        args += ['--spec-draft-p-min', str(p_min)]
    if n not in (3, 5, 7, 10, 15):
        raise ValueError('Unexpected draft length')
    algorithm=('ngram-simple,' if mixed else '')+('draft-dflash' if build==RDNA else 'draft-dflash2')
    return args + ['--spec-type', algorithm, '--spec-draft-model', str(ROOT / ('dflash-' + MODEL)),
                   '--spec-draft-override-tensor', f'token_embd.weight={tables}',
                   '--spec-draft-device', dev, '--spec-draft-ngl', 'all', '--spec-draft-n-max', str(n),
                   '--spec-draft-type-k', draft_kv, '--spec-draft-type-v', draft_kv]


def request(base, route, data=None, timeout=120):
    payload = None if data is None else json.dumps(data).encode()
    req = urllib.request.Request(base + route, payload, {'Content-Type': 'application/json'})
    return HTTP.open(req, timeout=timeout)


def post(base, route, data):
    with request(base, route, data) as result:
        return json.load(result)


@contextlib.contextmanager
def server(backend, n, log, *, smoke=False, until=float('inf'), slot_path=None, lookup=False,
           p_min=None, host_embeddings=False, ubatch=None, parallel=1, context=32768, swa_full=False,
           build='b13741',kv='f16',draft_kv='f16',mixed=False,load_mode=None,draft_ubatch=None,
           on_start=None):
    port=_local_port()
    args = flags(backend, n, port, smoke, slot_path=slot_path, lookup=lookup, p_min=p_min,
                 host_embeddings=host_embeddings, ubatch=ubatch, parallel=parallel, context=context, swa_full=swa_full,
                 build=build, kv=kv, draft_kv=draft_kv, mixed=mixed,
                 load_mode=load_mode, draft_ubatch=draft_ubatch)
    with _serve(log,port,args,environment(backend,build),until,on_start) as worker:
        yield worker


def _local_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]


def tokenizer_flags(port):
    # Use the identical executable, GGUF, Jinja renderer and tokenizer.
    # Request preparation never runs the forward pass. Mapping CPU weights
    # avoids a multi-gigabyte transfer and possible eviction before timing.
    return [str(server_exe('rocm-10.0')), '--host','127.0.0.1','--port',str(port),
            '--offline','--no-webui','--no-mmproj','--fit','off','--parallel','1',
            '--device','none','--gpu-layers','0','--no-kv-offload','--no-op-offload',
            '--threads','4','--threads-batch','4','--ubatch-size','64','--batch-size','128',
            '--verbosity','4','--no-warmup','--no-repack','--load-mode','mmap',
            '--cache-ram','0',
            '--log-colors','off','--cors-origins','localhost','--no-cache-idle-slots',
            '--model',str(ROOT/MODEL),'--ctx-size','2048','--jinja',
            '--reasoning-effort','medium','--alias','muse','--no-context-shift','--spec-type','none']


def tokenizer(log):
    port=_local_port()
    env=environment('rocm-10.0')
    env['HIP_VISIBLE_DEVICES']='-1'
    return _serve(log,port,tokenizer_flags(port),env,float('inf'),None)


@contextlib.contextmanager
def _serve(log,port,args,env,until,on_start):
    base = f'http://127.0.0.1:{port}'
    log.parent.mkdir(exist_ok=True, parents=True)
    with log.open('wb') as out:
        out.write((json.dumps(args) + '\n').encode())
        out.flush()
        proc = subprocess.Popen(args, env=env, stdout=out, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
        timer = None
        if until != float('inf'):
            timer = threading.Timer(max(0, until - time.monotonic()), proc.terminate)
            timer.daemon = True
            timer.start()
        try:
            if on_start:
                on_start(proc)
            timeout = min(until, time.monotonic() + 120)
            while time.monotonic() < timeout:
                if proc.poll() is not None:
                    raise RuntimeError(f'Server exited {proc.returncode}, see {log}')
                try:
                    with request(base, '/health', timeout=1) as response:
                        if json.load(response).get('status') == 'ok':
                            break
                except (urllib.error.URLError, TimeoutError):
                    pass
                time.sleep(0.2)
            else:
                raise TimeoutError(f'Server not ready, see {log}')
            yield base, proc.pid
        finally:
            if timer:
                timer.cancel()
                timer.join()
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


def smoke_test(backend):
    """A small, local embedding verifies linked GPU libraries. Never a Muse result."""
    print(preflight(backend), flush=True)
    monitor = Monitor()
    try:
        log = LOGS / f'smoke-{backend}.log'
        with server(backend, 0, log, smoke=True) as (base, pid):
            response = post(base, '/v1/embeddings', {'input': 'Check the active graphics device.'})
            vector = response['data'][0]['embedding']
            time.sleep(0.5)
            report = monitor.summary(pid)
            print('Embedding length', len(vector), report, flush=True)
            if (len(vector) != 768 or not report['process_bytes'] or
                    'offloaded 13/13 layers to GPU' not in log.read_text(errors='replace')):
                raise RuntimeError('Unexpected embedding or no dedicated memory allocated')
    finally:
        monitor.close()


if __name__ == '__main__':
    for name in BUILDS:
        smoke_test(name)
