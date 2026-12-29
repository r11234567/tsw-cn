"""Compare selected historical reports against cached game assets and two local DLC PAKs."""
import argparse
import struct
from collections import defaultdict
from pathlib import Path

from extract_pack import discover_steam_tsw7, is_translatable, list_pak, unpack_selected
from tools.filter_official import dump_csv
from tools.locres import asset_text, fstring, native_hash, read
from tools.qa_check import unpack_locres_map
from tools.text_ops import HAN
from verify_v4 import OUTPUT, PREFIX, check, original, rows


def speedboard_keys(dlc, out):
    pak = 'TSW2PaddingtonReading'
    file = dlc/(PREFIX+pak+'.pak')
    keys = {r['key'] for r in rows(out/'TSW7-V4-Input.reports'/'fix_keys.csv')
            if r['source']=='MU' and r['state']=='apply' and r['pak']==pak}
    paths = [p for p in list_pak(file,{}) if '/PaddingtonReading/Content/Map/Tiles/TS_' in p
             and p.endswith('.uexp')]
    root = unpack_selected(file,'DLC',paths)
    matches = [(p,k) for p in paths for k,s in asset_text((root/p).read_bytes()) if k in keys and s=='MU']
    unpack_selected(file,'DLC',[str(Path(p).with_suffix('.umap').as_posix()) for p,k in matches])
    evidence = []
    for p,k in sorted(set(matches)):
        # Cooked UE4 map version in the current installation. Check FName indices
        # of the nested text property and parent struct, not just a filename match.
        header = (root/p).with_suffix('.umap').read_bytes()
        check(struct.unpack_from('<Ii',header) == (0x9e2a83c1,-7), '地图文件版本已变化')
        _, pos = fstring(header,28+20*struct.unpack_from('<i',header,20)[0])
        count, offset = struct.unpack_from('<ii',header,pos+4)
        names = []
        for _ in range(count):
            value, end = fstring(header,offset)
            names.append(value)
            offset = end+4
        data = (root/p).read_bytes()
        at = data.index(k.split('/')[-1].encode('ascii'))
        parent = 'S_PRSpeedManualText_01'
        start = data.rfind(struct.pack('<ii', names.index(parent), 0),0,at)
        check(start >= 16 and names[struct.unpack_from('<I',data,start-16)[0]] == 'StructProperty'
              and start+25 <= at < start+25+struct.unpack_from('<I', data, start-8)[0], k)
        field, kind = [names[struct.unpack_from('<I',data,at-n)[0]] for n in (39,31)]
        evidence.append([k,p,parent,field,kind])
    dump_csv(out/'speedboards.csv',['key','tile','struct','field','type'],evidence)
    check({r[0] for r in evidence} == keys and all(
        r[2]=='S_PRSpeedManualText_01' and r[3].startswith('Custom_Text_') and r[4]=='TextProperty'
        for r in evidence), 'MU 字段不匹配，请复核 speedboards.csv')
    print('MU',len(keys),'tiles',len({r[1] for r in evidence}))


def index(tables):
    values = defaultdict(set)
    for entries in tables.values():
        for key,(h,zh) in entries.items():
            values[key,h].add(zh)
    return values


def selected(pak, file):
    name = file.stem
    if pak == 'BRClass805':
        if name.startswith(('AABS_AWC_Evero_FawxTT','GJR-2025-Timetable')) and 'DataTrack' not in name:
            return name, lambda s: True
    elif pak.startswith('WCML') and name=='WCMLTTReduced':
        return name, lambda s: True
    elif pak=='BRClass90Freight' and name=='RVM_ATS_Class90F':
        return name, lambda s: 'clipboard' in s.casefold()
    elif pak=='RivieraLine':
        if name=='Riviera_RouteDefinition':
            return name, lambda s: s.startswith('Riviera Line') or s in ('Exeter St Davids','Plymouth')
        if name in ('Riviera_Gen8_Timetable_TT','Riviera_Timetable_TT'):
            return name, lambda s:'farewell' in s.casefold()
    elif pak in ('BR145Expert','ECWClass171','GWRHSTFarewellRailtour','LiberecStaraPaka'):
        if pak=='ECWClass171' and 'RailFans' in file.parts:
            return 'RailFans', lambda s:s=='O/W Peak'
        for group in ('Training','Tutorial','Tutorials','Scenarios','Journey'):
            if group in file.parts and 'DataTrack' not in file.as_posix():
                return group, is_translatable
    return '', None


def compare(dlc, out, old_pak):
    old = index(unpack_locres_map(old_pak))
    new = index(unpack_locres_map(out/'regression'/'TSW7-ZH-DLC.pak'))
    stats, details = [], []
    for pak in ('WCMLTrentValleyCreweMiltonKeynes_2','BRClass805','BRClass90Freight','ECWClass171',
                'BR145Expert','GWRHSTFarewellRailtour','LiberecStaraPaka','RivieraLine'):
        root = original(pak,dlc)
        zh = index({p:read(p) for p in root.rglob('zh/*.locres')})
        groups = defaultdict(dict)
        for f in sorted(root.rglob('*.uexp')):
            group, accept = selected(pak,f)
            if group:
                for key,s in asset_text(f.read_bytes()):
                    if accept(s):
                        groups[group][key,native_hash(s)] = (s,f.relative_to(root).as_posix())
        for group,items in groups.items():
            counts = [0]*5
            for ident,(s,file) in items.items():
                results = [v.get(ident,set()) for v in (old,new,zh)]
                a,b,c = results
                flags = [bool(a),bool(b),bool(b and not a),any(HAN.search(t) for t in b),any(HAN.search(t) for t in c)]
                counts = [n+flag for n,flag in zip(counts,flags)]
                details.append([pak,group,file,*ident,s,*[' | '.join(sorted(v)) for v in results]])
            stats.append([pak,group,len(items),*counts])
    dump_csv(out/'history_keys.csv','pak group asset key hash source old_pak new_pak stock'.split(), details)
    dump_csv(out/'history.csv','pak group asset_keys old_present new_present new_only new_han stock_han'.split(), stats)
    for r in stats:
        print(*r)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dlc-dir',type=Path,default=discover_steam_tsw7()[0])
    parser.add_argument('--out',type=Path,default=OUTPUT/'v4')
    parser.add_argument('--old-pak',type=Path,default=OUTPUT/'local_paks'/'TSW7-ZH-DLC.pak')
    args = parser.parse_args()
    compare(args.dlc_dir,args.out,args.old_pak)
    speedboard_keys(args.dlc_dir,args.out)
