"""One translation pipeline, three execution modes. Default action is an offline plan."""
import argparse
import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

import requests
from tqdm import tqdm

import audit_repair
from benchmark import sweep, l4_profiles
from reference_pass import prepare_references
from commercial_api import BudgetStop, CommercialClient
from setup_4060 import BINARY, WEIGHTS

ROOT = Path(__file__).resolve().parent
PRESETS = {
    'l4': dict(slots=6, rows=12, stations=24, chars=1800, model='qwen3.8-27b'),
    '4060': dict(slots=2, rows=8, stations=14, chars=1350, model='qwen3-4b'),
    'api': dict(slots=2, rows=16, stations=24, chars=2400, model=''),
}


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',nargs='?',choices=('plan','bench','run','pack'),default='plan')
    p.add_argument('--mode',choices=PRESETS,default='4060')
    p.add_argument('--input',type=Path,default=ROOT/'output/v8/TSW7-V8-Input.zip')
    p.add_argument('--work',type=Path,default=ROOT/'output/v8/work')
    p.add_argument('--pak',action='append',help='Exact DLC or Mod name, repeatable')
    p.add_argument('--scope',choices=('all','dlc','mods'),default='all')
    p.add_argument('--run-tag')
    p.add_argument('--quant',choices=['Q4_K_M','Q5_K_M','Q5_K_XL'],default='Q5_K_M')
    p.add_argument('--web-lookup',action='store_true',help='Look up fixed railway terms in the preflight report')
    p.add_argument('--no-review',action='store_true',help='Skip automatic Gemma review on managed L4 runs')
    p.add_argument('--slots',type=int)
    p.add_argument('--chars',type=int)
    p.add_argument('--model')
    p.add_argument('--endpoint',help='Already running loopback llama-server base URL, no /v1')
    p.add_argument('--binary',type=Path,default=BINARY)
    p.add_argument('--gguf',type=Path,default=WEIGHTS)
    p.add_argument('--stations',type=int,default=96,help='Benchmark station count')
    p.add_argument('--general',type=int,default=48,help='Benchmark general count')
    p.add_argument('--partial',action='store_true',help='Allow diagnostic packages with untranslated entries')
    p.add_argument('--provider',choices=CommercialClient.DEFAULTS,default='openai')
    p.add_argument('--api-base',help='OpenAI-compatible HTTPS base including /v1')
    p.add_argument('--send',action='store_true',help='Explicitly enable paid API on listed packages')
    p.add_argument('--budget',type=float)
    p.add_argument('--prices',nargs=2,type=float,metavar=('INPUT','OUTPUT'),help='Per million tokens, same unit as budget')
    p.add_argument('--max-calls',type=int,default=20)
    p.add_argument('--v10-workflow',action='store_true',help='Use modular tswloc.workflow pipeline instead of legacy colab_runtime')
    args = p.parse_args(argv)
    preset = PRESETS[args.mode]
    if not args.model and args.mode=='4060' and args.gguf!=WEIGHTS:
        args.model = args.gguf.stem
    args.model = args.model or preset['model']
    if not args.run_tag:
        tag = args.quant if args.quant != 'Q4_K_M' else 'throughput'
        profile = tag if args.model == 'qwen3.8-27b' else 'balanced' if args.model == 'qwen3-14b' else args.model
        args.run_tag = 'studio-v9-ctx-' + (profile if args.mode == 'l4' else args.mode + '-' + args.model)
    profile = {}
    winner = args.work/'bench'/'winner.json'
    if args.action=='run' and args.mode=='4060' and winner.is_file() and not args.endpoint:
        saved = json.loads(winner.read_text(encoding='utf8'))
        if saved.get('model')==args.model and args.gguf==WEIGHTS:
            profile = saved
    if args.slots is None:
        args.slots = profile.get('slots',preset['slots'])
        if args.mode=='l4':
            args.slots = {'Q4_K_M':8,'Q5_K_M':6,'Q5_K_XL':3}[args.quant] if args.model=='qwen3.8-27b' else 3
    if args.chars is None:
        args.chars = profile.get('chars',preset['chars'])
    cap = 8 if args.mode=='l4' and args.model=='qwen3.8-27b' else 4
    if not 1<=args.slots<=cap or not 256<=args.chars<=4000:
        p.error(f'并发须为 1–{cap}，批次字符上限须为 256–4000')
    if args.endpoint:
        u = urlsplit(args.endpoint)
        if (u.scheme!='http' or u.hostname not in ('localhost','127.0.0.1','::1')
                or u.path not in ('','/') or u.query or u.fragment or u.username or u.password):
            p.error('--endpoint 仅支持本机 HTTP 服务根地址')
    if args.mode=='api':
        if args.endpoint or args.action=='bench':
            p.error('API 不允许 GPU 测速或本机端点')
        if args.action=='run' and not (args.send and args.pak and args.budget and args.prices and args.model):
            p.error('调用商业 API 必须指定 --send --pak --model --budget --prices')
    elif args.send or args.api_base:
        p.error('仅 API 模式支持 --send 或 --api-base')
    return args


