"""LLM backend utilities: 4-tier GPU detection, external tool bootstrap, llama-server lifecycle,
parallel batch scheduler, active watchdog, OpenAI-compat client, bisect, and recovery classifier.

Layer 3 (L3): may import only L1-L2 (`text_utils`).
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import tarfile
import tempfile
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Callable

import requests

from .text_utils import safe_json_loads

LLAMA_CPP_RELEASE = 'b13170'
LLAMA_CPP_ARTIFACTS: dict[str, str] = {
    f'llama-{LLAMA_CPP_RELEASE}-bin-ubuntu-cuda-12.8-x64.tar.gz': 'ef4b88ff9064bce6019a40ccfde2aff4cd3477ff52ee79ffa7f90fdc9ddf2e21',
    f'cudart-llama-{LLAMA_CPP_RELEASE}-bin-ubuntu-cuda-12.8-x64.tar.gz': 'c96e509a42aebbfc0737f27dd0274d580bd3339723df45f1eb77829341cd4aab',
}

GPU_PROFILES: dict[str, dict[str, Any]] = {
    'G4': {'main_model': 'qwen3.8-27b', 'review_model': 'gemma4-31b', 'ctx_per_slot': 16384, 'batch_rows': 56, 'slots': 4, 'review_slots': 6},
    'A100': {'main_model': 'qwen3.8-27b', 'review_model': 'gemma4-31b', 'ctx_per_slot': 12288, 'batch_rows': 56, 'slots': 4, 'review_slots': 6},
    'L4': {'main_model': 'qwen3.8-27b', 'review_model': 'gemma4-31b', 'ctx_per_slot': 8192, 'batch_rows': 40, 'slots': 2, 'review_slots': 4},
    'T4': {'main_model': 'qwen3-14b', 'review_model': 'gemma4-12b', 'ctx_per_slot': 8192, 'batch_rows': 24, 'slots': 1, 'review_slots': 2},
}

MODEL_GGUF_SPECS: dict[str, dict[str, dict[str, str]]] = {
    'qwen3.8-27b': {
        'Q5_K_M': {'repo': 'unsloth/Qwen3.8-27B-GGUF', 'file': 'Qwen3.8-27B-UD-Q5_K_M.gguf'},
        'Q4_K_M': {'repo': 'unsloth/Qwen3.8-27B-GGUF', 'file': 'Qwen3.8-27B-UD-Q4_K_M.gguf'},
        'Q5_K_XL': {'repo': 'unsloth/Qwen3.8-27B-GGUF', 'file': 'Qwen3.8-27B-UD-Q5_K_XL.gguf'},
    },
    'qwen3-14b': {
        'Q4_K_M': {'repo': 'unsloth/Qwen3-14B-GGUF', 'file': 'Qwen3-14B-Q4_K_M.gguf'},
        'Q5_K_M': {'repo': 'unsloth/Qwen3-14B-GGUF', 'file': 'Qwen3-14B-Q5_K_M.gguf'},
    },
    'gemma4-31b': {
        'IQ4_XS': {'repo': 'unsloth/gemma-4-31B-it-GGUF', 'file': 'gemma-4-31B-it-IQ4_XS.gguf'},
    },
    'gemma4-12b': {
        'Q4_K_M': {'repo': 'unsloth/gemma-4-12b-it-GGUF', 'file': 'gemma-4-12b-it-Q4_K_M.gguf'},
    },
}


def ensure_python_dep(package: str, *, installer: Callable[[list[str]], Any] | None = None) -> bool:
    """Ensure a Python package is importable; installs via pip only when missing."""
    if find_spec(package) is not None:
        return True
    cmd = [__import__('sys').executable, '-m', 'pip', 'install', '-q', package]
    if installer is not None:
        installer(cmd)
    else:
        subprocess.run(cmd, check=True)
    return True


def ensure_llama_server(
    cache_dir: Path | str,
    *,
    preferred: Path | str | None = None,
    release: str = LLAMA_CPP_RELEASE,
    artifacts: dict[str, str] | None = None,
    downloader: Callable[[str, Path], None] | None = None,
    extractor: Callable[[Path, Path], None] | None = None,
    machine: str | None = None,
) -> tuple[Path, dict[str, str]]:
    """Locate or bootstrap CUDA llama-server with strict SHA-256 verification and LD_LIBRARY_PATH setup."""
    if preferred:
        pref_p = Path(preferred)
        if pref_p.is_file():
            return pref_p, {}
        found_pref = shutil.which(str(preferred))
        if found_pref:
            return Path(found_pref), {}
    if found := shutil.which('llama-server'):
        return Path(found), {}

    cache_path = Path(cache_dir)
    install_dir = cache_path / f'llama-{release}'
    ready_flag = install_dir / 'ready'
    existing = list(install_dir.rglob('llama-server')) if install_dir.is_dir() else []
    if existing and ready_flag.is_file():
        libdirs = sorted({str(p.parent) for p in install_dir.rglob('*.so*')})
        env_extra = {'LD_LIBRARY_PATH': ':'.join(filter(None, libdirs + [os.environ.get('LD_LIBRARY_PATH')]))} if libdirs else {}
        return existing[0], env_extra

    arch = (machine or platform.machine()).lower()
    if downloader is None and arch not in ('x86_64', 'amd64'):
        raise RuntimeError(f'自动下载 llama-server 需要 x86-64 Linux 环境，当前架构: {arch}')

    install_dir.mkdir(parents=True, exist_ok=True)
    art_map = artifacts if artifacts is not None else LLAMA_CPP_ARTIFACTS
    for fname, expected_sha in art_map.items():
        arc_path = cache_path / fname
        url = f'https://github.com/ggml-org/llama.cpp/releases/download/{release}/{fname}'
        if downloader is not None:
            downloader(url, arc_path)
        else:
            subprocess.run(['curl', '--fail', '--location', '--retry', '3', '-o', str(arc_path), url], check=True)
        actual_sha = hashlib.sha256(arc_path.read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            arc_path.unlink(missing_ok=True)
            raise ValueError(f'llama-server 下载校验失败 ({fname}): expected={expected_sha[:12]} actual={actual_sha[:12]}')
        if extractor is not None:
            extractor(arc_path, install_dir)
        else:
            with tarfile.open(arc_path, 'r:gz') as tf:
                tf.extractall(install_dir)
        arc_path.unlink(missing_ok=True)

    found_bins = list(install_dir.rglob('llama-server'))
    if not found_bins:
        raise RuntimeError(f'解压后未找到 llama-server: {install_dir}')
    found_bins[0].chmod(0o755)
    ready_flag.touch()
    libdirs = sorted({str(p.parent) for p in install_dir.rglob('*.so*')})
    env_extra = {'LD_LIBRARY_PATH': ':'.join(filter(None, libdirs + [os.environ.get('LD_LIBRARY_PATH')]))} if libdirs else {}
    return found_bins[0], env_extra


def detect_gpu_tier(requested: str = 'auto') -> tuple[str, dict[str, Any]]:
    """Detect G4 (96GB) -> A100 (40/80GB) -> L4 (24GB) -> T4 (16GB)."""
    req = (requested or 'auto').upper()
    if req in GPU_PROFILES:
        return req, dict(GPU_PROFILES[req])
    try:
        out = subprocess.check_output(
            ['nvidia-smi', '--query-gpu=name,memory.total', '--format=csv,noheader,nounits'],
            text=True,
            timeout=8,
        ).strip()
        first = out.splitlines()[0]
        name, _, mem_str = first.partition(',')
        mem_mib = int(mem_str.strip()) if mem_str.strip().isdigit() else 0
        name_up = name.upper()
        if 'RTX PRO 6000' in name_up or mem_mib >= 90000:
            return 'G4', dict(GPU_PROFILES['G4'])
        if 'A100' in name_up or mem_mib >= 38000:
            return 'A100', dict(GPU_PROFILES['A100'])
        if 'L4' in name_up or mem_mib >= 21000:
            return 'L4', dict(GPU_PROFILES['L4'])
        return 'T4', dict(GPU_PROFILES['T4'])
    except Exception:
        return 'L4', dict(GPU_PROFILES['L4'])


def capture_gpu_snapshot(log_dir: Path | None = None) -> str:
    parts: list[str] = []
    try:
        gpu = subprocess.run(
            ['nvidia-smi', '--query-gpu=name,memory.used,memory.total,utilization.gpu', '--format=csv,noheader'],
            capture_output=True, text=True, timeout=10,
        )
        if gpu.stdout.strip():
            parts.append('GPU: ' + gpu.stdout.strip())
    except Exception:
        pass
    if log_dir and log_dir.is_dir():
        cands = sorted(log_dir.glob('server-*.log'), key=lambda p: p.stat().st_mtime, reverse=True)
        for cand in cands[:1]:
            try:
                tail = cand.read_text(encoding='utf-8', errors='replace').splitlines()[-60:]
                parts.append(f'--- {cand.name} (last 60 lines) ---\n' + '\n'.join(tail))
            except Exception:
                pass
    return '\n'.join(parts)


class StallWatchdog:
    """Fails fast when zero items make progress for longer than `timeout_sec`."""

    def __init__(self, timeout_sec: float = 900.0):
        self.timeout_sec = float(timeout_sec)
        self._last_progress = time.monotonic()

    def heartbeat(self) -> None:
        self._last_progress = time.monotonic()

    def check(self) -> None:
        if time.monotonic() - self._last_progress > self.timeout_sec:
            raise TimeoutError(f'看门狗熔断：连续 {self.timeout_sec:.2f}s 无有效产出')


def run_parallel_batches(
    batches: list[Any],
    worker_fn: Callable[[Any], Any],
    *,
    max_workers: int = 1,
    watchdog: StallWatchdog | None = None,
    poll_interval_sec: float = 0.05,
    on_result: Callable[[Any], None] | None = None,
) -> list[Any]:
    """Execute independent batches sequentially or concurrently while enforcing StallWatchdog."""
    if not batches:
        return []
    workers = max(1, int(max_workers or 1))
    if watchdog is None and (workers == 1 or len(batches) == 1):
        results: list[Any] = []
        for batch in batches:
            res = worker_fn(batch)
            if on_result:
                on_result(res)
            results.append(res)
        return results

    results_by_idx: dict[int, Any] = {}
    pool = ThreadPoolExecutor(max_workers=min(workers, len(batches)))
    pending: dict[Future, int] = {}
    next_idx = 0
    interrupted = False
    try:
        while next_idx < len(batches) or pending:
            while next_idx < len(batches) and len(pending) < workers:
                fut = pool.submit(worker_fn, batches[next_idx])
                pending[fut] = next_idx
                next_idx += 1
            wait_sec = min(poll_interval_sec, max(0.005, watchdog.timeout_sec / 4)) if watchdog is not None else poll_interval_sec
            done, _not_done = wait(pending.keys(), timeout=wait_sec, return_when=FIRST_COMPLETED)
            if not done:
                if watchdog is not None:
                    watchdog.check()
                continue
            # Persist successful siblings before propagating a simultaneous failure.
            for fut in sorted(done, key=lambda f: f.cancelled() or f.exception() is not None):
                idx = pending.pop(fut)
                results_by_idx[idx] = fut.result()
                if on_result:
                    on_result(results_by_idx[idx])
                if watchdog is not None:
                    watchdog.heartbeat()
    except BaseException:
        interrupted = True
        for fut in pending:
            fut.cancel()
        raise
    finally:
        pool.shutdown(wait=not interrupted, cancel_futures=True)
    return [results_by_idx[i] for i in range(len(batches))]


class ResponseProtocolError(ValueError):
    """The backend replied, but its data cannot safely be mapped to the request."""


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ResponseProtocolError(f'duplicate JSON key: {key}')
        obj[key] = value
    return obj


def aligned_response(raw: str, ids: list[str]) -> list[Any]:
    """Validate the whole batch before returning any item. Only ID-free arrays are positional."""
    expected = [str(key) for key in ids]
    if not expected or len(set(expected)) != len(expected):
        raise ResponseProtocolError('empty batch or duplicate request ID')
    if not isinstance(raw, str):
        raise ResponseProtocolError('expected JSON text')
    text = raw.strip()
    if text.startswith('```') and text.endswith('```'):
        text = re.sub(r'^```(?:json)?', '', text[:-3], flags=re.I).strip()
    try:
        data = json.loads(text, object_pairs_hook=_unique_object)
    except json.JSONDecodeError as exc:
        raise ResponseProtocolError('invalid JSON response') from exc

    def row_id(item):
        val = item['id']
        if type(val) not in (str, int):
            raise ResponseProtocolError('invalid ID type')
        return str(val)

    if isinstance(data, dict):
        if set(data) == {'rows'}:
            data = data['rows']
        else:
            if set(data) != set(expected):
                raise ResponseProtocolError('response keys do not match request IDs')
            for key, item in data.items():
                if isinstance(item, dict) and 'id' in item and row_id(item) != key:
                    raise ResponseProtocolError('conflicting nested ID')
            return [data[key] for key in expected]
    if not isinstance(data, list) or len(data) != len(expected):
        raise ResponseProtocolError('response batch length mismatch')
    tagged = [item for item in data if isinstance(item, dict) and 'id' in item]
    if not tagged:
        return data
    by_id = {row_id(item): item for item in tagged}
    if set(by_id) != set(expected):
        raise ResponseProtocolError('missing, duplicate or unknown response ID')
    return [by_id[key] for key in expected]


DEFAULT_OUTPUT_TOKENS = 2048


def estimate_tokens(text: str) -> int:
    """Heuristic for backends without a tokenizer. Budget extra for JSON and identifiers."""
    ascii_count = len(text) if text.isascii() else sum(c.isascii() for c in text)
    return (ascii_count + 1) // 2 + 2 * (len(text) - ascii_count)


def is_context_overflow(exc: requests.HTTPError) -> bool:
    """Only split size failures. Other 400s can indicate a broken request schema."""
    resp = exc.response
    return resp is not None and (resp.status_code == 413 or (
        resp.status_code == 400 and bool(re.search(
            r'context[_ ](?:size|length|window)|exceed_context|too many tokens|prompt is too long',
            resp.text, re.I))))


@dataclass(frozen=True)
class TranslationBudget:
    context_tokens: int
    max_batch_chars: int
    count: Callable[[str], int] = estimate_tokens
    output_tokens: int = DEFAULT_OUTPUT_TOKENS
    template_margin: int = 256

    def fits(self, prompt: str, rows: list[dict], *, single: bool = False) -> bool:
        body = json.dumps(rows, ensure_ascii=False)
        if not single:
            if self.max_batch_chars > 0 and len(body) > self.max_batch_chars:
                return False
            # Editors may return a full rewrite of the current or original draft.
            if sum(32 + len(str(r['id'])) + max(len(r['src']), len(r.get('cur', '')), len(r.get('old', '')))
                   for r in rows) > self.output_tokens:
                return False
        return self.count(prompt) + self.count(body) + self.output_tokens + self.template_margin <= self.context_tokens

    @staticmethod
    def variants(prompt: str, base_prompt: str, row: dict):
        """Relax only the batch size and optional evidence, never source or terminology."""
        yield prompt, row
        for field in ('recent_module_translations', 'neighbors', 'prev_bad'):
            if field in row:
                row = {k: v for k, v in row.items() if k != field}
                yield prompt, row
        if prompt != base_prompt:
            yield base_prompt, row
        if 'ref' in row or 'key_ref' in row:
            row = {k: v for k, v in row.items() if k not in ('ref', 'ref_scope', 'key_ref')}
            yield base_prompt, row
        if 'prev_note' in row:
            yield base_prompt, {k: v for k, v in row.items() if k != 'prev_note'}

    def fit_single(self, prompt: str, base_prompt: str, row: dict) -> tuple[str, dict] | None:
        return next(((p, r) for p, r in self.variants(prompt, base_prompt, row)
                     if self.fits(p, [r], single=True)), None)

    def after_overflow(self, prompt: str, base_prompt: str, row: dict) -> tuple[str, dict] | None:
        """One last single-row request without optional context, never repeat a rejected payload."""
        lean_prompt, lean_row = list(self.variants(prompt, base_prompt, row))[-1]
        if (lean_prompt, lean_row) != (prompt, row) and self.fits(lean_prompt, [lean_row], single=True):
            return lean_prompt, lean_row
        return None


class OpenAICompatClient:
    """Lightweight OpenAI-compatible client (supports mock transport and CommercialClient wrapping)."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 120.0,
        transport: Callable[[str, str, dict[str, Any]], str] | None = None,
        commercial_client: Any = None,
    ):
        self.base_url = (base_url or '').rstrip('/')
        self.model = model
        self.headers = dict(headers or {})
        self.timeout = float(timeout)
        self._transport = transport
        self._commercial = commercial_client

    def complete(
        self,
        system_prompt: str,
        user_content: str,
        *,
        temperature: float = 0.2,
        max_tokens: int = DEFAULT_OUTPUT_TOKENS,
        extra: dict[str, Any] | None = None,
    ) -> str:
        if self._transport is not None:
            return self._transport(
                system_prompt,
                user_content,
                {'temperature': temperature, 'max_tokens': max_tokens, **(extra or {})},
            )
        payload: dict[str, Any] = {
            'model': self.model,
            'messages': [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_content},
            ],
            'temperature': temperature,
            'max_tokens': max_tokens,
        }
        if extra:
            payload.update(extra)
        if self._commercial is not None:
            try:
                return str(self._commercial.complete(payload, {}))
            except Exception as exc:
                if is_budget_stop_error(exc):
                    raise
                # Never issue implicit paid retries for transport or configuration errors.
                raise ResponseProtocolError(f'商业接口请求失败: {exc}') from exc
        resp = requests.post(
            f'{self.base_url}/chat/completions',
            headers=self.headers,
            json=payload,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        try:
            content = resp.json()['choices'][0]['message']['content']
        except (ValueError, LookupError, TypeError) as exc:
            raise ResponseProtocolError('invalid chat completion envelope') from exc
        if not isinstance(content, str):
            raise ResponseProtocolError('missing completion text')
        return content

    def translate_batch(
        self,
        system_prompt: str,
        rows: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
        extra: dict[str, Any] | None = None,
    ) -> list[str]:
        """Parse either `{"rows": [{"id": ..., "zh": "..."}]}` or plain JSON array `[...]`."""
        # Commercial providers use request-local numeric IDs. Send them
        # explicitly, validate against those IDs, then restore caller order.
        if self._commercial is not None:
            if len({str(row['id']) for row in rows}) != len(rows):
                raise ResponseProtocolError('duplicate work ID')
            rows = [{**row, 'id': i} for i, row in enumerate(rows)]
        user_json = json.dumps(rows, ensure_ascii=False)
        raw = self.complete(system_prompt, user_json, temperature=temperature, extra=extra)
        items = aligned_response(raw, [str(row['id']) for row in rows])
        translations = [item.get('zh') if isinstance(item, dict) else item for item in items]
        if any(not isinstance(zh, str) or not zh.strip() for zh in translations):
            raise ResponseProtocolError('empty or invalid translation')
        return translations


def _copy_model(source: Path, destination: Path) -> None:
    # A disconnected Drive must never leave a partial GGUF at the cache hit path.
    with tempfile.NamedTemporaryFile(dir=destination.parent, suffix='.part', delete=False) as tmp:
        partial = Path(tmp.name)
    try:
        shutil.copy2(source, partial)
        if partial.stat().st_size != source.stat().st_size:
            raise OSError(f'Incomplete model copy: {destination.name}')
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)


