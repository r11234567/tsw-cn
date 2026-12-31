"""Unified end-to-end TSW7 localization workflow (single source of truth for all 3 production entrypoints).

Layer 5 (L5): orchestrates L1-L4 modules.

Supports:
- Explicit 4-level config precedence (`user > zip_policy > kb_policy > default`) with recorded provenance.
- Strict `input_sha` + `run_tag` + `audit_rule_version` isolation passed into `RunStorage`.
- Active `StallWatchdog` + `max_workers` concurrent batch dispatch across translate/review/arbiter/polish.
- Staged API (`plan`, `prepare_dossiers`, `preview`, `run_translate`, `run_review`, `run_pack`).
- Continuous stage-aware unattended API (`run_unattended`) with model-specific recovery & post-review heal.
"""
from __future__ import annotations

import hashlib
import json
import os
import traceback
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from zipfile import BadZipFile, ZipFile

from .dossier import build_dossier, format_dossier_block, load_dossier
from .kb_loader import KnowledgeBase, load_kb
from .llm_client import (OpenAICompatClient, StallWatchdog, TranslationBudget, capture_gpu_snapshot,
                         decide_recovery_action, estimate_tokens, is_budget_stop_error)
from .packer import pack_and_archive
from .planner import build_work_plan
from .reviewer import run_review_and_arbiter
from .rules_engine import RulesEngine
from .storage import RunStorage
from .text_utils import SLOT_CONTEXT_VERSION, input_context_coverage
from .translator import run_preview, run_stage1_stations, run_stage2_translate


@dataclass
class WorkflowConfig:
    work_root: Path
    input_zip: Path
    run_tag: str
    repak_bin: Path
    kb_dir: Path | None = None
    scope: str = 'all'
    canary_paks: list[str] = field(default_factory=list)
    pilot_paks: list[str] = field(default_factory=list)
    exclude_dlc_paks: list[str] = field(default_factory=list)
    exclude_mod_paks: list[str] = field(default_factory=list)
    force_retranslate_paks: list[str] = field(default_factory=list)
    reuse_drive_tm: bool | None = None
    reuse_official_tm: bool | None = None
    use_glossary_exact: bool = True
    review_enabled: bool = True
    review_scope: str = 'risky'
    review_tiered: bool = True
    review_fast: bool = True
    arbiter_enabled: bool = True
    polish_enabled: bool = False
    stage_proposals: bool = True
    include_binary_patches: bool = True
    merge_previous_mods: bool = True
    prune_library: bool = False
    strict_p1_gate: bool = True
    max_heal_rounds: int = 4
    max_recoveries: int = 2
    stubborn_fallback_max: int = 50
    allow_partial: bool = False
    separate_overhaul_pak: bool | None = None
    release_prefix: str = 'v10-run'
    batch_rows: int = 24
    max_batch_chars: int = 3800
    review_batch_rows: int = 10
    arbiter_batch_rows: int = 4
    polish_batch_rows: int = 4
    rolling_window: int = 4
    context_tokens: int = 8192
    token_counter: Callable[[str], int] | None = None
    max_workers: int = 1
    review_max_workers: int | None = None
    stall_timeout_sec: float = 900.0
    dossier_enabled: bool = False
    require_audit_file: bool = True
    station_fallback_limit: int = 50
    allow_shared_arbiter: bool | None = None


def _resolve_setting(
    user_val: Any,
    zip_val: Any,
    kb_val: Any,
    default_val: Any,
) -> dict[str, Any]:
    """Explicit 4-level precedence: user > zip_policy > kb_policy > default."""
    if user_val is not None:
        return {'value': user_val, 'source': 'user'}
    if zip_val is not None:
        return {'value': zip_val, 'source': 'zip_policy'}
    if kb_val is not None:
        return {'value': kb_val, 'source': 'kb_policy'}
    return {'value': default_val, 'source': 'default'}


def resolve_input_zip(work_root: Path, name: str = 'AUTO_LATEST') -> Path:
    inputs = Path(work_root) / 'inputs'
    if name and name != 'AUTO_LATEST':
        path = inputs / name
        if path.is_file():
            return path
        raise FileNotFoundError(f'找不到指定输入包 {path}')
    required = {'meta.json', 'strings.json', 'dlc_tables.json', 'mod_tables.json'}
    for path in sorted(inputs.glob('*.zip'), key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True):
        try:
            with ZipFile(path) as archive:
                if required.issubset(archive.namelist()):
                    return path
        except BadZipFile:
            continue
    raise FileNotFoundError(f'请将翻译输入 ZIP 放在 {inputs}')


