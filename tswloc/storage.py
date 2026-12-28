"""Unified runtime persistence layer (TM, station cache, audit ledgers, proposals, reports, atomic writes).

Layer 2 (L2): depends only on Python stdlib (no upward imports).
"""
from __future__ import annotations

import csv
import io
import json
import os
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.tmp.{os.getpid()}.{threading.get_ident()}')
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _atomic_write_text(path: Path, text: str, encoding: str = 'utf-8') -> None:
    _atomic_write_bytes(path, text.encode(encoding))


def _atomic_write_json(path: Path, payload: Any) -> None:
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + '\n')


def _atomic_write_csv(path: Path, headers: list[str], rows: list[dict[str, Any]]) -> None:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=headers, extrasaction='ignore')
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    _atomic_write_bytes(path, buf.getvalue().encode('utf-8-sig'))


def can_prune_stale(bundle_mode: str, scope: str) -> bool:
    """Safety guard: stale TM pruning is permitted ONLY on full + all runs."""
    return str(bundle_mode) == 'full' and str(scope) == 'all'


class RunStorage:
    """Thread-safe, run_tag-isolated runtime storage for TSW7 localization runs."""

    def __init__(
        self,
        work_root: Path | str,
        *,
        run_tag: str,
        session_id: str = 'local',
        audit_rule_version: str = 'v10.0-p1',
    ):
        self.work_root = Path(work_root)
        self.run_tag = str(run_tag)
        self.session_id = str(session_id)
        self.audit_rule_version = str(audit_rule_version)

        self.lib_dir = self.work_root / 'library'
        self.output_dir = self.work_root / 'outputs'
        self.releases_dir = self.work_root / 'releases'
        self.dossiers_dir = self.lib_dir / 'dossiers'
        self.lib_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.manual_csv_path = self.lib_dir / 'manual_overrides.csv'
        self.ai_tm_path = self.lib_dir / 'ai_tm.jsonl'
        self.station_tm_path = self.lib_dir / 'station_tm.jsonl'
        self.template_tm_path = self.lib_dir / 'template_tm.jsonl'
        self.review_done_path = self.lib_dir / 'ai_review_done.jsonl'
        self.arbiter_done_path = self.lib_dir / 'ai_arbiter_done.jsonl'
        self.polish_done_path = self.lib_dir / 'ai_polish_done.jsonl'
        self.mod_state_path = self.lib_dir / 'mod_state.json'

        self.proposals_jsonl_path = self.output_dir / 'ai_review_proposals.jsonl'
        self.proposals_csv_path = self.output_dir / 'ai_review_proposals.csv'
        self.review_changes_csv_path = self.output_dir / 'ai_review_changes.csv'
        self.arbiter_csv_path = self.output_dir / 'ai_review_arbiter.csv'
        self.polish_changes_csv_path = self.output_dir / 'ai_polish_changes.csv'
        self.fallback_csv_path = self.output_dir / 'fallback.csv'
        self.review_report_csv_path = self.output_dir / 'review_report.csv'
        self.p1_blockers_csv_path = self.output_dir / 'p1_blockers.csv'
        self.mandatory_audit_path = self.output_dir / 'mandatory_audit_state.json'
        self.unresolved_legacy_path = self.output_dir / 'ai_review_unresolved.json'
        self.stage1_stations_csv_path = self.output_dir / 'stage1_stations_review.csv'
        self.failure_events_path = self.output_dir / 'failure_events.jsonl'

        self._lock = threading.RLock()

    def _read_jsonl_safe(self, path: Path, *, quarantine_corrupt: bool = True) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        with self._lock:
            raw_lines = path.read_bytes().splitlines()
            good_raw: list[bytes] = []
            records: list[dict[str, Any]] = []
            bad_raw: list[bytes] = []
            for raw in raw_lines:
                if not raw.strip():
                    continue
                try:
                    obj = json.loads(raw.decode('utf-8'))
                    if not isinstance(obj, dict):
                        raise ValueError('JSONL record must be object')
                    good_raw.append(raw)
                    records.append(obj)
                except Exception:
                    bad_raw.append(raw)
            if bad_raw and quarantine_corrupt:
                bak = path.with_suffix(path.suffix + '.bak')
                shutil.copy2(path, bak)
                q_path = path.with_suffix(path.suffix + '.corrupt')
                q_path.write_bytes(b'\n'.join(bad_raw) + b'\n')
                repaired = (b'\n'.join(good_raw) + b'\n') if good_raw else b''
                _atomic_write_bytes(path, repaired)
            return records

    def _append_jsonl(self, path: Path, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        payload = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows).encode('utf-8')
        with self._lock:
            existing = path.read_bytes() if path.is_file() else b''
            _atomic_write_bytes(path, existing + payload)

    def _filter_run(self, rows: list[dict[str, Any]], *, reuse_all_runs: bool = False) -> list[dict[str, Any]]:
        if reuse_all_runs:
            return rows
        return [r for r in rows if r.get('run') == self.run_tag]

    # --- Manual overrides ---
    def load_manual_overrides(self) -> dict[str, str]:
        with self._lock:
            if not self.manual_csv_path.is_file():
                _atomic_write_text(self.manual_csv_path, 'source,zh\n', encoding='utf-8-sig')
                return {}
            out: dict[str, str] = {}
            with self.manual_csv_path.open(encoding='utf-8-sig', newline='') as f:
                for row in csv.DictReader(f):
                    src = (row.get('source') or '').strip()
                    zh = (row.get('zh') or '').strip()
                    if src and zh:
                        out[src] = zh
            return out

    # --- Translation Memory ---
    def load_ai_tm(self, *, reuse_all_runs: bool = False) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for rec in self._filter_run(self._read_jsonl_safe(self.ai_tm_path), reuse_all_runs=reuse_all_runs):
            k = str(rec.get('k') or '')
            if k:
                out[k] = rec
        return out

    def append_ai_tm(self, rows: list[dict[str, Any]]) -> None:
        tagged = [
            {**r, 'run': r.get('run') or self.run_tag, 'sess': r.get('sess') or self.session_id}
            for r in rows
        ]
        self._append_jsonl(self.ai_tm_path, tagged)

    # --- Station Cache ---
    def load_station_tm(self, *, reuse_all_runs: bool = False) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for rec in self._filter_run(self._read_jsonl_safe(self.station_tm_path), reuse_all_runs=reuse_all_runs):
            k = str(rec.get('k') or '')
            if k:
                out[k] = rec
        return out

    def append_station_tm(self, rows: list[dict[str, Any]]) -> None:
        tagged = [
            {**r, 'run': r.get('run') or self.run_tag, 'sess': r.get('sess') or self.session_id}
            for r in rows
        ]
        self._append_jsonl(self.station_tm_path, tagged)

    # --- Review / Arbiter / Polish completion logs ---
    def load_review_done(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for rec in self._filter_run(self._read_jsonl_safe(self.review_done_path)):
            k = str(rec.get('k') or '')
            if k:
                out[k] = rec
        return out

    def append_review_done(self, rows: list[dict[str, Any]]) -> None:
        tagged = [{**r, 'run': self.run_tag, 'audit_ver': self.audit_rule_version} for r in rows]
        self._append_jsonl(self.review_done_path, tagged)

    def load_arbiter_done(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for rec in self._filter_run(self._read_jsonl_safe(self.arbiter_done_path)):
            k = str(rec.get('k') or '')
            if k:
                out[k] = rec
        return out

    def append_arbiter_done(self, rows: list[dict[str, Any]]) -> None:
        tagged = [{**r, 'run': self.run_tag, 'audit_ver': self.audit_rule_version} for r in rows]
        self._append_jsonl(self.arbiter_done_path, tagged)

    def load_polish_done(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for rec in self._filter_run(self._read_jsonl_safe(self.polish_done_path)):
            k = str(rec.get('k') or '')
            if k:
                out[k] = rec
        return out

    def append_polish_done(self, rows: list[dict[str, Any]]) -> None:
        tagged = [{**r, 'run': self.run_tag, 'audit_ver': self.audit_rule_version} for r in rows]
        self._append_jsonl(self.polish_done_path, tagged)

    # --- Maintenance & recovery ---
    def repair_corrupt_jsonl_files(self) -> int:
        repaired_files = 0
        for p in (
            self.ai_tm_path,
            self.station_tm_path,
            self.template_tm_path,
            self.review_done_path,
            self.arbiter_done_path,
            self.polish_done_path,
        ):
            if not p.is_file():
                continue
            before_bytes = p.read_bytes()
            self._read_jsonl_safe(p, quarantine_corrupt=True)
            if p.read_bytes() != before_bytes:
                repaired_files += 1
        return repaired_files

    def compact_and_purge_tm(self, valid_sids: set[str], *, prune_stale: bool = False) -> dict[str, int]:
        purged: dict[str, int] = {'ai_tm': 0, 'station_tm': 0, 'template_tm': 0}
        with self._lock:
            for name, path in (
                ('ai_tm', self.ai_tm_path),
                ('station_tm', self.station_tm_path),
                ('template_tm', self.template_tm_path),
            ):
                if not path.is_file():
                    continue
                recs = self._read_jsonl_safe(path, quarantine_corrupt=True)
                latest: dict[tuple[str, str], dict[str, Any]] = {}
                removed = 0
                for rec in recs:
                    k = str(rec.get('k') or '')
                    run = str(rec.get('run') or '')
                    base_sid = str(rec.get('sid') or (k.split('::', 1)[1] if '::' in k else k))
                    if name == 'ai_tm' and prune_stale and base_sid not in valid_sids and k not in valid_sids:
                        removed += 1
                        continue
                    key = (k, run)
                    if key in latest:
                        removed += 1
                    latest[key] = rec
                if removed > 0:
                    bak = path.with_suffix(path.suffix + '.bak')
                    shutil.copy2(path, bak)
                    body = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in latest.values()).encode('utf-8')
                    _atomic_write_bytes(path, body)
                purged[name] = removed
        return purged

    # --- Mod state ---
    def load_mod_state(self) -> dict[str, Any]:
        if not self.mod_state_path.is_file():
            return {}
        with self._lock:
            return json.loads(self.mod_state_path.read_text(encoding='utf-8'))

    def save_mod_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            _atomic_write_json(self.mod_state_path, state)

    # --- Staged Review Proposals ---
    def append_proposals(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        with self._lock:
            existing = self._read_jsonl_safe(self.proposals_jsonl_path)
            by_key: dict[tuple[str, str, str], dict[str, Any]] = {
                (str(r.get('stage', '')), str(r.get('ctx', '')), str(r.get('sid', ''))): r
                for r in existing
            }
            for row in rows:
                tagged = {**row, 'run': self.run_tag, 'updated_at': _utc_now_iso()}
                key = (str(tagged.get('stage', '')), str(tagged.get('ctx', '')), str(tagged.get('sid', '')))
                by_key[key] = tagged
            all_rows = list(by_key.values())
            _atomic_write_bytes(
                self.proposals_jsonl_path,
                ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in all_rows).encode('utf-8'),
            )
            headers = ['stage', 'ctx', 'sid', 'reason', 'source', 'old_zh', 'proposed_zh', 'note', 'run', 'updated_at']
            _atomic_write_csv(self.proposals_csv_path, headers, all_rows)
            return len(all_rows)

    # --- Idempotent Fail-Closed Mandatory Audit Ledger ---
    def merge_mandatory_audit_state(
        self,
        *,
        upserts: list[dict[str, Any]] | None = None,
        resolved_keys: set[str] | list[str] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            items: dict[str, dict[str, Any]] = {}
            if self.mandatory_audit_path.is_file():
                try:
                    loaded = json.loads(self.mandatory_audit_path.read_text(encoding='utf-8'))
                except (OSError, ValueError) as exc:
                    raise RuntimeError(
                        f'必审合并台账 {self.mandatory_audit_path.name} 损坏，拒绝重置覆盖（Fail-Closed）：{exc}'
                    ) from exc
                if not isinstance(loaded, dict) or not isinstance(loaded.get('items'), dict):
                    raise RuntimeError(
                        f'必审合并台账 {self.mandatory_audit_path.name} 结构非法，拒绝重置覆盖（Fail-Closed）！'
                    )
                items = dict(loaded['items'])
            for rk in (resolved_keys or ()):
                items.pop(str(rk), None)
            for rec in (upserts or ()):
                k = str(rec.get('key') or f"{rec.get('ctx', '')}::{rec.get('sid', '')}")
                items[k] = {**rec, 'key': k}
            payload = {
                'version': 2,
                'run': self.run_tag,
                'audit_ver': self.audit_rule_version,
                'updated_at': _utc_now_iso(),
                'unresolved_count': len(items),
                'items': items,
            }
            _atomic_write_json(self.mandatory_audit_path, payload)
            _atomic_write_json(self.unresolved_legacy_path, list(items.values()))
            return payload

    def verify_mandatory_audit_gate(self, *, require_file: bool = False) -> None:
        if not self.mandatory_audit_path.is_file():
            if self.unresolved_legacy_path.is_file():
                loaded = json.loads(self.unresolved_legacy_path.read_text(encoding='utf-8'))
                if not isinstance(loaded, list):
                    raise RuntimeError('ai_review_unresolved.json 格式非法，拒绝出包！')
                if loaded:
                    raise RuntimeError(f'存在 {len(loaded)} 条必审硬缺陷尚未闭环，拒绝出包！')
                return
            if require_file:
                raise RuntimeError('缺少 mandatory_audit_state.json，Fail-Closed 拒绝出包！')
            return
        try:
            state = json.loads(self.mandatory_audit_path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f'mandatory_audit_state.json 损坏，Fail-Closed 拒绝出包：{exc}') from exc
        if not isinstance(state, dict) or not isinstance(state.get('items'), dict):
            raise RuntimeError('mandatory_audit_state.json 结构非法，Fail-Closed 拒绝出包！')
        items = state['items']
        cnt = int(state.get('unresolved_count', len(items)))
        if items or cnt > 0:
            raise RuntimeError(
                f'存在 {max(len(items), cnt)} 条必审项尚未闭环（详见 mandatory_audit_state.json），拒绝出包！'
            )

    # --- Unified CSV reports ---
    def write_stage1_stations_review(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            _atomic_write_csv(self.stage1_stations_csv_path, ['key', 'source', 'zh', 'confidence', 'region', 'reason'], rows)

    def write_review_changes_csv(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            _atomic_write_csv(self.review_changes_csv_path, ['sid', 'ctx', 'tier', 'status', 'source', 'old_zh', 'new_zh', 'note'], rows)

    def write_arbiter_csv(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            _atomic_write_csv(self.arbiter_csv_path, ['sid', 'ctx', 'flags', 'verdict', 'source', 'old_zh', 'tier_new_zh', 'final_zh', 'note'], rows)

    def write_polish_changes_csv(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            _atomic_write_csv(self.polish_changes_csv_path, ['sid', 'ctx', 'status', 'source', 'old_zh', 'new_zh', 'note'], rows)

    def write_fallback_csv(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            _atomic_write_csv(self.fallback_csv_path, ['scope', 'pak', 'slot', 'key', 'hash', 'source', 'zh'], rows)

    def write_review_report_csv(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            _atomic_write_csv(self.review_report_csv_path, ['pak', 'slot', 'key', 'issues', 'source', 'zh'], rows)

    def write_p1_blockers_csv(self, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            _atomic_write_csv(self.p1_blockers_csv_path, ['pak', 'slot', 'key', 'issues', 'source', 'zh'], rows)

    def append_failure_event(self, stage: str, error: str, meta: dict[str, Any] | None = None) -> None:
        rec = {
            'ts': _utc_now_iso(),
            'run': self.run_tag,
            'stage': stage,
            'error': str(error),
            'meta': meta or {},
        }
        self._append_jsonl(self.failure_events_path, [rec])