def load(args):
    ns = audit_repair._load_colab_namespace(args.work,args.input.name,args.run_tag,
                                             scope=args.scope,reuse_drive_tm=False)
    with ZipFile(args.input) as z:
        def read(name):
            return json.loads(z.read(name+'.json'))
        meta = read('meta')
        if not meta.get('reference_v4'):
            raise ValueError('请先重新提取 V4 或更高版本输入')
        ns.update(META=meta, BASELINE=read('baseline') if 'baseline.json' in z.namelist() else [],
                  ZIP_DICTIONARIES=read('dictionaries'),
                  ZIP_CURATED_OVERRIDES=read('curated_overrides'),
                  SEPARATE_ASSETS=meta.get('binary_mode')=='separate',
                  DLC_BINARY_PATCHES={p[15:]:z.read(p) for p in z.namelist() if p.startswith('binary_patches/')})
        strings,dlc,mods,mem,glossary = [read(n) for n in ('strings','dlc_tables','mod_tables','official_memory','glossary')]
    preset = PRESETS[args.mode]
    if args.mode=='l4':
        ns.update(AI_REVIEW_REASONING_EFFORT='off', USE_GERMAN_REF='auto',L4_QUANT=args.quant,
                  AI_REVIEW_ENABLED=not (args.no_review or args.endpoint), AI_REVIEW_MODEL='gemma4-31b',
                  AI_REVIEW_SCOPE='risky', GEMMA_FAST_REVIEW=True, GEMMA_REVIEW_SLOTS=min(6, args.slots))
    ns.update(MODEL=args.model,PARALLEL_SLOTS=args.slots,MAX_BATCH_CHARS=args.chars,COMPACT_LOCAL=args.mode=='4060',
              STATION_BATCH_ROWS=preset['stations'],BATCH_ROWS=preset['rows'],MAX_RETRY_DEPTH=3)
    dlc_names = {t['pak'] for t in dlc.values()} if args.scope!='mods' else set()
    mod_names = set(mods.get('mods',{})) if args.scope!='dlc' else set()
    allowed = set(args.pak or dlc_names | mod_names)
    missing = allowed-(dlc_names|mod_names)
    if missing:
        raise ValueError(f'不在本次输入与范围中的包 {sorted(missing)}')
    if args.pak or args.scope!='all':
        dlc = {p:t for p,t in dlc.items() if t['pak'] in allowed & dlc_names}
        mods['mods'] = {p:t for p,t in mods.get('mods',{}).items() if p in allowed & mod_names}
        from export_pending import _collect_pak_sids
        a,b = _collect_pak_sids(dlc,mods,strings)
        by_sid = {}
        for scope, mapping in [('dlc',a),('mod',b)]:
            for name, ids in mapping.items():
                for sid in ids:
                    item = by_sid.setdefault(sid,dict(strings[sid],paks=[],scopes=[]))
                    item['paks'].append(name)
                    if scope not in item['scopes']:
                        item['scopes'].append(scope)
        ns['PACKAGE_ONLY_SOURCES'] = {strings[sid]['s'] for sid in by_sid if len(strings[sid]['paks'])>1}
        strings = by_sid
        ns['DLC_BINARY_PATCHES'] = {p:v for p,v in ns['DLC_BINARY_PATCHES'].items()
                                    if meta.get('binary_sources',{}).get(p,{}).get('pak') in allowed & dlc_names}
    return ns,(strings,dlc,mods,mem,glossary)


