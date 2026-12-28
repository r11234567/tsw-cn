"""LLM backend utilities: 4-tier GPU detection, llama-server lifecycle, OpenAI-compat client, bisect, watchdog, recovery.

Layer 3 (L3): may import only L1-L2 (`text_utils`).
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

import requests

from .text_utils import safe_json_loads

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
        'Q4_K_M': {'repo': 'unsloth/gemma-4-12B-it-GGUF', 'file': 'gemma-4-12B-it-Q4_K_M.gguf'},
    },
}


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
            raise TimeoutError(f'看门狗熔断：连续 {self.timeout_sec:.0f}s 无有效产出')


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
        max_tokens: int = 2048,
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
            return str(self._commercial.complete(payload, {}))
        resp = requests.post(
            f'{self.base_url}/chat/completions',
            headers=self.headers,
            json=payload,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        return str(data['choices'][0]['message']['content'])

    def translate_batch(
        self,
        system_prompt: str,
        rows: list[dict[str, Any]],
        *,
        temperature: float = 0.2,
        extra: dict[str, Any] | None = None,
    ) -> list[str]:
        """Parse either `{"rows": [{"id": ..., "zh": "..."}]}` or plain JSON array `[...]`."""
        user_json = json.dumps(rows, ensure_ascii=False)
        raw = self.complete(system_prompt, user_json, temperature=temperature, extra=extra)
        parsed = safe_json_loads(raw)
        if isinstance(parsed, dict) and isinstance(parsed.get('rows'), list):
            by_id: dict[Any, str] = {}
            ordered: list[str] = []
            for item in parsed['rows']:
                if isinstance(item, dict) and 'zh' in item:
                    if 'id' in item:
                        by_id[item['id']] = str(item['zh'])
                    ordered.append(str(item['zh']))
            if len(by_id) == len(rows):
                if all(r.get('id') in by_id for r in rows):
                    return [by_id[r['id']] for r in rows]
                if all(idx in by_id for idx in range(len(rows))):
                    return [by_id[idx] for idx in range(len(rows))]
            if len(ordered) == len(rows):
                return ordered
            raise ValueError(f'Expected {len(rows)} rows in {{"rows": ...}}, got {len(ordered)}')
        if isinstance(parsed, list) and len(parsed) == len(rows):
            out: list[str] = []
            for item in parsed:
                if isinstance(item, dict) and 'zh' in item:
                    out.append(str(item['zh']))
                else:
                    out.append(str(item))
            return out
        raise ValueError(f'Expected JSON array or {{"rows": [...]}} of length {len(rows)}, got {type(parsed).__name__}')


class LlamaServerManager:
    """Manages local or Colab llama-server lifecycle with OOM slot backoff and Drive GGUF mirror caching."""

    def __init__(
        self,
        *,
        binary: Path | str = 'llama-server',
        cache_dir: Path | None = None,
        drive_models_dir: Path | None = None,
        port: int | None = None,
    ):
        self.binary = Path(binary)
        self.cache_dir = Path(cache_dir) if cache_dir else (Path.home() / '.cache' / 'tsw7-studio')
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.drive_models_dir = Path(drive_models_dir) if drive_models_dir else None
        self.port = port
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
                shutil.copy2(mirror, local_path)
                return local_path
        from huggingface_hub import hf_hub_download
        downloaded = Path(hf_hub_download(repo_id=spec['repo'], filename=filename, local_dir=str(local_path.parent)))
        if self.drive_models_dir:
            try:
                self.drive_models_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(downloaded, self.drive_models_dir / filename)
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
        weights = Path(gguf_path) if gguf_path else self.ensure_gguf(model, quant=quant)
        _tier, prof = detect_gpu_tier('auto')
        max_slots = max(1, int(slots if slots is not None else prof['slots']))
        port = self._free_port()
        url = f'http://127.0.0.1:{port}'
        log_path = self.cache_dir / f'server-{model}.log'

        for cur_slots in range(max_slots, 0, -1):
            cmd = [
                str(self.binary), '-m', str(weights), '--alias', model,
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
                    cmd, stdout=lf, stderr=subprocess.STDOUT,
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


def decide_recovery_action(
    stage: str,
    exc: BaseException,
    exc_text: str,
    *,
    client: OpenAICompatClient | None = None,
) -> tuple[str, str]:
    """Classify runtime errors for unattended recovery (RETRY_SAME | LOWER_SLOTS | REPAIR_JSONL | ABORT)."""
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
    try:
        outputs = client.translate_batch(system_prompt, payload_rows)
    except Exception as exc:
        if len(rows) == 1:
            if _depth < max_depth:
                return translate_with_bisect(
                    client, system_prompt, rows,
                    validator=validator, max_depth=max_depth,
                    _depth=_depth + 1, _retry_hint=f'error:{type(exc).__name__}',
                )
            failed.append({**rows[0], 'error': str(exc)})
            return accepted, failed
        mid = len(rows) // 2
        a1, f1 = translate_with_bisect(client, system_prompt, rows[:mid], validator=validator, max_depth=max_depth, _depth=_depth + 1)
        a2, f2 = translate_with_bisect(client, system_prompt, rows[mid:], validator=validator, max_depth=max_depth, _depth=_depth + 1)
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
                _depth=_depth + 1, _retry_hint=defect,
            )
            accepted.update(a_r)
            failed.extend(f_r)
        else:
            failed.append({**row, 'prev_bad': prev_bad, 'defect': defect})
    return accepted, failed