class LlamaServerManager:
    """Manages local or Colab llama-server lifecycle with optional auto-bootstrap, OOM backoff & Drive GGUF caching."""

    def __init__(
        self,
        *,
        binary: Path | str = 'llama-server',
        cache_dir: Path | None = None,
        drive_models_dir: Path | None = None,
        port: int | None = None,
        env_extra: dict[str, str] | None = None,
        auto_bootstrap: bool = False,
    ):
        self.binary = Path(binary)
        self.cache_dir = Path(cache_dir) if cache_dir else (Path.home() / '.cache' / 'tsw-cn')
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.drive_models_dir = Path(drive_models_dir) if drive_models_dir else None
        self.port = port
        self.env_extra = dict(env_extra or {})
        self.auto_bootstrap = bool(auto_bootstrap)
        self.proc: subprocess.Popen | None = None
        self.base_url: str = ''
        self.active_model: str = ''
        self.active_slots: int = 0
        self.active_reasoning: str = ''

    def _free_port(self) -> int:
        if self.port:
            return int(self.port)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            return int(sock.getsockname()[1])

    def _resolve_binary(self) -> Path:
        if self.binary.is_file():
            return self.binary
        if found := shutil.which(str(self.binary)):
            return Path(found)
        if self.auto_bootstrap:
            bin_path, extra = ensure_llama_server(self.cache_dir, preferred=self.binary)
            self.binary = bin_path
            self.env_extra.update(extra)
            return bin_path
        raise FileNotFoundError(f'未找到 llama-server 可执行文件: {self.binary}')

    def ensure_gguf(self, model: str, quant: str | None = None) -> Path:
        specs = MODEL_GGUF_SPECS.get(model)
        if not specs:
            p = Path(model)
            if p.is_file():
                return p
            raise ValueError(f'Unknown model spec: {model!r}')
        q = quant if (quant and quant in specs) else next(iter(specs.keys()))
        spec = specs[q]
        filename = spec['file']
        local_path = self.cache_dir / 'models' / filename
        local_path.parent.mkdir(parents=True, exist_ok=True)
        if local_path.is_file() and local_path.stat().st_size > 1_000_000:
            return local_path
        if self.drive_models_dir and self.drive_models_dir.is_dir():
            mirror = self.drive_models_dir / filename
            if mirror.is_file() and mirror.stat().st_size > 1_000_000:
                _copy_model(mirror, local_path)
                return local_path
        ensure_python_dep('huggingface_hub')
        from huggingface_hub import hf_hub_download
        downloaded = Path(hf_hub_download(repo_id=spec['repo'], filename=filename, local_dir=str(local_path.parent)))
        if self.drive_models_dir:
            try:
                self.drive_models_dir.mkdir(parents=True, exist_ok=True)
                _copy_model(downloaded, self.drive_models_dir / filename)
            except OSError:
                pass
        return downloaded

    def start(
        self,
        model: str,
        *,
        gguf_path: Path | None = None,
        quant: str | None = None,
        slots: int | None = None,
        ctx_per_slot: int = 8192,
        reasoning_effort: str = 'off',
        reasoning_budget: int = 0,
        startup_timeout: float = 240.0,
    ) -> OpenAICompatClient:
        self.stop()
        bin_path = self._resolve_binary()
        weights = Path(gguf_path) if gguf_path else self.ensure_gguf(model, quant=quant)
        _tier, prof = detect_gpu_tier('auto')
        max_slots = max(1, int(slots if slots is not None else prof['slots']))
        port = self._free_port()
        url = f'http://127.0.0.1:{port}'
        log_path = self.cache_dir / f'server-{model}.log'
        run_env = os.environ.copy()
        run_env.update(self.env_extra)
        run_env.setdefault('PYTHONUNBUFFERED', '1')
        run_env.setdefault('HF_HUB_DISABLE_TELEMETRY', '1')

        for cur_slots in range(max_slots, 0, -1):
            cmd = [
                str(bin_path), '-m', str(weights), '--alias', model,
                '--host', '127.0.0.1', '--port', str(port), '--no-webui', '--jinja',
                '-ngl', '999', '-np', str(cur_slots), '-c', str(ctx_per_slot * cur_slots),
                '-fa', 'on', '-ctk', 'q8_0', '-ctv', 'q8_0', '-b', '512', '-ub', '256',
            ]
            if reasoning_effort in ('off', '', 'none', 'false'):
                cmd.extend(['--reasoning', 'off'])
            else:
                cmd.extend(['--reasoning', 'on'])
                if reasoning_budget > 0:
                    cmd.extend(['--reasoning-budget', str(reasoning_budget)])
            if 'qwen' in model.lower():
                cmd.append('--no-mmproj')
            with log_path.open('a', encoding='utf-8') as lf:
                proc = subprocess.Popen(
                    cmd, stdout=lf, stderr=subprocess.STDOUT, env=run_env,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
            deadline = time.monotonic() + startup_timeout
            oom = False
            while proc.poll() is None and time.monotonic() < deadline:
                try:
                    if requests.get(f'{url}/health', timeout=2).status_code == 200:
                        self.proc = proc
                        self.base_url = f'{url}/v1'
                        self.active_model = model
                        self.active_slots = cur_slots
                        self.active_reasoning = reasoning_effort
                        return OpenAICompatClient(self.base_url, model)
                except requests.RequestException:
                    pass
                time.sleep(0.5)
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            log_tail = log_path.read_text(encoding='utf-8', errors='replace')[-2000:].lower() if log_path.is_file() else ''
            if any(k in log_tail for k in ('out of memory', 'cuda error', 'failed to allocate', 'oom')):
                oom = True
            if not oom:
                break
        raise RuntimeError(f'llama-server 启动失败 ({model})，详见 {log_path}')

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None
        self.active_model = ''
        self.active_slots = 0

    @contextmanager
    def managed(self, model: str, **kwargs: Any):
        try:
            yield self.start(model, **kwargs)
        finally:
            self.stop()


def is_budget_stop_error(exc: BaseException) -> bool:
    """Return True for commercial API BudgetStop signals (must abort immediately with zero retries)."""
    return type(exc).__name__ == 'BudgetStop'


def is_backend_service_error(exc: BaseException) -> bool:
    """Return True for OOM / timeout / HTTP 5xx/429 / dead server / watchdog errors that must bubble to recovery."""
    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, (requests.RequestException, ConnectionError, BrokenPipeError, ResponseProtocolError)):
        return True
    low = str(exc).lower()
    return any(k in low for k in (
        'out of memory', 'cuda error', 'ggml_backend_cuda', 'cudamalloc',
        'failed to allocate', 'connection refused', 'remotedisconnected',
        'broken pipe', 'server exited', 'readtimeout', 'connecttimeout',
        'temporarily unavailable', '502', '503', '504', '看门狗熔断',
    ))