@contextmanager
def windows_server(args):
    if not args.binary.is_file() or not args.gguf.is_file():
        raise FileNotFoundError('缺少推理程序或模型，请运行 python setup_4060.py 或指定 --binary 和 --gguf')
    free = int(subprocess.check_output(['nvidia-smi','--query-gpu=memory.free','--format=csv,noheader,nounits'],text=True).splitlines()[0])
    model_mib = args.gguf.stat().st_size//1048576
    if free < model_mib+800:
        raise RuntimeError(f'当前可用显存 {free} MiB，模型约 {model_mib} MiB，建议先关闭占用显存的程序')
    capacity = min(args.slots,2 if free>=model_mib+1800 else 1)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    log = args.work/'server.log'
    for slots in range(capacity,0,-1):
        cmd = [str(args.binary.resolve()),'-m',str(args.gguf.resolve()),'--alias',args.model,
               '--host','127.0.0.1','--port',str(port),'--no-webui','--jinja','--reasoning','off',
               '--device','CUDA0','--fit','off','-ngl','999','-np',str(slots),'-c',str(4096*slots),
               '-fa','on','-ctk','q8_0','-ctv','q8_0','-b','512','-ub','256']
        with log.open('a',encoding='utf8') as f:
            proc = subprocess.Popen(cmd,stdout=f,stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            end = time.monotonic()+180
            while proc.poll() is None and time.monotonic()<end:
                try:
                    ready = requests.get(url+'/health',timeout=2,allow_redirects=False).status_code==200
                except requests.RequestException:
                    ready = False
                if ready:
                    print('GPU 就绪', args.gguf.name, 'slots',slots,flush=True)
                    yield url,args.model,slots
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
def backend(args,ns):
    if args.mode=='api':
        client = CommercialClient(args.provider,args.model,base=args.api_base,budget=args.budget,
                                  prices=args.prices,max_calls=args.max_calls)
        ns['API_CLIENT'] = client
        try:
            yield '',args.model,args.slots
        finally:
            print(client.summary())
            (args.work/'api_usage.json').write_text(json.dumps(client.summary(),indent=2),encoding='utf8')
    elif args.endpoint:
        yield args.endpoint.rstrip('/'),args.model,args.slots
    elif args.mode=='4060':
        with windows_server(args) as server:
            yield server
    else:
        if os.name!='posix':
            raise RuntimeError('L4 自动启动请在 Colab 使用项目 Notebook，或连接本机已启动的 --endpoint')
        import build_notebook
        code = build_notebook.load_sections(ROOT/'colab_runtime.py')['backend']
        try:
            exec(code,ns)
            yield ns['base_url'],ns.get('chosen'),ns.get('active_slots')
        finally:
            if 'stop_server' in ns:
                ns['stop_server']()


def report(ns,data,plan=None):
    plan = plan or ns['compute_work_plan'](*data)
    queue = plan['individual_queue']
    ids = [plan['item_meta'][wid][0] for wid in queue]
    source_bytes = sum(len(data[0][sid]['s'].encode()) for sid in ids)
    source_bytes += sum(len(plan['station_texts'][k].encode()) for k in plan['station_queue'])
    result = dict(unique=len(data[0]),stations=len(plan['station_queue']),individual=len(ids),
                  source_bytes=source_bytes, layers=dict(plan['layer_counts']))
    print(json.dumps(result,ensure_ascii=False))
    return result


def main(argv=None):
    args = arguments(argv)
    if args.v10_workflow and args.action == 'run':
        from tswloc.llm_client import OpenAICompatClient
        from tswloc.workflow import WorkflowConfig, run_pipeline
        if not args.endpoint:
            raise ValueError('--v10-workflow requires --endpoint pointing to a running OpenAI-compatible server')
        cfg = WorkflowConfig(
            work_root=args.work,
            input_zip=args.input,
            run_tag=args.run_tag,
            repak_bin=audit_repair.REPAK,
            scope=args.scope,
            pilot_paks=list(args.pak or ()),
            review_enabled=not args.no_review,
            allow_partial=args.partial,
        )
        client = OpenAICompatClient(args.endpoint, args.model)
        return run_pipeline(cfg, main_client=client)
    ns,data = load(args)
    if args.action=='pack':
        if args.pak:
            raise ValueError('打包请使用完整输入并去掉 --pak，避免覆盖完整 PAK')
        return ns['pack_outputs'](*data,bundle_mode=ns['META']['bundle_mode'],scope=args.scope,
                 active_mod_paks=ns['META'].get('active_mod_paks'),allow_partial=args.partial,
                 repak_bin=audit_repair.REPAK if audit_repair.REPAK.exists() else ns['ensure_repak']())
    preflight = prepare_references(ns,data,online=args.web_lookup) if args.mode=='l4' or args.web_lookup else None
    stats = report(ns,data,preflight)
    del preflight
    if args.action=='run' and not stats['stations'] and not stats['individual']:
        print('选定范围没有待译任务。')
        if not (args.mode=='l4' and ns['AI_REVIEW_ENABLED']):
            return stats
        ns['REVIEW_ONLY']=True
    if args.action=='plan':
        if args.mode=='api' and args.prices:
            approx = stats['source_bytes']*(args.prices[0]*2+args.prices[1])/1e6
            print(f'粗估费用 {approx:.4f}，按源文本字节数估算，实际含提示及重试')
        return stats
    with backend(args,ns) as (url,model,slots):
        if args.action=='bench':
            profiles = (l4_profiles(slots) if args.mode=='l4' else
                        [(1,900),(1,1350),(2,1350)])
            if slots==1 and args.mode=='l4':
                profiles = [(1,1200),(1,1800)]
            return sweep(ns,data,url,model,slots,profiles,args.work/'bench',args.stations,args.general)
        try:
            if ns.get('REVIEW_ONLY'):
                return ns['run_secondary_review'](data,tqdm)
            plan = ns['execute_translation_plan'](*data,endpoint_url=url,model_name=model,
                         req_headers={},active_slots=slots,tqdm_cls=tqdm)
            print('剩余端点',len(plan['station_queue']),'独立任务',len(plan['individual_queue']))
            if args.mode=='l4' and ns['AI_REVIEW_ENABLED']:
                ns['run_secondary_review'](data,tqdm)
        except BudgetStop as e:
            print(str(e))
            raise SystemExit(3) from None
        finally:
            ns['flush_jsonl_tm']()


if __name__ == '__main__':
    main()
