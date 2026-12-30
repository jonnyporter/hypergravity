"""Check the seven public llama.cpp headers needed for the optional native control.

Use --source with a local checkout or --download to explicitly fetch only the
listed files. Refuse a different revision. No models are downloaded.
"""
import argparse
import hashlib
from pathlib import Path
import urllib.request

REVISION='96585a55b40f7262bffabb0093e13ed3de24f4e7'
PINS={
    "ggml-alloc.h": "d759012aa9a7ec0bc9b23a690d17bb42d56d839b2131d7ac3e65d45f764eac84",
    "ggml-backend.h": "9c6ae50c00c698b4433166dc2e938863c84245a57ab2db4c99601466d8b80482",
    "ggml-cpu.h": "316279e004cdeb8e6ef78599acb602bf79a8abdf897fed9fd1914808c1518c6e",
    "ggml-opt.h": "3586de1bc8a934b5c72339e2b6937b0641e8f149b512231e666f67de0736eea2",
    "ggml.h": "08e576b8622d7b44f1c790ff0b64caa986c557e977c350a9e9df999ecd1ac159",
    "gguf.h": "108cb431b4e2c04e1ff1f1f21a8588a019da7d1f24ceca610d0d1ff0e24769fa",
    "llama.h": "4d2c00a800b151d3a34c0103a13a20c21f884b5fa22cd6df9b44a1f9e9bb4914"
}


def check(name,raw):
    data=raw.replace(b'\r\n',b'\n')
    if hashlib.sha256(data).hexdigest()!=PINS[name]:
        raise ValueError(f'expected {name} from llama.cpp {REVISION}')
    return data


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory',type=Path)
    src=p.add_mutually_exclusive_group()
    src.add_argument('--source',type=Path)
    src.add_argument('--download',action='store_true')
    args=p.parse_args()
    checked={}
    for name in PINS:
        rel=('include/' if name=='llama.h' else 'ggml/include/')+name
        if args.download:
            url=f'https://raw.githubusercontent.com/ggml-org/llama.cpp/{REVISION}/{rel}'
            with urllib.request.urlopen(url,timeout=30) as f:
                data=f.read(1<<20)
        elif args.source:
            data=(args.source/rel).read_bytes()
        else:
            data=(args.directory/name).read_bytes()
        checked[name]=check(name,data)
    if args.source or args.download:
        args.directory.mkdir(parents=True,exist_ok=False)
        for name,data in checked.items():
            (args.directory/name).write_bytes(data)
    print(f'Checked {len(checked)} llama.cpp b13741 headers')


if __name__=='__main__':
    main()
