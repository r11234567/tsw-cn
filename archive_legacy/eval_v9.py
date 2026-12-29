"""Explicit opt-in V9 comparator for the golden evaluation suite."""
import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_helpers():
    src = (ROOT / 'archive_legacy' / 'colab_runtime.py').read_text(encoding='utf-8')
    tree = ast.parse(src)
    ns: dict = {'re': re, 'json': json, 'Path': Path, 'ZIP_DICTIONARIES': {}, 'DICTIONARIES_DIR': ROOT / 'kb/dictionaries'}
    wanted_assigns = {'_ROLE_PROMPT_CORE', 'ROLE_PROMPT_SUFFIXES', '_PROMPT_TERM_STOPWORDS'}
    wanted_funcs = {'_clean_dict_kv', 'load_tiered_dictionaries', '_is_short_upper_acronym', 'build_term_matcher'}
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in wanted_assigns:
                nodes.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in wanted_funcs:
            nodes.append(node)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'colab_runtime.py', 'exec'), ns)
    if not ns.get('_ROLE_PROMPT_CORE') or not ns.get('ROLE_PROMPT_SUFFIXES') or not ns.get('load_tiered_dictionaries'):
        raise RuntimeError('Failed to extract production runtime helpers from colab_runtime.py')
    return ns