def _resolve_tm_reuse(user_val: bool | None, zip_val: Any, kb_val: Any) -> dict[str, Any]:
    value = os.getenv('TSW_CN_REUSE_TM', '').strip().lower()
    if user_val is None and value:
        if value not in ('1', 'true', 'on', 'yes', '0', 'false', 'off', 'no'):
            raise ValueError('TSW_CN_REUSE_TM 取值无效，请用 1 开启跨批次复用，或用 0 关闭')
        return {'value': value in ('1', 'true', 'on', 'yes'), 'source': 'env:TSW_CN_REUSE_TM'}
    return _resolve_setting(user_val, zip_val, kb_val, False)


class TranslationWorkflow:
    """Single canonical workflow shared by Ordinary Notebook, Unattended Notebook, and Studio CLI."""

    def __init__(
        self,
        cfg: WorkflowConfig,
        *,
        main_client: OpenAICompatClient | None = None,
        review_client: OpenAICompatClient | None = None,
        arbiter_client: OpenAICompatClient | None = None,
        polish_client: OpenAICompatClient | None = None,
    ):
        self.cfg = cfg
        if cfg.station_fallback_limit < 0:
            raise ValueError('station_fallback_limit 不能为负数')
        self.main_client = main_client
        self.review_client = review_client
        self.arbiter_client = arbiter_client
        self.polish_client = polish_client
        self.log: list[str] = []
        self.dossiers: dict[str, dict[str, Any]] = {}
        self.low_conf_stations: set[str] = set()
        self.station_zh: dict[str, str] = {}
        self.confirmed_stubborn = False
        self.active_max_workers = int(cfg.max_workers or 1)
        self.active_review_max_workers = int(cfg.review_max_workers or cfg.max_workers or 1)

        # Compute deterministic input ZIP digest for strict run/input isolation
        with Path(cfg.input_zip).open('rb') as stream:
            self.input_sha = hashlib.file_digest(stream, 'sha256').hexdigest()[:16]
        self.storage = RunStorage(cfg.work_root, run_tag=cfg.run_tag, input_sha=self.input_sha)
        self.kb: KnowledgeBase = self._load_kb_from_input_or_dir()
        self.rules = RulesEngine(self.kb)

        with ZipFile(cfg.input_zip) as zf:
            names = set(zf.namelist())
            has_zip_kb = any(n.replace('\\', '/').startswith('kb/') for n in names)
            self.meta = json.loads(zf.read('meta.json'))
            if self.meta.get('schema') not in (2, None):
                raise ValueError(f'不兼容的输入 ZIP schema 版本: {self.meta.get("schema")} (需要 2)')
            kb_meta = self.meta.get('kb') or {}
            if cfg.kb_dir is not None:
                self.input_compatibility = 'external_kb_override'
            elif has_zip_kb:
                if self.meta.get('schema') == 2 and kb_meta.get('sha256'):
                    if kb_meta['sha256'] != self.kb.sha256:
                        raise RuntimeError(
                            f'输入包内嵌 kb/ 快照校验不匹配: meta={kb_meta["sha256"][:12]} actual={self.kb.sha256[:12]}'
                        )
                    self.input_compatibility = 'v10_native'
                else:
                    self.input_compatibility = 'legacy_compat_unverified_kb'
            else:
                self.input_compatibility = 'legacy_compat'
            self.strings = json.loads(zf.read('strings.json'))
            self.context_coverage = input_context_coverage(self.strings)
            self.context_coverage['version'] = self.meta.get('slot_context_version', 0)
            if self.context_coverage['version'] != SLOT_CONTEXT_VERSION:
                self.context_coverage['notice'] = '缺少当前版本的逐表上下文，建议重新提取 ZIP'
            self.dlc_tables = json.loads(zf.read('dlc_tables.json'))
            self.mod_tables = json.loads(zf.read('mod_tables.json'))
            self.official_mem = json.loads(zf.read('official_memory.json')) if 'official_memory.json' in names else {}
            self.glossary = json.loads(zf.read('glossary.json')) if 'glossary.json' in names else {}
            self.curated_overrides = json.loads(zf.read('curated_overrides.json')) if 'curated_overrides.json' in names else {}
            self.tiered_dicts = json.loads(zf.read('dictionaries.json')) if 'dictionaries.json' in names else {}
            self.effective_routes = self.meta.get('routes')
            if cfg.kb_dir is not None and self.kb.dictionary_files:
                eff_d = self.kb.load_effective_dictionaries()
                self.glossary = eff_d['glossary']
                self.curated_overrides = eff_d['curated_overrides']
                self.tiered_dicts = eff_d['tiered_dicts']
                if eff_d['routes']:
                    self.effective_routes = eff_d['routes']
            elif self.kb.dictionary_files and isinstance(self.tiered_dicts, dict):
                if 'stations' not in self.tiered_dicts or 'station_countries' not in self.tiered_dicts:
                    eff_d = self.kb.load_effective_dictionaries()
                    self.tiered_dicts = {
                        **self.tiered_dicts,
                        'stations': self.tiered_dicts.get('stations') or eff_d['tiered_dicts'].get('stations', {}),
                        'station_countries': self.tiered_dicts.get('station_countries') or eff_d['tiered_dicts'].get('station_countries', {}),
                    }
            self.dlc_binary_patches = {
                n[len('binary_patches/'):]: zf.read(n)
                for n in names
                if n.startswith('binary_patches/') and not n.endswith('/')
            }

        # Resolve effective configuration: ONLY the 3 whitelisted policy fields inherit from zip_policy/kb_policy
        zip_sel = self.meta.get('dlc_selection') or {}
        kb_sel = self.kb.load_dlc_selection()
        cfg_defaults = {f.name: f.default for f in fields(WorkflowConfig)}

        def _non_policy_setting(name: str, cur_val: Any, zip_key: str | None = None) -> dict[str, Any]:
            default_val = cfg_defaults.get(name)
            entry: dict[str, Any] = {
                'value': cur_val,
                'source': 'default' if cur_val == default_val else 'user',
            }
            if zip_key is not None and zip_key in zip_sel:
                entry['zip_ignored'] = True
            return entry

        self.effective_config: dict[str, dict[str, Any]] = {
            'input_compatibility': {'value': self.input_compatibility, 'source': 'zip_meta'},
            'reuse_drive_tm': _resolve_tm_reuse(
                cfg.reuse_drive_tm, zip_sel.get('reuse_previous_drive_tm'), kb_sel.get('reuse_previous_drive_tm'),
            ),
            'reuse_official_tm': _resolve_setting(
                cfg.reuse_official_tm, zip_sel.get('reuse_official_as_tm'), kb_sel.get('reuse_official_as_tm'), False,
            ),
            'separate_overhaul_pak': _resolve_setting(
                cfg.separate_overhaul_pak, zip_sel.get('output_overhaul_to_separate_pak'), kb_sel.get('output_overhaul_to_separate_pak'), True,
            ),
            'max_workers': _non_policy_setting('max_workers', cfg.max_workers, 'max_workers'),
            'review_max_workers': _non_policy_setting('review_max_workers', cfg.review_max_workers, 'review_max_workers'),
            'stall_timeout_sec': _non_policy_setting('stall_timeout_sec', cfg.stall_timeout_sec, 'stall_timeout_sec'),
            'dossier_enabled': _non_policy_setting('dossier_enabled', cfg.dossier_enabled, 'dossier_enabled'),
            'review_enabled': _non_policy_setting('review_enabled', cfg.review_enabled, 'review_enabled'),
            'arbiter_enabled': _non_policy_setting('arbiter_enabled', cfg.arbiter_enabled, 'arbiter_enabled'),
            'allow_shared_arbiter': {'value': cfg.arbiter_enabled if cfg.allow_shared_arbiter is None else cfg.allow_shared_arbiter,
                                     'source': 'arbiter_enabled' if cfg.allow_shared_arbiter is None else 'user'},
            'station_fallback_limit': _non_policy_setting('station_fallback_limit', cfg.station_fallback_limit),
            'polish_enabled': _non_policy_setting('polish_enabled', cfg.polish_enabled, 'polish_enabled'),
            'stage_proposals': _non_policy_setting('stage_proposals', cfg.stage_proposals, 'stage_proposals'),
        }

        self.reuse_drive_tm = bool(self.effective_config['reuse_drive_tm']['value'])
        self.reuse_official_tm = bool(self.effective_config['reuse_official_tm']['value'])
        self.separate_overhaul_pak = bool(self.effective_config['separate_overhaul_pak']['value'])
        self.bundle_mode = str(self.meta.get('bundle_mode') or 'full')
        self.separate_assets = self.meta.get('binary_mode') == 'separate'
        self.active_mod_paks = self.meta.get('active_mod_paks')

        self.audit_force_pairs: set[tuple[str, str]] = {
            (str(p), str(s)) for p, s in (self.meta.get('audit_force_items') or ())
        }

    def _load_kb_from_input_or_dir(self) -> KnowledgeBase:
        if self.cfg.kb_dir is not None:
            return load_kb(kb_dir=self.cfg.kb_dir)
        with ZipFile(self.cfg.input_zip) as zf:
            if any(name.replace('\\', '/').startswith('kb/') for name in zf.namelist()):
                return load_kb(zip_file=zf, zip_prefix='kb/')
        return load_kb()

    def _log(self, msg: str) -> None:
        ts = datetime.now(timezone.utc).strftime('%H:%M:%S')
        self.log.append(f'[{ts} UTC] {msg}')

    def _remaining_ids(self, plan: dict[str, Any]) -> set[str]:
        return {wid for wid in plan['item_meta'] if wid not in plan['resolved_layers']}

    def _make_watchdog(self) -> StallWatchdog:
        return StallWatchdog(timeout_sec=float(self.cfg.stall_timeout_sec))

    # --- Staged Public API (shared by Ordinary Notebook & Studio CLI) ---

    def plan(self) -> dict[str, Any]:
        return build_work_plan(
            self.strings,
            self.dlc_tables,
            self.mod_tables,
            self.official_mem,
            self.glossary,
            storage=self.storage,
            rules=self.rules,
            tiered_dicts=self.tiered_dicts,
            rail_references=self.kb.policies.get('rail_references'),
            curated_overrides=self.curated_overrides,
            routes=self.effective_routes,
            scope=self.cfg.scope,
            canary_paks=self.cfg.canary_paks,
            pilot_paks=self.cfg.pilot_paks,
            exclude_dlc_paks=self.cfg.exclude_dlc_paks,
            exclude_mod_paks=self.cfg.exclude_mod_paks,
            force_retranslate_paks=self.cfg.force_retranslate_paks,
            reuse_all_runs=self.reuse_drive_tm,
            reuse_official_tm=self.reuse_official_tm,
            use_glossary_exact=self.cfg.use_glossary_exact,
            audit_force_pairs=self.audit_force_pairs,
            audit_force_meta=self.meta.get('audit_force_meta'),
        )

    def plan_summary(self, work_plan: dict[str, Any] | None = None) -> dict[str, Any]:
        p = work_plan or self.plan()
        return {
            'unique': len(p['item_meta']),
            'unique_sids': len(p['selected_sids']),
            'stations': len(p['station_queue']),
            'individual': len(p['individual_queue']),
            'source_bytes': p['source_bytes'],
            'layers': dict(p['layer_counts']),
            'work_root': str(self.cfg.work_root),
            'run_tag': self.cfg.run_tag,
            'resume': True,
            'reuse_tm': self.effective_config['reuse_drive_tm'],
            'cache_hits': p.get('cache_hits', {}),
            'input_compatibility': self.input_compatibility,
            'context': {**self.context_coverage,
                        'neighbor_tasks': sum(bool(m.get('references', {}).get('neighbors')) for m in p['item_meta'].values())},
            'input_sha': self.input_sha,
        }

    def prepare_dossiers(
        self,
        *,
        llm_call: Callable[[str, str], str] | None = None,
        client: OpenAICompatClient | None = None,
    ) -> dict[str, dict[str, Any]]:
        if not self.cfg.dossier_enabled:
            return self.dossiers
        effective_call = llm_call
        cli = client or self.main_client
        if effective_call is None and cli is not None:
            effective_call = lambda sys_p, usr_p: cli.complete(sys_p, usr_p, temperature=0.1)
        p = self.plan()
        by_pak: dict[str, list[str]] = {}
        regions = {}
        for _sid, meta in p['item_meta'].items():
            for pak in meta['paks']:
                by_pak.setdefault(pak, []).append(meta['source'])
                regions[pak] = meta['region']
        for pak_name, samples in sorted(by_pak.items()):
            self.dossiers[pak_name] = build_dossier(
                pak_name, samples[:20], region=regions[pak_name],
                kb=self.kb, dossier_dir=self.storage.dossiers_dir, llm_call=effective_call,
            )
            if not self.dossiers[pak_name].get('verified'):
                self._log(f"dossier {pak_name} skipped: {self.dossiers[pak_name].get('reason', 'no evidence')}")
        return self.dossiers

    def preview(self, *, max_rows: int = 12, client: OpenAICompatClient | None = None) -> list[dict[str, str]]:
        cli = client or self.main_client
        if cli is None:
            raise RuntimeError('preview 需要提供 main_client')
        return run_preview(
            self.plan(), kb=self.kb, rules=self.rules, client=cli,
            max_rows=max_rows, max_workers=self.active_max_workers, watchdog=self._make_watchdog(),
        )

    def _adopt_reused(self, plan: dict[str, Any]) -> None:
        # Freeze adopted texts even if a different batch is edited or the
        # environment switch changes before the next restart.
        if plan.get('reused_tm'):
            self.storage.append_ai_tm(plan['reused_tm'])
            plan['reused_tm'] = []
        if plan.get('reused_stations'):
            self.storage.append_station_tm(plan['reused_stations'])
            plan['reused_stations'] = []

    def run_translate(self, *, client: OpenAICompatClient | None = None) -> dict[str, Any]:
        cli = client or self.main_client
        if cli is None:
            raise RuntimeError('run_translate 需要提供 main_client')
        plan = self.plan()
        self._adopt_reused(plan)
        self.confirmed_stubborn = False
        stall_rounds = 0
        budget_blocked = set()
        blocked_stations = {}
        wd = self._make_watchdog()

        for rnd in range(1, max(1, self.cfg.max_heal_rounds) + 1):
            rem_before = self._remaining_ids(plan)
            self._log(f'round {rnd}: remaining_before={len(rem_before)}')
            if not rem_before:
                break
            self.station_zh, st_audit = run_stage1_stations(
                plan, kb=self.kb, rules=self.rules, storage=self.storage, client=cli,
                max_workers=self.active_max_workers, watchdog=wd, reuse_all_runs=self.reuse_drive_tm,
            )
            self.low_conf_stations.update(r['key'] for r in st_audit if r.get('confidence') == 'low')
            result = run_stage2_translate(
                plan, kb=self.kb, rules=self.rules, storage=self.storage, client=cli,
                station_zh=self.station_zh, dossiers=self.dossiers,
                station_fallback_limit=self.cfg.station_fallback_limit,
                dossier_enabled=self.cfg.dossier_enabled,
                batch_rows=self.cfg.batch_rows,
                max_batch_chars=self.cfg.max_batch_chars,
                rolling_window=self.cfg.rolling_window,
                context_tokens=self.cfg.context_tokens, token_counter=self.cfg.token_counter,
                max_workers=self.active_max_workers,
                watchdog=wd,
            )
            plan = self.plan()
            rem_after = self._remaining_ids(plan)
            blocked_stations = result['blocked_stations']
            budget_blocked = {f['id'] for f in result['failed'] if f.get('defect') == 'context_budget_exceeded'} & rem_after
            self._log(f'round {rnd}: remaining_after={len(rem_after)}')
            if not rem_after:
                break
            if blocked_stations:
                self._log(f"round {rnd}: deferred={result['station_deferred']} "
                          f"station_fallback_limit={self.cfg.station_fallback_limit} "
                          f"stations={list(blocked_stations.items())[:5]}")
                # Zero row progress is expected while a hub awaits another
                # station attempt. Never classify its dependents as stubborn.
                continue
            if rem_after == budget_blocked:
                break
            if rem_after == rem_before:
                self.confirmed_stubborn = True
                self._log(f'early_stop: exact zero progress on {len(rem_after)} items')
                break
            if len(rem_after) >= len(rem_before):
                stall_rounds += 1
                if stall_rounds >= 2:
                    self.confirmed_stubborn = True
                    self._log(f'early_stop: stalled 2 rounds on {len(rem_after)} items')
                    break
            else:
                stall_rounds = 0

        if budget_blocked:
            # Configuration limits are not failed model translations. Do not
            # authorize the automatic partial-release path for these records.
            self.confirmed_stubborn = False
            self._log(f'context_budget_exceeded: {len(budget_blocked)}，请增加 context_tokens 后续跑')
        return {'plan': plan, 'remaining': len(self._remaining_ids(plan)), 'confirmed_stubborn': self.confirmed_stubborn,
                'budget_blocked': sorted(budget_blocked), 'blocked_stations': blocked_stations}

    def run_review(
        self,
        work_plan: dict[str, Any] | None = None,
        *,
        client: OpenAICompatClient | None = None,
        arbiter_client: OpenAICompatClient | None = None,
        polish_client: OpenAICompatClient | None = None,
    ) -> dict[str, Any]:
        plan = work_plan or self.plan()
        if not self.cfg.review_enabled:
            if not plan.get('required_mandatory'):
                self.storage.merge_mandatory_audit_state(upserts=[], resolved_keys=[])
            return {'reviewed': 0, 'ok': 0, 'direct_commits': 0, 'staged_proposals': 0, 'unresolved': 0}
        cli = client or self.review_client or self.main_client
        if cli is None:
            raise RuntimeError('run_review 需要提供 review_client 或 main_client')
        self._adopt_reused(plan)
        rev_workers = int(self.active_review_max_workers or self.active_max_workers or 1)
        plan['review_dossiers'] = {}
        if self.cfg.dossier_enabled:
            for pak in {m['pak'] for m in plan['item_meta'].values()}:
                dossier = self.dossiers.get(pak) or load_dossier(self.storage.dossiers_dir, pak)
                if dossier and dossier.get('pak') == pak:
                    block = format_dossier_block(dossier)
                    if block:
                        plan['review_dossiers'][pak] = block
        stats = run_review_and_arbiter(
            plan, kb=self.kb, rules=self.rules, storage=self.storage,
            client=cli,
            arbiter_client=arbiter_client or self.arbiter_client,
            polish_client=polish_client or self.polish_client,
            scope=self.cfg.review_scope,
            tiered=self.cfg.review_tiered,
            fast_review=self.cfg.review_fast,
            arbiter_enabled=self.cfg.arbiter_enabled,
            allow_shared_arbiter=self.cfg.allow_shared_arbiter,
            polish_enabled=self.cfg.polish_enabled,
            stage_proposals=self.cfg.stage_proposals,
            budget=TranslationBudget(self.cfg.context_tokens, self.cfg.max_batch_chars,
                                     self.cfg.token_counter or estimate_tokens),
            batch_rows=self.cfg.review_batch_rows,
            arbiter_batch_rows=self.cfg.arbiter_batch_rows,
            polish_batch_rows=self.cfg.polish_batch_rows,
            low_conf_stations=self.low_conf_stations,
            max_workers=rev_workers,
            watchdog=self._make_watchdog(),
        )
        self._log(f'review: {stats}')
        if stats['arbiter']['deferred']:
            self._log('仲裁待办已保存，请提供 arbiter_client 或显式允许共享二审客户端后续跑')
        return stats

    def run_pack(
        self,
        work_plan: dict[str, Any] | None = None,
        *,
        allow_partial: bool | None = None,
    ) -> dict[str, Any]:
        plan = work_plan or self.plan()
        partial = self.cfg.allow_partial if allow_partial is None else allow_partial
        cfg_lines = [
            f'input_sha={self.input_sha} compatibility={self.input_compatibility} kb_sha256={self.kb.sha256[:12]}',
            *[f"config.{k}={v['value']!r} (source={v['source']})" for k, v in self.effective_config.items()],
        ]
        return pack_and_archive(
            plan,
            self.strings,
            self.dlc_tables,
            self.mod_tables,
            rules=self.rules,
            storage=self.storage,
            repak_bin=self.cfg.repak_bin,
            bundle_mode=self.bundle_mode,
            scope=self.cfg.scope,
            active_mod_paks=self.active_mod_paks,
            merge_previous_mods=self.cfg.merge_previous_mods,
            exclude_dlc_paks=self.cfg.exclude_dlc_paks,
            exclude_mod_paks=self.cfg.exclude_mod_paks,
            canary_paks=self.cfg.canary_paks,
            pilot_paks=self.cfg.pilot_paks,
            dlc_binary_patches=self.dlc_binary_patches,
            binary_sources=self.meta.get('binary_sources'),
            include_binary_patches=self.cfg.include_binary_patches,
            separate_assets=self.separate_assets,
            separate_overhaul_pak=self.separate_overhaul_pak,
            prune_library=self.cfg.prune_library,
            allow_partial=partial,
            diagnostic_only=bool(self.cfg.allow_partial and partial),
            strict_p1_gate=self.cfg.strict_p1_gate,
            release_prefix=self.cfg.release_prefix,
            require_audit_file=self.cfg.require_audit_file,
            extra_log=cfg_lines + self.log,
        )

    def run(self) -> dict[str, Any]:
        self.prepare_dossiers()
        tr = self.run_translate()
        rev = self.run_review(tr['plan'])
        pack_res = self.run_pack(tr['plan'])
        return {
            'kb_sha256': self.kb.sha256,
            'input_sha': self.input_sha,
            'effective_config': self.effective_config,
            'confirmed_stubborn': tr['confirmed_stubborn'],
            'review': rev,
            'pack': pack_res,
            'log': self.log,
        }

    # --- Stage-Aware Continuous Unattended API ---

    def _run_with_recovery(
        self,
        stage_name: str,
        model_kind: str,
        fn: Callable[[], Any],
        *,
        slots_state: dict[str, int | None],
        on_ensure_stage_model: Callable[[str, int | None], OpenAICompatClient] | None = None,
        on_recover: Callable[[str, str, str], None] | None = None,
    ) -> Any:
        for attempt in range(self.cfg.max_recoveries + 1):
            try:
                return fn()
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                if is_budget_stop_error(exc):
                    self._log(f'budget_stop in {stage_name}: {exc}')
                    raise
                tb = traceback.format_exc()
                self._log(f'error in {stage_name} (model={model_kind}) attempt {attempt + 1}: {type(exc).__name__}: {exc}')
                if attempt >= self.cfg.max_recoveries:
                    raise
                diag_client = self.review_client if model_kind == 'review' else self.main_client
                action, reason = decide_recovery_action(stage_name, exc, tb, client=diag_client)
                self._log(f'recovery stage={stage_name} model={model_kind} action={action} reason={reason}')
                if action == 'ABORT':
                    raise
                def _invoke_ensure(kind: str, cap: int | None) -> OpenAICompatClient:
                    assert on_ensure_stage_model is not None
                    try:
                        return on_ensure_stage_model(kind, cap, force_restart=True)
                    except TypeError:
                        return on_ensure_stage_model(kind, cap)

                if action == 'REPAIR_JSONL':
                    self.storage.repair_corrupt_jsonl_files()
                elif action == 'LOWER_SLOTS':
                    cur = int(slots_state.get(model_kind) or (self.active_review_max_workers if model_kind == 'review' else self.active_max_workers) or 1)
                    new_slots = max(1, cur // 2)
                    slots_state[model_kind] = new_slots
                    if model_kind == 'review':
                        self.active_review_max_workers = new_slots
                    else:
                        self.active_max_workers = new_slots
                    if on_ensure_stage_model is not None:
                        restarted = _invoke_ensure(model_kind, new_slots)
                        if model_kind == 'review':
                            self.review_client = restarted
                        else:
                            self.main_client = restarted
                elif action == 'RETRY_SAME':
                    if on_ensure_stage_model is not None:
                        restarted = _invoke_ensure(model_kind, slots_state.get(model_kind))
                        if model_kind == 'review':
                            self.review_client = restarted
                        else:
                            self.main_client = restarted
                if on_recover is not None:
                    on_recover(stage_name, action, reason)

    def run_unattended(
        self,
        *,
        review_only: bool = False,
        on_switch_to_review: Callable[[], OpenAICompatClient] | None = None,
        on_ensure_stage_model: Callable[..., OpenAICompatClient] | None = None,
        on_recover: Callable[..., None] | None = None,
        on_finalize: Callable[[BaseException | None], None] | None = None,
    ) -> dict[str, Any]:
        hard_err: BaseException | None = None
        slots_state: dict[str, int | None] = {
            'translate': int(self.active_max_workers or 1),
            'review': int(self.active_review_max_workers or self.active_max_workers or 1),
        }

        def _ensure(kind: str, cap: int | None, *, force_restart: bool = False) -> OpenAICompatClient:
            if cap is not None:
                if kind == 'review':
                    self.active_review_max_workers = int(cap)
                else:
                    self.active_max_workers = int(cap)
            if on_ensure_stage_model is not None:
                try:
                    cli = on_ensure_stage_model(kind, cap, force_restart=force_restart)
                except TypeError:
                    cli = on_ensure_stage_model(kind, cap)
            elif kind == 'review' and on_switch_to_review is not None:
                cli = on_switch_to_review()
            elif kind == 'review':
                cli = self.review_client or self.main_client
            else:
                cli = self.main_client
            if cli is None:
                raise RuntimeError(f'阶段 {kind} 缺少可用模型客户端')
            if kind == 'review':
                self.review_client = cli
            else:
                self.main_client = cli
            return cli

        def _notify_recover(stage_name: str, action: str, reason: str) -> None:
            if on_recover is None:
                return
            try:
                on_recover(stage_name, action, reason)
            except TypeError:
                on_recover(action, reason)

        try:
            budget_blocked = []
            blocked_stations = {}
            if review_only:
                plan = self.plan()
                self.confirmed_stubborn = False
                self._log(f'review_only=True remaining={len(self._remaining_ids(plan))}')
            else:
                _ensure('translate', slots_state['translate'])
                if self.cfg.dossier_enabled:
                    self._run_with_recovery(
                        'dossier', 'translate', self.prepare_dossiers,
                        slots_state=slots_state,
                        on_ensure_stage_model=_ensure if (on_ensure_stage_model or on_switch_to_review) else None,
                        on_recover=_notify_recover,
                    )
                tr = self._run_with_recovery(
                    'translate', 'translate', lambda: self.run_translate(client=self.main_client),
                    slots_state=slots_state,
                    on_ensure_stage_model=_ensure if (on_ensure_stage_model or on_switch_to_review) else None,
                    on_recover=_notify_recover,
                )
                plan = tr['plan']
                budget_blocked = tr.get('budget_blocked', [])
                blocked_stations = tr.get('blocked_stations', {})

            _ensure('review', slots_state['review'])
            rev = self._run_with_recovery(
                'review', 'review', lambda: self.run_review(plan, client=self.review_client),
                slots_state=slots_state,
                on_ensure_stage_model=_ensure if (on_ensure_stage_model or on_switch_to_review) else None,
                on_recover=_notify_recover,
            )

            # Post-review heal: explicitly switch back to translate model, then re-switch to review model
            rem_final = len(self._remaining_ids(plan))
            if rem_final > len(budget_blocked) and not blocked_stations and not self.confirmed_stubborn and not review_only:
                self._log(f'post_review_heal remaining={rem_final}')
                _ensure('translate', slots_state['translate'])
                tr2 = self._run_with_recovery(
                    'post_review_heal', 'translate', lambda: self.run_translate(client=self.main_client),
                    slots_state=slots_state,
                    on_ensure_stage_model=_ensure if (on_ensure_stage_model or on_switch_to_review) else None,
                    on_recover=_notify_recover,
                )
                plan = tr2['plan']
                budget_blocked = tr2.get('budget_blocked', [])
                blocked_stations = tr2.get('blocked_stations', {})
                _ensure('review', slots_state['review'])
                rev = self._run_with_recovery(
                    'post_review_recheck', 'review', lambda: self.run_review(plan, client=self.review_client),
                    slots_state=slots_state,
                    on_ensure_stage_model=_ensure if (on_ensure_stage_model or on_switch_to_review) else None,
                    on_recover=_notify_recover,
                )
                rem_final = len(self._remaining_ids(plan))

            if not self.cfg.allow_partial:
                if blocked_stations:
                    raise RuntimeError(
                        f'有 {len(blocked_stations)} 个站名未解决，整句回退超过 station_fallback_limit。'
                        f'请核对站名后续跑，已保存其他进度。示例 {list(blocked_stations.items())[:3]}')
                if rev.get('arbiter', {}).get('deferred'):
                    raise RuntimeError('仲裁待办已保存，请提供 arbiter_client 或开启 allow_shared_arbiter 后续跑二审')
                if budget_blocked:
                    raise RuntimeError(
                        f'仍有 {len(budget_blocked)} 条原文超过上下文预算，已保存其他进度。'
                        f'请增加模型上下文及 context_tokens 后续跑。示例 {budget_blocked[:3]}'
                    )
                self.storage.verify_mandatory_audit_gate(require_file=True)
            allow_partial = bool(self.cfg.allow_partial or (
                self.confirmed_stubborn and 0 < rem_final <= self.cfg.stubborn_fallback_max
            ))
            if rem_final > 0 and not allow_partial:
                raise RuntimeError(
                    f'最终仍有 {rem_final} 条未完成（confirmed_stubborn={self.confirmed_stubborn}, '
                    f'fallback上限={self.cfg.stubborn_fallback_max}），拒绝导出残缺包！'
                )
            pack_res = self._run_with_recovery(
                'pack', 'review', lambda: self.run_pack(plan, allow_partial=allow_partial),
                slots_state=slots_state,
                on_ensure_stage_model=None,
                on_recover=_notify_recover,
            )
            return {
                'kb_sha256': self.kb.sha256,
                'input_sha': self.input_sha,
                'effective_config': self.effective_config,
                'confirmed_stubborn': self.confirmed_stubborn,
                'review': rev,
                'pack': pack_res,
                'log': self.log,
            }
        except BaseException as exc:
            hard_err = exc
            ts = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
            diag_dir = self.storage.releases_dir / f'{self.cfg.release_prefix}-error-{ts}'
            diag_dir.mkdir(parents=True, exist_ok=True)
            diag_md = '\n'.join([
                f'# TSW7 无人值守硬报错诊断单 ({ts} UTC)',
                '',
                f'- **RUN_TAG**: `{self.cfg.run_tag}`',
                f'- **INPUT_SHA**: `{self.input_sha}`',
                f'- **异常**: `{type(exc).__name__}: {exc}`',
                '',
                '## Traceback',
                '```text',
                traceback.format_exc().strip(),
                '```',
                '',
                '## 环境快照',
                '```text',
                capture_gpu_snapshot() or '(无快照)',
                '```',
                '',
                '## 事件日志',
                *[f'- {line}' for line in self.log],
                '',
            ])
            (diag_dir / 'ERROR_DIAGNOSIS.md').write_text(diag_md, encoding='utf-8')
            raise
        finally:
            if on_finalize is not None:
                on_finalize(hard_err)


def run_pipeline(
    cfg: WorkflowConfig,
    *,
    main_client: OpenAICompatClient,
    review_client: OpenAICompatClient | None = None,
    arbiter_client: OpenAICompatClient | None = None,
    polish_client: OpenAICompatClient | None = None,
) -> dict[str, Any]:
    return TranslationWorkflow(
        cfg,
        main_client=main_client,
        review_client=review_client,
        arbiter_client=arbiter_client,
        polish_client=polish_client,
    ).run()