def is_fatal_backend_error(exc: BaseException) -> bool:
    """Alias/superset for callers checking errors that must bypass batch-level swallowing."""
    return is_budget_stop_error(exc) or is_backend_service_error(exc)


def decide_recovery_action(
    stage: str,
    exc: BaseException,
    exc_text: str,
    *,
    client: OpenAICompatClient | None = None,
) -> tuple[str, str]:
    """Classify runtime errors for unattended recovery (RETRY_SAME | LOWER_SLOTS | REPAIR_JSONL | ABORT)."""
    if isinstance(exc, ResponseProtocolError):
        return ('ABORT', '服务返回格式无效或接口配置异常，停止本阶段')
    if isinstance(exc, requests.HTTPError):
        status = getattr(exc.response, 'status_code', None)
        if status in (408, 429) or (status is not None and 500 <= status < 600):
            return ('RETRY_SAME', f'后端 HTTP {status}，有限重试')
        return ('ABORT', f'后端 HTTP {status}，请检查授权与端点')
    low = (exc_text or '').lower()
    if isinstance(exc, (UnicodeDecodeError, json.JSONDecodeError)) or 'unicodedecodeerror' in low:
        return ('REPAIR_JSONL', '检测到 JSONL 编码/截断损坏，执行备份与坏行隔离')
    if any(k in low for k in ('out of memory', 'cuda error', 'oom', 'ggml_backend_cuda', 'cudamalloc', 'failed to allocate')):
        return ('LOWER_SLOTS', '检测到显存不足/OOM，降低并发槽位并重启服务')
    if '看门狗熔断' in (exc_text or '') or 'stall' in low:
        return ('LOWER_SLOTS', '检测到看门狗熔断，降低并发槽位并重启服务')
    if any(k in low for k in ('connectionerror', 'remotedisconnected', 'connection refused', 'broken pipe', 'server exited')):
        return ('LOWER_SLOTS', '检测到推理服务断连，降并发重启后断点续跑')
    if any(k in low for k in ('429', 'too many requests', 'cas client error', 'file reconstruction error')):
        os.environ['HF_HUB_DISABLE_XET'] = '1'
        return ('RETRY_SAME', '检测到 HF CDN 限流，已关闭 Xet 改用标准 HTTP 退避续传')
    if any(k in low for k in ('timeout', 'readtimeout', '502', '503', '504', 'temporarily unavailable')):
        return ('RETRY_SAME', '检测到临时超时/网关波动，退避重试')
    if client is not None:
        try:
            raw = client.complete(
                '只输出合法 JSON：{"action":"RETRY_SAME"|"LOWER_SLOTS"|"REPAIR_JSONL"|"ABORT","reason":"不超过40字"}',
                f'阶段:{stage}\n报错:{exc_text[-1200:]}',
                temperature=0.0,
                max_tokens=160,
            )
            parsed = safe_json_loads(raw)
            act = str(parsed.get('action', 'ABORT')).upper().strip()
            if act in ('RETRY_SAME', 'LOWER_SLOTS', 'REPAIR_JSONL', 'ABORT'):
                return (act, f'模型自诊断: {parsed.get("reason", "")}')
        except Exception:
            pass
    return ('ABORT', '无法安全自动恢复')


