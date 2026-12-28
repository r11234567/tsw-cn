"""Clean v2 AI-verified route/vehicle dossier builder using kb/ prompts.

Layer 3 (L3): may import only L1-L2 (`kb_loader`, `text_utils`).
No legacy 42-example injection and no MediaWiki link scraping.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from .kb_loader import KnowledgeBase
from .text_utils import safe_json_loads


def dossier_path(dossier_dir: Path, pak_name: str) -> Path:
    safe_name = ''.join(ch if ch.isalnum() or ch in '-_.' else '_' for ch in pak_name)
    return Path(dossier_dir) / f'{safe_name}.json'


def load_dossier(dossier_dir: Path, pak_name: str) -> dict[str, Any] | None:
    p = dossier_path(dossier_dir, pak_name)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def format_dossier_block(dossier: dict[str, Any] | None) -> str:
    """Format a compact, verified dossier block for system prompt injection."""
    if not dossier or not dossier.get('verified', False):
        return ''
    lines: list[str] = []
    if dossier.get('pak'):
        lines.append(f"【当前包背景档案：{dossier['pak']}】")
    if dossier.get('summary'):
        lines.append(f"简介：{dossier['summary']}")
    terms = dossier.get('terms')
    if isinstance(terms, dict) and terms:
        pairs = [f'{k} -> {v}' for k, v in list(terms.items())[:24] if k and v]
        if pairs:
            lines.append('推荐专名：' + '；'.join(pairs))
    notes = dossier.get('notes')
    if notes:
        lines.append(f'注意事项：{notes}')
    return '\n'.join(lines)


def build_dossier(
    pak_name: str,
    sample_strings: list[str],
    *,
    kb: KnowledgeBase,
    dossier_dir: Path,
    llm_call: Callable[[str, str], str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Load cached v2 dossier or generate & verify one via kb/prompts/dossier_{plan,verify}.md."""
    out_path = dossier_path(dossier_dir, pak_name)
    if not force and out_path.is_file():
        existing = load_dossier(dossier_dir, pak_name)
        if existing and existing.get('schema_version') == 2:
            return existing

    dossier: dict[str, Any] = {
        'schema_version': 2,
        'pak': pak_name,
        'verified': False,
        'summary': '',
        'terms': {},
        'notes': '',
    }

    if llm_call is not None:
        plan_sys = kb.render_prompt('dossier_plan')
        plan_user = json.dumps(
            {'pak': pak_name, 'samples': sample_strings[:20]},
            ensure_ascii=False,
        )
        raw_plan = llm_call(plan_sys, plan_user)
        try:
            planned = safe_json_loads(raw_plan)
            if not isinstance(planned, dict):
                planned = {}
        except ValueError:
            planned = {}

        if any(k in planned for k in ('route_queries', 'rolling_stock_queries', 'term_queries')):
            dossier['queries'] = {
                'route_queries': list(planned.get('route_queries') or ()),
                'rolling_stock_queries': list(planned.get('rolling_stock_queries') or ()),
                'term_queries': list(planned.get('term_queries') or ()),
            }

        verify_sys = kb.render_prompt('dossier_verify')
        verify_user = json.dumps(
            {'pak': pak_name, 'draft': planned, 'samples': sample_strings[:20]},
            ensure_ascii=False,
        )
        raw_verify = llm_call(verify_sys, verify_user)
        verified: Any = None
        try:
            parsed_v = safe_json_loads(raw_verify)
            if isinstance(parsed_v, dict):
                verified = parsed_v
        except ValueError:
            verified = None

        if isinstance(verified, dict):
            summary = str(verified.get('route_brief') or verified.get('summary') or '').strip()
            merged_terms: dict[str, str] = {}
            raw_terms = verified.get('terms')
            if isinstance(raw_terms, dict):
                for k, v in raw_terms.items():
                    if k and v:
                        merged_terms[str(k)] = str(v).strip()
            raw_notes_map = verified.get('verified_notes')
            if isinstance(raw_notes_map, dict):
                for k, v in raw_notes_map.items():
                    if not k:
                        continue
                    if isinstance(v, dict):
                        if v.get('usable', True) and v.get('summary'):
                            merged_terms[str(k)] = str(v['summary']).strip()
                    elif isinstance(v, str) and v.strip():
                        merged_terms[str(k)] = v.strip()
            notes = str(verified.get('notes') or '').strip()
            has_content = bool(summary or merged_terms or notes)
            explicit_flag = verified.get('verified')
            dossier['verified'] = bool(explicit_flag if explicit_flag is not None else has_content) and has_content
            dossier['summary'] = summary
            dossier['terms'] = merged_terms
            dossier['notes'] = notes
        else:
            # Invalid or non-dict verify response MUST NOT be marked verified
            dossier['verified'] = False

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return dossier
