"""V9 notebook fixtures used only for historical regression tests."""
from pathlib import Path
from textwrap import dedent

def load_sections(path: Path) -> dict[str, str]:
    """Utility helper retained for legacy section-based test fixtures."""
    text = path.read_text(encoding='utf-8')
    parts = text.split('# %% ')[1:]
    out = {}
    for part in parts:
        name, body = part.split('\n', 1)
        out[name.strip()] = body.strip()
    return out


def review_patch(rt: dict[str, str]) -> str:
    """Legacy kernel hot-patch helper retained solely for test_reference_pass compatibility."""
    engine, backend = rt['engine'], rt['backend']
    sections = [
        '''if not all(k in globals() for k in ('_TM_LOCK', '_DRIVE_SYNC_LOCK', 'RUN_TAG', 'STRINGS',
                                    'start_llama_server', '_ensure_hf_gguf', 'unique_rows')):
    raise RuntimeError('请在已加载第 1–3 节的 Studio 会话中使用。')
if AI_REVIEW_MODEL != 'gemma4-31b' or AI_REVIEW_REASONING_EFFORT != 'off':
    raise RuntimeError('此补丁适用于 Gemma 4 31B 非思考审校。')
''',
        engine[engine.index('def detect_gpu_tier('):engine.index('CURATED_OVERRIDES_RAW_URL =')],
        engine[engine.index('def _iter_jsonl_tm_records'):engine.index('def prune_library_to_current')],
        engine[engine.index('def load_jsonl_tm'):engine.index('def load_imported_paks')],
        engine[engine.index('def _route_mode('):engine.index('def tm_key_for_item(')],
        engine[engine.index('_request_state ='):engine.index('def llm_translate_batch(')],
        engine[engine.index('def make_batches('):engine.index('def translate_with_bisect(')],
        engine[engine.index('_CRITIC_CHECKS ='):],
        backend[backend.index('def start_llama_server('):backend.index("if not globals().get('COMPARE_QUANTS'")],
        '\n'.join(s for s in rt['config'].splitlines() if s.startswith('GEMMA_')),
        '''flush_jsonl_tm()
AI_REVIEW_SKIP_DONE = True
serving_model = None
print('已载入 Gemma 加速补丁，批次', RUN_TAG, '已记录审校键和译文摘要', len(load_review_done(run_tag=RUN_TAG)))
print('请继续运行 5b。将重新加载审校服务并跳过已审且未变化的译文。')''',
    ]
    code = '\n\n'.join(sections) + '\n'
    compile(code, 'fast_review.py', 'exec')
    return code