def translate_with_bisect(
    client: OpenAICompatClient,
    system_prompt: str,
    rows: list[dict[str, Any]],
    *,
    validator: Callable[[dict[str, Any], str], list[str]] | None = None,
    budget: TranslationBudget | None = None,
    base_prompt: str = '',
    max_depth: int = 3,
    _depth: int = 0,
    _retry_hint: str = '',
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Batch-translate with automatic recursive bisect on errors or validation defects."""
    accepted: dict[str, str] = {}
    failed: list[dict[str, Any]] = []
    if not rows:
        return accepted, failed

    payload_rows = [{**rows[0], 'retry_hint': _retry_hint}] if (len(rows) == 1 and _retry_hint) else rows
    if budget and len(payload_rows) == 1:
        fitted = budget.fit_single(system_prompt, base_prompt or system_prompt, payload_rows[0])
        if fitted is None:
            return {}, [{'id': rows[0]['id'], 'defect': 'context_budget_exceeded'}]
        system_prompt, row = fitted
        payload_rows = [row]
    try:
        outputs = client.translate_batch(system_prompt, payload_rows)
    except (ResponseProtocolError, requests.HTTPError) as exc:
        if getattr(client, '_commercial', None) is not None:
            raise
        if isinstance(exc, requests.HTTPError):
            # A backend tokenizer may disagree with the estimate. Only retry
            # explicit size errors, never authentication, server or schema failures.
            if not budget or not is_context_overflow(exc):
                raise
            if len(rows) == 1:
                minimal = budget.after_overflow(system_prompt, base_prompt or system_prompt, payload_rows[0])
                if minimal is None:
                    return {}, [{'id': rows[0]['id'], 'defect': 'context_budget_exceeded'}]
                minimal_prompt, minimal_row = minimal
                return translate_with_bisect(client, minimal_prompt, [minimal_row], validator=validator,
                                             max_depth=max_depth, _depth=_depth, budget=budget)
        elif len(rows) <= 1 or _depth >= max_depth:
            raise
        mid = len(rows) // 2
        options = dict(validator=validator, max_depth=max_depth, _depth=_depth + 1, budget=budget, base_prompt=base_prompt)
        a1, f1 = translate_with_bisect(client, system_prompt, rows[:mid], **options)
        a2, f2 = translate_with_bisect(client, system_prompt, rows[mid:], **options)
        return {**a1, **a2}, f1 + f2

    bad_rows: list[tuple[dict[str, Any], str, str]] = []
    for row, zh in zip(rows, outputs):
        reasons = validator(row, zh) if validator else []
        if reasons:
            bad_rows.append((row, zh, '|'.join(reasons)))
        else:
            accepted[str(row['id'])] = zh

    for row, prev_bad, defect in bad_rows:
        if _depth < max_depth:
            retry_row = {**row, 'prev_bad': prev_bad, 'defect': defect}
            a_r, f_r = translate_with_bisect(
                client, system_prompt, [retry_row],
                validator=validator, max_depth=max_depth,
                _depth=_depth + 1, _retry_hint=defect, budget=budget, base_prompt=base_prompt,
            )
            accepted.update(a_r)
            failed.extend(f_r)
        else:
            failed.append({**row, 'prev_bad': prev_bad, 'defect': defect})
    return accepted, failed
