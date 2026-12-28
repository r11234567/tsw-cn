"""LLM backend utilities: 4-tier GPU detection, llama-server lifecycle, batch calls, bisect, watchdog.

Layer 3 (L3): may import only L1-L2 (`text_utils`).
"""
from __future__ import annotations

import json
import subprocess
import time
from typing import Any, Callable

import requests

from .text_utils import safe_json_loads

GPU_PROFILES: dict[str, dict[str, Any]] = {
    'G4': {'main_model': 'qwen3.8-27b', 'review_model': 'gemma4-31b', 'ctx_per_slot': 16384, 'batch_rows': 56, 'slots': 4},
    'A100': {'main_model': 'qwen3.8-27b', 'review_model': 'gemma4-31b', 'ctx_per_slot': 12288, 'batch_rows': 56, 'slots': 4},
    'L4': {'main_model': 'qwen3.8-27b', 'review_model': 'gemma4-31b', 'ctx_per_slot': 8192, 'batch_rows': 40, 'slots': 2},
    'T4': {'main_model': 'qwen3-14b', 'review_model': 'gemma4-12b', 'ctx_per_slot': 8192, 'batch_rows': 24, 'slots': 1},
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
    """Lightweight OpenAI-compatible chat completions client (supports mock injection for tests)."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 120.0,
        transport: Callable[[str, str, dict[str, Any]], str] | None = None,
    ):
        self.base_url = base_url.rstrip('/')
        self.model = model
        self.headers = dict(headers or {})
        self.timeout = float(timeout)
        self._transport = transport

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
            return self._transport(system_prompt, user_content, {'temperature': temperature, 'max_tokens': max_tokens, **(extra or {})})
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
    ) -> list[str]:
        user_json = json.dumps(rows, ensure_ascii=False)
        raw = self.complete(system_prompt, user_json, temperature=temperature)
        parsed = safe_json_loads(raw)
        if not isinstance(parsed, list) or len(parsed) != len(rows):
            raise ValueError(f'Expected JSON array of length {len(rows)}, got {type(parsed).__name__}')
        return [str(x) for x in parsed]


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
    """Batch-translate with automatic recursive bisect on errors or validation defects.

    Keeps `system_prompt` byte-identical across retries; passes `prev_bad` + `defect` inside user JSON.
    """
    accepted: dict[str, str] = {}
    failed: list[dict[str, Any]] = []
    if not rows:
        return accepted, failed

    payload_rows = rows
    if len(rows) == 1 and _retry_hint:
        payload_rows = [{**rows[0], 'retry_hint': _retry_hint}]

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

    if not bad_rows:
        return accepted, failed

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
