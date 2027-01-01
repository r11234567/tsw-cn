"""Thin backward-compatible facade delegating to tswloc.text_utils & tswloc.rules_engine.

Zero rule tables or duplicated regexes live here; all rules are loaded from kb/rules/*.json.
"""
from tswloc.rules_engine import (
    _compile_longest_match as _compile_longest_match_sub,
    get_default_rules_engine,
)
from tswloc.text_utils import (
    HAN,
    MARKER,
    MASK_TOKEN_RE,
    MOD_ID,
    NOISE,
    NUMBER,
    RAIL_CODE_RE,
    TEMPLATE_TOKEN,
    TEXT_ROLE_LABELS,
    TOKEN,
    VAR_TOKEN,
    assemble_location_track,
    assemble_service,
    assess_station_confidence,
    audit_intra_route_consistency,
    check_sentence_drop,
    check_table_term_consistency,
    clustering_stem_key,
    decompose_location_track,
    decompose_service,
    find_bare_foreign_words,
    find_station_consistency_issues,
    find_unsolicited_paren_glosses,
    fold_diacritics,
    has_broken_ftext_icu,
    has_model_artifact,
    infer_pak_region_context,
    infer_text_role,
    is_boilerplate_drive_service_desc,
    is_natural_prose_for_review,
    is_passenger_vehicle_card,
    is_passthrough_code,
    is_polysemous_ctx_term,
    is_prefixed_non_service_title,
    is_translatable,
    is_tutorial_or_scenario_title,
    is_valid_translation,
    is_vehicle_card,
    is_verbatim_exempt_vehicle_code,
    mask_protected,
    needs_context_isolated_tm,
    normalize_service_emdash,
    normalize_zh_punctuation,
    restore_line_endings,
    restore_template as _restore_template_base,
    strip_operator_suffix,
    text_sha16,
    try_compose_formation,
    unmask_protected,
    make_template,
)


def restore_template(source: str, literals: list[str], target_pattern: str):
    return _restore_template_base(
        source, literals, target_pattern,
        validator=get_default_rules_engine().is_acceptable_translation,
    )


def hard_rejection_reasons(source: str, target: str, *, mode: str = 'general', evidence: dict | None = None) -> list[str]:
    return get_default_rules_engine().hard_rejection_reasons(source, target, mode=mode, evidence=evidence)


def is_acceptable_translation(source: str, target: str, *, mode: str = 'general', evidence: dict | None = None) -> bool:
    return get_default_rules_engine().is_acceptable_translation(source, target, mode=mode, evidence=evidence)


def describe_defects(source: str, target: str, reasons: list[str] | None = None, *, evidence: dict | None = None) -> str:
    return get_default_rules_engine().describe_defects(source, target, reasons, evidence=evidence)


def audit_translation(source: str, target: str, *, hard_reasons: list[str] | None = None, evidence: dict | None = None) -> list[str]:
    return get_default_rules_engine().audit_translation(source, target, hard_reasons=hard_reasons, evidence=evidence)


def filter_inherited_region_dict(parent_region: str, parent_dict: dict[str, str]) -> dict[str, str]:
    return get_default_rules_engine().filter_inherited_dict(parent_region, parent_dict)


def is_high_risk_review_item(source: str) -> bool:
    return get_default_rules_engine().is_high_risk_review_item(source)


def find_glossary_violations(source: str, target: str, terms: dict[str, str] | None) -> list[str]:
    return get_default_rules_engine().find_glossary_violations(source, target, terms)


def review_regression_reasons(source: str, old_zh: str, new_zh: str, terms: dict[str, str] | None = None) -> list[str]:
    return get_default_rules_engine().review_regression_reasons(source, old_zh, new_zh, terms)


def detect_suspicious_review_changes(changes: list[dict]) -> list[dict]:
    return get_default_rules_engine().detect_suspicious_review_changes(changes)


def sanitize_legacy_zh(text: str, pak_name: str = '') -> str:
    return get_default_rules_engine().normalize_post(text, pak_name)


def check_hard_p1_issues(source: str, zh: str) -> list[str]:
    return get_default_rules_engine().check_p1_tags(source, zh, stage='pack_gate')


def check_fixed_text_domain_issues(source: str, zh: str, *, stage: str = 'extract_official') -> list[str]:
    return [h.rule_id for h in get_default_rules_engine().check_fixed_text_domain_issues(source, zh, stage=stage)]
