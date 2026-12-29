"""Download pinned Windows CUDA runtime and optional GGUF into project cache."""
import argparse
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile

import requests

HOME = Path(__file__).resolve().parents[1] / 'cache' / '4060'
BINARY = HOME/'b13170'/'llama-server.exe'
WEIGHTS = HOME/'Qwen3-4B-Q4_K_M.gguf'
RELEASE = 'https://github.com/ggml-org/llama.cpp/releases/download/b13170/'
FILES = {
    'llama-b13170-bin-win-cuda-12.4-x64.zip': 'd8f5e0b3f6d9e455cf244c3fd22383fdefb0e6e57ad9483105d4570fea39164a',
    'cudart-llama-bin-win-cuda-12.4-x64.zip': '8c79a9b226de4b3cacfd1f83d24f962d0773be79f1e7b75c6af4ded7e32ae1d6',
    WEIGHTS.name: '7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5',
}
HF = 'https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/'


def checked(path, digest):
    if not path.exists():
        return False
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest() == digest


def fetch(name):
    target = HOME/name
    if checked(target, FILES[name]):
        return
    url = (HF if name == WEIGHTS.name else RELEASE)+name
    size = {WEIGHTS.name:2497280256, 'llama-b13170-bin-win-cuda-12.4-x64.zip':377856028,
            'cudart-llama-bin-win-cuda-12.4-x64.zip':391443627}[name]
    block = 8*1024*1024
    chunks = HOME/'chunks'/name
    chunks.mkdir(parents=True,exist_ok=True)
    prior = target.with_suffix(target.suffix+'.part')
    if prior.is_file():
        with prior.open('rb') as f:
            for offset in range(0,size,block):
                buf = f.read(block)
                if len(buf)!=min(block,size-offset):
                    break
                if not (chunks/str(offset)).exists():
                    (chunks/str(offset)).write_bytes(buf)

    def get_chunk(start):
        end = min(start+block,size)-1
        file = chunks/str(start)
        if file.exists() and file.stat().st_size == end-start+1:
            return file
        for attempt in range(4):
            try:
                with requests.get(url,timeout=(15,50),stream=True,
                                  headers={'Range': f'bytes={start}-{end}'}) as r:
                    r.raise_for_status()
                    if r.headers.get('Content-Range') != f'bytes {start}-{end}/{size}':
                        raise RuntimeError(f'服务器没有返回指定分段 {name} {start}')
                    payload = r.content
                    if len(payload) == end-start+1:
                        file.write_bytes(payload)
                        return file
            except requests.RequestException as err:
                print(name, start, type(err).__name__, getattr(err.response,'status_code',None),flush=True)
        raise RuntimeError(f'分段下载失败 {name} {start}')

    part = HOME/(name+'.assembled')
    with ThreadPoolExecutor(max_workers=10 if name==WEIGHTS.name else 3) as pool, part.open('wb') as f:
        for file in pool.map(get_chunk,range(0,size,block)):
            f.write(file.read_bytes())
            if f.tell()%(block*32)==0:
                print(name, f'{f.tell()/size:.0%}',flush=True)
    if not checked(part,FILES[name]):
        raise RuntimeError(f'校验不符 {name}')
    part.replace(target)
    for offset in range(0,size,block):
        (chunks/str(offset)).unlink()
    print('已验证', name, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime-only',action='store_true')
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('Windows only')
    HOME.mkdir(parents=True,exist_ok=True)
    names = [n for n in FILES if not args.runtime_only or n != WEIGHTS.name]
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(fetch,names))
    for name in names:
        if name.endswith('.zip'):
            with ZipFile(HOME/name) as z:
                z.extractall(BINARY.parent)
    if not BINARY.exists():
        raise FileNotFoundError(BINARY)
    print(BINARY)


if __name__ == '__main__':
    main()
