"""Unified local CLI entrypoint backed directly by tswloc.workflow.TranslationWorkflow."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import requests

from tools.benchmark import l4_profiles, sweep
from commercial_api import BudgetStop, CommercialClient
from tools.setup_4060 import BINARY, WEIGHTS
from tswloc.llm_client import LlamaServerManager, OpenAICompatClient, detect_gpu_tier
from tswloc.workflow import TranslationWorkflow, WorkflowConfig, resolve_input_zip

ROOT = Path(__file__).resolve().parent
REPAK = ROOT / 'tools' / 'repak.exe'
PRESETS = {
    'l4': dict(slots=6, rows=12, stations=24, chars=1800, model='qwen3.8-27b'),
    '4060': dict(slots=2, rows=8, stations=14, chars=1350, model='qwen3-4b'),
    'api': dict(slots=2, rows=16, stations=24, chars=2400, model=''),
}


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', nargs='?', choices=('plan', 'bench', 'run', 'pack'), default='plan')
    p.add_argument('--mode', choices=PRESETS, default='4060')
    p.add_argument('--input', type=Path, help='默认选取工作目录 inputs 下最新的翻译输入 ZIP')
    p.add_argument('--work', type=Path, default=ROOT / 'tsw-cn')
    p.add_argument('--pak', action='append', help='Exact DLC or Mod name, repeatable')
    p.add_argument('--scope', choices=('all', 'dlc', 'mods'), default='all')
    p.add_argument('--run-tag')
    p.add_argument('--quant', choices=['Q4_K_M', 'Q5_K_M', 'Q5_K_XL'], default='Q5_K_M')
    p.add_argument('--web-lookup', action='store_true', help='Enable route/vehicle dossier generation')
    p.add_argument('--no-review', action='store_true', help='Skip automatic secondary review on managed L4 runs')
    p.add_argument('--slots', type=int)
    p.add_argument('--chars', type=int)
    p.add_argument('--station-fallback-limit', type=int, default=WorkflowConfig.station_fallback_limit,
                   help='每个缺失站名允许整句翻译的最大任务数，0 关闭整句回退')
    p.add_argument('--model')
    p.add_argument('--endpoint', help='Already running loopback llama-server base URL, no /v1')
    p.add_argument('--binary', type=Path, default=BINARY)
    p.add_argument('--gguf', type=Path, default=WEIGHTS)
    p.add_argument('--stations', type=int, default=96, help='Benchmark station count')
    p.add_argument('--general', type=int, default=48, help='Benchmark general count')
    p.add_argument('--partial', action='store_true', help='Allow diagnostic packages with untranslated entries')
    p.add_argument('--provider', choices=CommercialClient.DEFAULTS, default='openai')
    p.add_argument('--api-base', help='OpenAI-compatible HTTPS base including /v1')
    p.add_argument('--send', action='store_true', help='Explicitly enable paid API on listed packages')
    p.add_argument('--budget', type=float)
    p.add_argument('--prices', nargs=2, type=float, metavar=('INPUT', 'OUTPUT'), help='Per million tokens, same unit as budget')
    p.add_argument('--reuse-drive-tm', dest='reuse_drive_tm', action='store_true', default=None,
                   help='Explicitly reuse historical translations across runs (overrides TSW_CN_REUSE_TM)')
    p.add_argument('--no-reuse-drive-tm', dest='reuse_drive_tm', action='store_false',
                   help='Explicitly disable cross-run reuse (overrides TSW_CN_REUSE_TM)')
    p.add_argument('--max-calls', type=int, default=20)
    args = p.parse_args(argv)
    if args.station_fallback_limit < 0:
        p.error('--station-fallback-limit 不能为负数')

    preset = PRESETS[args.mode]
    if not args.model and args.mode == '4060' and args.gguf != WEIGHTS:
        args.model = args.gguf.stem
    args.model = args.model or preset['model']
    if not args.run_tag:
        tag = args.quant if args.quant != 'Q4_K_M' else 'throughput'
        profile = tag if args.model == 'qwen3.8-27b' else 'balanced' if args.model == 'qwen3-14b' else args.model
        args.run_tag = 'studio-v9-ctx-' + (profile if args.mode == 'l4' else args.mode + '-' + args.model)

    profile_saved: dict = {}
    winner = args.work / 'bench' / 'winner.json'
    if args.action == 'run' and args.mode == '4060' and winner.is_file() and not args.endpoint:
        saved = json.loads(winner.read_text(encoding='utf8'))
        if saved.get('model') == args.model and args.gguf == WEIGHTS:
            profile_saved = saved
    if args.slots is None:
        args.slots = profile_saved.get('slots', preset['slots'])
        if args.mode == 'l4':
            args.slots = {'Q4_K_M': 8, 'Q5_K_M': 6, 'Q5_K_XL': 3}[args.quant] if args.model == 'qwen3.8-27b' else 3
    if args.chars is None:
        args.chars = profile_saved.get('chars', preset['chars'])
    cap = 8 if args.mode == 'l4' and args.model == 'qwen3.8-27b' else 4
    if not 1 <= args.slots <= cap or not 256 <= args.chars <= 4000:
        p.error(f'并发须为 1–{cap}，批次字符上限须为 256–4000')
    if args.endpoint:
        u = urlsplit(args.endpoint)
        if (u.scheme != 'http' or u.hostname not in ('localhost', '127.0.0.1', '::1')
                or u.path not in ('', '/') or u.query or u.fragment or u.username or u.password):
            p.error('--endpoint 仅支持本机 HTTP 服务根地址')
    if args.mode == 'api':
        if args.endpoint or args.action == 'bench':
            p.error('API 不允许 GPU 测速或本机端点')
        if args.action == 'run' and not (args.send and args.pak and args.budget and args.prices and args.model):
            p.error('调用商业 API 必须指定 --send --pak --model --budget --prices')
    elif args.send or args.api_base:
        p.error('仅 API 模式支持 --send 或 --api-base')
    return args


def _build_workflow(args) -> TranslationWorkflow:
    repak_bin = REPAK if REPAK.is_file() else Path(shutil.which('repak') or 'repak')
    review_on = (args.mode == 'l4') and not (args.no_review or args.endpoint)
    cfg = WorkflowConfig(
        work_root=args.work,
        input_zip=args.input or resolve_input_zip(args.work),
        run_tag=args.run_tag,
        repak_bin=repak_bin,
        scope=args.scope,
        pilot_paks=list(args.pak or ()),
        review_enabled=review_on,
        arbiter_enabled=review_on,
        polish_enabled=False,
        allow_partial=bool(args.partial),
        batch_rows=PRESETS[args.mode]['rows'],
        max_batch_chars=args.chars,
        station_fallback_limit=args.station_fallback_limit,
        max_workers=args.slots,
        dossier_enabled=bool(args.web_lookup),
        require_audit_file=False,
        reuse_drive_tm=args.reuse_drive_tm,
    )
    return TranslationWorkflow(cfg)


@contextmanager
def windows_server(args):
    if not args.binary.is_file() or not args.gguf.is_file():
        raise FileNotFoundError('缺少推理程序或模型，请运行 python setup_4060.py 或指定 --binary 和 --gguf')
    free = int(subprocess.check_output(['nvidia-smi', '--query-gpu=memory.free', '--format=csv,noheader,nounits'], text=True).splitlines()[0])
    model_mib = args.gguf.stat().st_size // 1048576
    if free < model_mib + 800:
        raise RuntimeError(f'当前可用显存 {free} MiB，模型约 {model_mib} MiB，建议先关闭占用显存的程序')
    capacity = min(args.slots, 2 if free >= model_mib + 1800 else 1)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    log = args.work / 'server.log'
    for slots in range(capacity, 0, -1):
        cmd = [str(args.binary.resolve()), '-m', str(args.gguf.resolve()), '--alias', args.model,
               '--host', '127.0.0.1', '--port', str(port), '--no-webui', '--jinja', '--reasoning', 'off',
               '--device', 'CUDA0', '--fit', 'off', '-ngl', '999', '-np', str(slots), '-c', str(4096 * slots),
               '-fa', 'on', '-ctk', 'q8_0', '-ctv', 'q8_0', '-b', '512', '-ub', '256']
        with log.open('a', encoding='utf8') as f:
            proc = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            end = time.monotonic() + 180
            while proc.poll() is None and time.monotonic() < end:
                try:
                    ready = requests.get(url + '/health', timeout=2, allow_redirects=False).status_code == 200
                except requests.RequestException:
                    ready = False
                if ready:
                    print('GPU 就绪', args.gguf.name, 'slots', slots, flush=True)
                    yield OpenAICompatClient(url + '/v1', args.model), slots
                    return
                time.sleep(0.5)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    raise RuntimeError(f'本地服务启动失败，请检查 {log}')


@contextmanager
def backend_client(args):
    if args.mode == 'api':
        commercial = CommercialClient(
            args.provider, args.model, base=args.api_base,
            budget=args.budget, prices=args.prices, max_calls=args.max_calls,
        )
        try:
            yield OpenAICompatClient('', args.model, commercial_client=commercial), args.slots
        finally:
            summary = commercial.summary()
            print(summary)
            args.work.mkdir(parents=True, exist_ok=True)
            (args.work / 'api_usage.json').write_text(json.dumps(summary, indent=2), encoding='utf8')
    elif args.endpoint:
        base = args.endpoint.rstrip('/')
        if not base.endswith('/v1'):
            base += '/v1'
        yield OpenAICompatClient(base, args.model), args.slots
    elif args.mode == '4060':
        with windows_server(args) as pair:
            yield pair
    else:
        if os.name != 'posix':
            raise RuntimeError('L4 自动启动请在 Colab 使用项目 Notebook，或连接本机已启动的 --endpoint')
        _tier, prof = detect_gpu_tier('L4')
        mgr = LlamaServerManager(binary=args.binary, cache_dir=args.work / 'cache')
        with mgr.managed(args.model, quant=args.quant, slots=args.slots, ctx_per_slot=prof['ctx_per_slot']) as cli:
            yield cli, mgr.active_slots


def report(wf: TranslationWorkflow) -> dict:
    stats = wf.plan_summary()
    print(json.dumps(stats, ensure_ascii=False))
    return stats


def main(argv=None):
    args = arguments(argv)
    wf = _build_workflow(args)

    if args.action == 'pack':
        if args.pak:
            raise ValueError('打包请使用完整输入并去掉 --pak，避免覆盖完整 PAK')
        res = wf.run_pack(allow_partial=bool(args.partial))
        return res['built_paks']

    stats = report(wf)
    if args.action == 'plan':
        if args.mode == 'api' and args.prices:
            approx = stats['source_bytes'] * (args.prices[0] * 2 + args.prices[1]) / 1e6
            print(f'粗估费用 {approx:.4f}，按源文本字节数估算，实际含提示及重试')
        return stats

    if args.action == 'bench':
        with backend_client(args) as (cli, slots):
            profiles = l4_profiles(slots) if args.mode == 'l4' else [(1, 900), (1, 1350), (2, 1350)]
            if slots == 1 and args.mode == 'l4':
                profiles = [(1, 1200), (1, 1800)]
            bench_dir = args.work / 'bench'
            bench_dir.mkdir(parents=True, exist_ok=True)
            data = (wf.strings, wf.dlc_tables, wf.mod_tables, wf.official_mem, wf.glossary)
            return sweep(
                {'workflow': wf, 'client': cli, 'MODEL': args.model, 'OUTPUT_DIR': args.work},
                data, cli.base_url, args.model, slots, profiles, bench_dir, args.stations, args.general,
            )

    if not stats['stations'] and not stats['individual']:
        print('选定范围没有待译任务。')
        if not wf.cfg.review_enabled:
            return stats

    with backend_client(args) as (cli, _slots):
        wf.main_client = cli
        try:
            if wf.cfg.dossier_enabled:
                wf.prepare_dossiers()
            tr = wf.run_translate()
            if tr['blocked_stations']:
                print('以下站名超过整句回退上限，请修正站名后续跑')
                print(json.dumps(tr['blocked_stations'], ensure_ascii=False))
            if wf.cfg.review_enabled:
                wf.review_client = cli
                wf.run_review(tr['plan'])
            return {'remaining': tr['remaining'], 'confirmed_stubborn': tr['confirmed_stubborn']}
        except BudgetStop as e:
            print(str(e))
            raise SystemExit(3) from None


if __name__ == '__main__':
    main()
