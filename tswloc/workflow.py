"""Unified end-to-end TSW7 localization workflow (single source of truth for CLI & Notebooks).

Layer 5 (L5): orchestrates L1-L4 modules.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from .kb_loader import KnowledgeBase, load_kb
from .llm_client import OpenAICompatClient
from .packer import pack_and_archive
from .planner import build_work_plan
from .reviewer import run_review_and_arbiter
from .rules_engine import RulesEngine
from .storage import RunStorage
from .translator import run_stage1_stations, run_stage2_translate


@dataclass
class WorkflowConfig:
    work_root: Path
    input_zip: Path
    run_tag: str
    repak_bin: Path
    kb_dir: Path | None = None
    scope: str = 'all'
    pilot_paks: list[str] = field(default_factory=list)
    reuse_drive_tm: bool = False
    reuse_official_tm: bool = False
    review_enabled: bool = True
    review_scope: str = 'risky'
    stage_proposals: bool = True
    max_heal_rounds: int = 4
    allow_partial: bool = False
    separate_overhaul_pak: bool = True
    release_prefix: str = 'v10-run'
    batch_rows: int = 40
    review_batch_rows: int = 10


class TranslationWorkflow:
    """Init -> Plan -> Stage1/Stage2 (+ bounded heal & early stop) -> Review -> Final Gate -> Pack & Archive."""

    def __init__(
        self,
        cfg: WorkflowConfig,
        *,
        main_client: OpenAICompatClient,
        review_client: OpenAICompatClient | None = None,
    ):
        self.cfg = cfg
        self.main_client = main_client
        self.review_client = review_client or main_client
        self.log: list[str] = []

        self.storage = RunStorage(cfg.work_root, run_tag=cfg.run_tag)
        self.kb: KnowledgeBase = self._load_kb_from_input_or_dir()
        self.rules = RulesEngine(self.kb)

        with ZipFile(cfg.input_zip) as zf:
            self.meta = json.loads(zf.read('meta.json'))
            self.strings = json.loads(zf.read('strings.json'))
            self.dlc_tables = json.loads(zf.read('dlc_tables.json'))
            self.mod_tables = json.loads(zf.read('mod_tables.json'))
            self.official_mem = json.loads(zf.read('official_memory.json')) if 'official_memory.json' in zf.namelist() else {}
            self.glossary = json.loads(zf.read('glossary.json')) if 'glossary.json' in zf.namelist() else {}
            self.tiered_dicts = json.loads(zf.read('dictionaries.json')) if 'dictionaries.json' in zf.namelist() else {}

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

    def _plan(self) -> dict[str, Any]:
        return build_work_plan(
            self.strings,
            self.dlc_tables,
            self.mod_tables,
            self.official_mem,
            self.glossary,
            storage=self.storage,
            rules=self.rules,
            tiered_dicts=self.tiered_dicts,
            routes=self.meta.get('routes'),
            scope=self.cfg.scope,
            pilot_paks=self.cfg.pilot_paks,
            reuse_all_runs=self.cfg.reuse_drive_tm,
            reuse_official_tm=self.cfg.reuse_official_tm,
            audit_force_pairs=self.audit_force_pairs,
        )

    def _remaining_ids(self, plan: dict[str, Any]) -> set[str]:
        return {sid for sid in plan['selected_sids'] if sid not in plan['resolved_layers']}

    def run(self) -> dict[str, Any]:
        plan = self._plan()
        confirmed_stubborn = False
        low_conf_stations: set[str] = set()
        station_zh: dict[str, str] = {}

        # Stage 1 + Stage 2 with bounded auto-heal and exact zero-progress early stop
        for rnd in range(1, max(1, self.cfg.max_heal_rounds) + 1):
            rem_before = self._remaining_ids(plan)
            self.log.append(f'round {rnd}: remaining_before={len(rem_before)}')
            if not rem_before:
                break

            station_zh, st_audit = run_stage1_stations(
                plan,
                kb=self.kb,
                rules=self.rules,
                storage=self.storage,
                client=self.main_client,
            )
            low_conf_stations = {r['source'] for r in st_audit if r.get('confidence') == 'low'}

            run_stage2_translate(
                plan,
                kb=self.kb,
                rules=self.rules,
                storage=self.storage,
                client=self.main_client,
                station_zh=station_zh,
                batch_rows=self.cfg.batch_rows,
            )

            plan = self._plan()
            rem_after = self._remaining_ids(plan)
            self.log.append(f'round {rnd}: remaining_after={len(rem_after)}')
            if not rem_after:
                break
            if rem_after == rem_before:
                confirmed_stubborn = True
                self.log.append(f'early_stop: exact zero progress on {len(rem_after)} items')
                break

        # Review + arbiter with unified writeback gate & mandatory ledger
        review_stats: dict[str, Any] = {'reviewed': 0, 'ok': 0, 'direct_commits': 0, 'staged_proposals': 0, 'unresolved': 0}
        if self.cfg.review_enabled:
            review_stats = run_review_and_arbiter(
                plan,
                kb=self.kb,
                rules=self.rules,
                storage=self.storage,
                client=self.review_client,
                scope=self.cfg.review_scope,
                stage_proposals=self.cfg.stage_proposals,
                batch_rows=self.cfg.review_batch_rows,
                low_conf_stations=low_conf_stations,
            )
            self.log.append(f'review: {review_stats}')
        else:
            # Ensure mandatory ledger exists cleanly (fail-closed gate checks it)
            self.storage.merge_mandatory_audit_state(upserts=[], resolved_keys=[])

        # Pack & archive (enforces dual gates)
        pack_res = pack_and_archive(
            plan,
            self.strings,
            self.dlc_tables,
            self.mod_tables,
            rules=self.rules,
            storage=self.storage,
            repak_bin=self.cfg.repak_bin,
            allow_partial=self.cfg.allow_partial,
            separate_overhaul_pak=self.cfg.separate_overhaul_pak,
            release_prefix=self.cfg.release_prefix,
            require_audit_file=True,
            extra_log=self.log,
        )
        return {
            'kb_sha256': self.kb.sha256,
            'confirmed_stubborn': confirmed_stubborn,
            'review': review_stats,
            'pack': pack_res,
            'log': self.log,
        }


def run_pipeline(
    cfg: WorkflowConfig,
    *,
    main_client: OpenAICompatClient,
    review_client: OpenAICompatClient | None = None,
) -> dict[str, Any]:
    return TranslationWorkflow(cfg, main_client=main_client, review_client=review_client).run()
