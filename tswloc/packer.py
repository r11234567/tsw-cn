"""Dual-gate packer, .locres v2 builder, repak runner, and release archiver.

Layer 4 (L4): may import only L1-L3 (`locres`, `text_utils`, `rules_engine`, `storage`).
"""
from __future__ import annotations

import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .locres import save as save_locres
from .rules_engine import RulesEngine
from .storage import RunStorage
from .text_utils import check_table_term_consistency, is_translatable


def _run_repak_pack(repak_bin: Path, stage_dir: Path, out_pak: Path) -> None:
    out_pak.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(repak_bin), 'pack', '--version', 'V11', str(stage_dir), str(out_pak)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f'repak pack failed ({out_pak.name}): {proc.stderr or proc.stdout}')


def pack_and_archive(
    plan: dict[str, Any],
    strings: dict[str, dict[str, Any]],
    dlc_tables: dict[str, dict[str, Any]],
    mod_tables: dict[str, Any],
    *,
    rules: RulesEngine,
    storage: RunStorage,
    repak_bin: Path,
    allow_partial: bool = False,
    separate_overhaul_pak: bool = True,
    release_prefix: str = 'v10-run',
    require_audit_file: bool = True,
    extra_log: list[str] | None = None,
) -> dict[str, Any]:
    """Enforce dual gates (completeness + mandatory audit ledger), P1 checks, pack PAKs, and archive."""
    # Gate 1: Mandatory audit ledger (Fail-Closed)
    storage.verify_mandatory_audit_gate(require_file=require_audit_file)

    resolved: dict[str, tuple[str, str]] = plan.get('resolved_layers') or {}
    remaining = [sid for sid in plan.get('selected_sids', ()) if sid not in resolved]
    # Gate 2: Completeness
    if remaining and not allow_partial:
        raise RuntimeError(f'仍有 {len(remaining)} 条待译未完成，拒绝出包！')

    dlc_stage = storage.output_dir / '_stage_dlc'
    overhaul_stage = storage.output_dir / '_stage_overhaul'
    for st in (dlc_stage, overhaul_stage):
        if st.exists():
            shutil.rmtree(st)

    p1_errors: list[dict[str, Any]] = []
    consistency_warnings: list[dict[str, Any]] = []
    has_dlc = False
    has_overhaul = False

    for slot, tbl in sorted(dlc_tables.items()):
        pak_name = str(tbl.get('pak') or '')
        is_overhaul = bool(tbl.get('overhaul')) and separate_overhaul_pak
        target_stage = overhaul_stage if is_overhaul else dlc_stage
        out_rows: dict[str, tuple[int, str]] = {}
        check_rows: list[tuple[str, str, str]] = []

        for entry in tbl.get('entries') or ():
            key, h, literal_zh, sid = entry[0], int(entry[1]), entry[2], entry[3]
            src = entry[4] if len(entry) >= 5 and entry[4] else (strings[sid]['s'] if sid and sid in strings else '')
            if sid is not None:
                pair = resolved.get(sid)
                if pair is None:
                    if allow_partial:
                        zh = src
                    else:
                        raise RuntimeError(f'缺少译文 sid={sid} ({slot}:{key})')
                else:
                    zh = pair[1]
            else:
                zh = literal_zh if literal_zh is not None else src

            zh = rules.normalize_post(str(zh), pak_name)
            p1_hits = rules.check_p1(str(src), zh, stage='pack_gate')
            if p1_hits:
                p1_errors.append({
                    'slot': slot,
                    'key': key,
                    'pak': pak_name,
                    'issues': [hit.rule_id for hit in p1_hits],
                    'source': src,
                    'zh': zh,
                })
            out_rows[key] = (h, zh)
            if src and is_translatable(str(src)):
                check_rows.append((key, str(src), zh))

        if check_rows:
            consistency_warnings.extend(check_table_term_consistency(slot, check_rows))

        save_locres(target_stage / slot, out_rows, version=2)
        if is_overhaul:
            has_overhaul = True
        else:
            has_dlc = True

    if p1_errors:
        sample = p1_errors[:3]
        raise RuntimeError(f'打包终检命中 {len(p1_errors)} 条 P1 硬错误，拒绝出包！示例: {sample}')

    built_paks: list[Path] = []
    if has_dlc:
        dlc_pak = storage.output_dir / 'TSW7-ZH-DLC.pak'
        _run_repak_pack(repak_bin, dlc_stage, dlc_pak)
        built_paks.append(dlc_pak)
    if has_overhaul:
        ov_pak = storage.output_dir / 'TSW7-ZH-OfficialOverhaul.pak'
        _run_repak_pack(repak_bin, overhaul_stage, ov_pak)
        built_paks.append(ov_pak)

    # Archive release artifacts + RUN_SUMMARY.md
    ts = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    release_dir = storage.releases_dir / f'{release_prefix}-{ts}'
    release_dir.mkdir(parents=True, exist_ok=True)
    archived: list[str] = []
    for p in built_paks:
        dst = release_dir / p.name
        shutil.copy2(p, dst)
        archived.append(dst.name)

    for aux in (
        storage.proposals_csv_path,
        storage.proposals_jsonl_path,
        storage.mandatory_audit_path,
        storage.unresolved_legacy_path,
        storage.stage1_stations_csv_path,
        storage.failure_events_path,
    ):
        if aux.is_file():
            dst = release_dir / aux.name
            shutil.copy2(aux, dst)
            archived.append(dst.name)

    summary_lines = [
        f'# TSW7 v10 构建报告 ({ts} UTC)',
        '',
        f'- **RUN_TAG**: `{storage.run_tag}`',
        f'- **总词条**: {len(plan.get("selected_sids", ())):,}',
        f'- **剩余未译**: {len(remaining):,} (allow_partial={allow_partial})',
        f'- **P1 硬错误**: {len(p1_errors)}',
        f'- **表内一致性告警**: {len(consistency_warnings)}',
        '',
        '## 归档文件',
        *[f'- `{name}`' for name in archived],
        '',
    ]
    if extra_log:
        summary_lines.extend(['## 事件日志', *[f'- {line}' for line in extra_log], ''])
    summary_path = release_dir / 'RUN_SUMMARY.md'
    summary_path.write_text('\n'.join(summary_lines), encoding='utf-8')

    return {
        'built_paks': built_paks,
        'release_dir': release_dir,
        'summary_path': summary_path,
        'archived': archived,
        'remaining': len(remaining),
        'consistency_warnings': consistency_warnings,
    }
