"""Resume the two pinned public GGUF downloads, checking ranges and SHA-256."""
import argparse
import concurrent.futures as cf
import hashlib
import http.client
import os
import pathlib
import threading
import time
import urllib.request

def runtime_directory():
    override = os.environ.get("PERIGEE_RUNTIME")
    if override:
        return pathlib.Path(override).resolve()
    here = pathlib.Path(__file__).resolve()
    # The standalone checkout and Hypergravity's engines/perigee-hip tree
    # both use a sibling hypergravity-runtime directory by default.
    base = here.parents[4] if here.parents[1].name == 'perigee-hip' else here.parents[2]
    return base / 'hypergravity-runtime'


ROOT = runtime_directory() / 'models'
URL = ('https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B-GGUF/'
       'resolve/916bf4e6737f6e99751310a7d4c569f21da516aa/')
MODEL = 'Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf'
FILES = {
    MODEL: (15686273440, 'ded20b3bb3e98b9872a53e6e4c59b4b2e4c77d793c9559ac5c534d415addeb91'),
    'dflash-' + MODEL: (1883980192, 'f60ab6dee1087d830cea161e8b9aa0190fe4e1dd857a78caa892aa2664f461d2'),
}
BLOCK = 64 << 20
mutex = threading.Lock()
received = 0


def transfer(name, start, end, until):
    global received
    path = ROOT / (name + '.part')
    pos = start
    for attempt in range(6):
        if time.monotonic() >= until:
            return False
        try:
            request = urllib.request.Request(URL + name + '?download=true',
                                            headers={'Range': f'bytes={pos}-{end-1}'})
            with urllib.request.urlopen(request, timeout=30) as response, path.open('r+b') as f:
                if response.status != 206 or response.headers['Content-Range'] != f'bytes {pos}-{end-1}/{FILES[name][0]}':
                    raise ValueError('Incorrect byte range')
                f.seek(pos)
                while pos < end:
                    if time.monotonic() >= until:
                        return False
                    buf = response.read(min(262144, end-pos))
                    if not buf:
                        raise EOFError()
                    f.write(buf)
                    pos += len(buf)
                    with mutex:
                        received += len(buf)
            return True
        except (OSError, ValueError, EOFError, http.client.HTTPException) as exc:
            print('retry', name, pos, type(exc).__name__, flush=True)
            if attempt == 5:
                raise
            time.sleep(1 + attempt)


def pending(name):
    """Recover interrupted writes from each independent sequential range.

    Each worker writes forward into its own zero-filled hole. Re-fetch at least
    the last 256 KiB of an interrupted range. No partial is used for inference.
    Final publication still requires the complete pinned SHA-256.
    """
    size = FILES[name][0]
    path = ROOT / (name + '.part')
    state = ROOT / (name + '.ranges')
    if (ROOT / name).exists():
        return
    length = path.stat().st_size if path.exists() else 0
    if length > size:
        raise ValueError(f'Oversized partial file: {name}')
    offset, *done = map(int, state.read_text().split()) if state.exists() else [length]
    if not 0 <= offset <= length:
        raise ValueError('The partial download is missing data recorded in the range log')
    for i in range(offset, size, BLOCK):
        end = min(i + BLOCK, size)
        if i in done and end <= length:
            continue
        pos = i
        if i < length:
            with path.open('rb') as f:
                f.seek(i)
                n = len(f.read(end - i).rstrip(b'\0'))
            pos += max(0, n - 262144)
        yield i, pos, end


def status():
    for name, (size, _) in FILES.items():
        if (ROOT / name).exists():
            print(name, 'present, verify SHA-256 before use')
            continue
        remaining = sum(end - pos for _, pos, end in pending(name))
        print(name, size - remaining, 'of', size, 'bytes retained, pending verification')


def main(until=float('inf'), workers=16, draft_first=False):
    global received
    received = 0
    ROOT.mkdir(exist_ok=True, parents=True)
    jobs = {}
    start_time = time.monotonic()
    with cf.ThreadPoolExecutor(workers) as pool:
        total = 0
        paused = False
        errors = []
        order = sorted(FILES, key=lambda x: FILES[x][0]) if draft_first else list(FILES)
        for name in order:
            size, digest = FILES[name]
            if (ROOT / name).exists():
                with (ROOT / name).open('rb') as f:
                    if hashlib.file_digest(f, 'sha256').hexdigest() != digest:
                        raise ValueError('Invalid existing model')
                continue
            path = ROOT / (name + '.part')
            state = ROOT / (name + '.ranges')
            path.touch()
            if not state.exists():
                state.write_text(str(path.stat().st_size) + '\n')
            for i, pos, end in list(pending(name)):
                total += end - pos
                jobs[pool.submit(transfer, name, pos, end, until)] = (name, i)
        while jobs:
            finished, _ = cf.wait(jobs, timeout=10, return_when=cf.FIRST_COMPLETED)
            for job in finished:
                name, i = jobs.pop(job)
                try:
                    complete = job.result()
                except (OSError, ValueError, EOFError, http.client.HTTPException) as exc:
                    # One exhausted range must not discard every other worker's checkpoints.
                    errors.append((name, i, type(exc).__name__))
                    complete = False
                if not complete:
                    paused = True
                    continue
                with (ROOT / (name + '.ranges')).open('a') as state:
                    print(i, file=state)
            rate = received / max(0.01, time.monotonic() - start_time)
            print(f'{received/1e9:.3f}/{total/1e9:.3f} GB {rate/1e6:.2f} MB/s ETA {(total-received)/max(rate,1):.0f}s', flush=True)
        for name, (size, digest) in FILES.items():
            path = ROOT / (name + '.part')
            if not path.exists() or (paused and next(pending(name), None) is not None):
                continue
            with path.open('rb') as f:
                if path.stat().st_size != size or hashlib.file_digest(f, 'sha256').hexdigest() != digest:
                    raise ValueError(f'Invalid file {name}')
            path.rename(ROOT / name)
            print(name, digest, flush=True)
        if errors:
            raise RuntimeError(f'{len(errors)} ranges failed, re-run to resume. First failure: {errors[0]}')
        if paused:
            print('Paused. Re-run to resume unfinished ranges.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--status', action='store_true')
    parser.add_argument('--seconds', type=int)
    parser.add_argument('--draft-first', action='store_true')
    parser.add_argument('--workers', type=int, choices=range(1, 25), default=16)
    args = parser.parse_args()
    if args.status:
        status()
    else:
        end = time.monotonic() + args.seconds if args.seconds is not None else float('inf')
        main(end, args.workers, args.draft_first)
