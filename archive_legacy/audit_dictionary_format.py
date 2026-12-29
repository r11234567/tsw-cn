"""Read the TSW dictionary files from a committed Git snapshot. No network or edits."""
import argparse
import bisect
import csv
import io
import json
import re
import subprocess
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
ROUTES = 'dictionaries/routes.json'
RAIL = 'dictionaries/rail_terms.tsv'
REQUIRED = {'curated_overrides.json', 'glossary.csv', 'dictionaries/L1_global.json', RAIL, ROUTES}
DOMAINS = {'station', 'brake', 'traction', 'operation', 'cab'}
TOKEN = re.compile(r'\{[^{}\r\n]+\}|</?[a-zA-Z][^<>]*>|</>|%%|(?<!\d)%(?:\d+\$)?[-+#0 ]*\d*(?:\.\d+)?[sdifux](?![A-Za-z])|\\[nrt]')


def snapshot(repo, ref):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), '-c',
                                        'safe.directory=' + repo.as_posix(), *args])
    sha = git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').decode().strip()
    paths = git('ls-tree', '-rz', '--name-only', sha, '--', 'dictionaries',
                'glossary.csv', 'curated_overrides.json').decode().split('\0')
    selected = sorted(f for f in paths if f in REQUIRED or
                      re.fullmatch(r'dictionaries/(?:L2_region|L3_dlc)/[^/]+\.json', f))
    return sha, {f: git('cat-file', 'blob', sha + ':' + f) for f in selected}


class Pairs(list):
    """Keep repeated keys and their order, including in nested objects."""


def json_rows(text):
    obj = json.loads(text, object_pairs_hook=Pairs)
    if not isinstance(obj, Pairs):
        raise ValueError('JSON 顶层应为对象')
    # JSON has been validated. Match all quoted strings, including values, so
    # a colon in a quoted value cannot be mistaken for the next key.
    tokens = re.finditer(r'"(?:\\.|[^"\\])*"\s*:?', text)
    offsets = iter(m.start() for m in tokens if m[0].endswith(':'))
    newlines = [m.start() for m in re.finditer('\n', text)]

    def walk(node, parents=()):
        for key, value in node:
            line = 1 + bisect.bisect_left(newlines, next(offsets))
            path = parents + (key,)
            yield path, value, line
            if isinstance(value, Pairs):
                yield from walk(value, path)
            elif isinstance(value, list):
                # Consume object keys in invalid arrays without losing later line numbers.
                def consume(seq):
                    for part in seq:
                        if isinstance(part, Pairs):
                            list(walk(part))
                        elif isinstance(part, list):
                            consume(part)
                consume(value)
    yield from walk(obj)


def norm(s):
    return ' '.join(unicodedata.normalize('NFC', s).casefold().split())


def visible(s):
    return ''.join(f'\\u{ord(c):04X}' if unicodedata.category(c) in {'Cc','Cf','Cs'}
                   or (c.isspace() and c != ' ') else c for c in s)


def bad_pairs(s):
    pairs = dict(zip('（([【「『“《', '）)]】」』”》'))
    stack = []
    for ch in s:
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in pairs.values() and (not stack or stack.pop() != ch):
            return True
    return bool(stack)


@dataclass(frozen=True)
class Row:
    file: str
    line: int
    en: str
    zh: str
    domain: str = ''


class Scan:
    def __init__(self):
        self.terms = []
        self.issues = []
        self.seen = {}
        self.stations = {}
        self.routes = 0

    def flag(self, level, row, kind, note, other=None):
        self.issues.append((level, kind, row, other, note))

    def check(self, row, translation=True):
        en, zh = row.en, row.zh
        for label, s in [('键', en), ('值', zh)]:
            if not s.strip():
                self.flag('错误', row, label+'为空', '补齐非空字符串')
            if s != s.strip():
                self.flag('格式', row, label+'首尾空格', '核对去除首尾空格后的键是否已存在')
            if s != visible(s):
                self.flag('格式', row, label+'含特殊空白或控制字符', '已转义显示，核对后保留必要换行')
            if '�' in s:
                self.flag('错误', row, '疑似编码损坏', '出现替代字符 U+FFFD，请从原文恢复')
            if '  ' in s:
                self.flag('格式', row, label+'连续空格', '核对原文是否需要保留空格')
            if not unicodedata.is_normalized('NFC', s):
                self.flag('复核', row, label+'非 NFC', '先核对游戏原始键，再决定是否规范化')
        if not translation:
            return
        self.terms.append(row)
        if Counter(TOKEN.findall(en)) != Counter(TOKEN.findall(zh)):
            self.flag('错误', row, '变量或标签不一致', '核对占位符、转义与标签的名称和次数')
        elif TOKEN.findall(en) != TOKEN.findall(zh):
            self.flag('复核', row, '变量或标签顺序变化', '检查游戏格式要求')
        if bad_pairs(zh):
            self.flag('格式', row, '中文括号或引号不配对', '核对括号类型、顺序和数量')
        if re.search(r'[\u3400-\u9fff] +[-–] +[\u3400-\u9fff]', zh):
            self.flag('格式', row, '中文标题连接号', '如为标题连接符，可统一为 '+re.sub(' +[-–] +','—',zh))
        if re.search(r'\([^()]*[\u3400-\u9fff][^()]*\)',zh):
            self.flag('格式', row, '中文注释使用半角括号', '对照同组词条，核实是否需要全角括号')
        if row.file.startswith('dictionaries/L3_dlc/') and re.match(
                r'(?i)^(walk|drive|go|press|wait|proceed|move|follow|return)\s+',en):
            self.flag('复核', row, '疑似指令整句', '确认是否应当作为整句覆盖，避免当作地名复用')

    def unique(self, key, row):
        old = self.seen.get((row.file, key))
        if old:
            self.flag('错误', row, '重复键异值' if row.zh != old.zh else '重复键同值',
                      '后项会覆盖前项或触发加载失败，请核定后仅保留一条', old)
        self.seen[row.file, key] = row

    def parse_json(self, file, text):
        for path, val, line in json_rows(text):
            is_obj = isinstance(val, Pairs)
            name = ' / '.join(path) if file == ROUTES else path[-1]
            row = Row(file, line, name, val if isinstance(val,str) else ('{…}' if is_obj else repr(val)))
            self.unique(tuple(s.strip() for s in path), row)
            if file == ROUTES:
                if len(path) == 1 or (path[0]=='profiles' and len(path)==2):
                    if not is_obj:
                        self.flag('错误', row, '配置结构错误', '该字段需要对象')
                    continue
                self.routes += 1
                if any(not k.strip() for k in path):
                    self.flag('错误', row, '配置键为空', '补齐路径中的空键')
            elif len(path) != 1:
                continue
            if not isinstance(val,str):
                self.flag('错误', row, '词条值类型错误', '值应为字符串')
                continue
            self.check(row, file != ROUTES)
            if file == ROUTES and len(path)==2 and path[0]=='stations':
                self.stations[path[1]] = val

    def parse_csv(self, file, text):
        rail = file == RAIL
        reader = csv.reader(io.StringIO(text, newline=''), delimiter='\t' if rail else ',', strict=True)
        try:
            if rail and next(reader, None) != ['domain','en','zh']:
                self.flag('错误',Row(file,1,'',''),'表头错误','需要 domain、en、zh 三列，以制表符分隔')
            while True:
                start = reader.line_num + 1
                parts = next(reader, None)
                if parts is None:
                    break
                if not parts:
                    continue
                if len(parts) != (3 if rail else 2):
                    self.flag('错误',Row(file,start,str(parts),''),'列数错误','检查引号和分隔符')
                    continue
                row = Row(file, start, *parts[-2:], parts[0] if rail else '')
                if rail and row.domain not in DOMAINS:
                    self.flag('错误',row,'未知术语类别',repr(row.domain))
                self.unique(row.en.strip().casefold() if rail else row.en.strip(), row)
                self.check(row)
        except csv.Error as err:
            self.flag('错误',Row(file,reader.line_num,'',''),'CSV/TSV 语法错误',str(err))

    def run(self, files):
        for f in sorted(REQUIRED - files.keys()):
            self.flag('错误',Row(f,0,'',''),'文件缺失','请检查提交和文件路径')
        for file, raw in sorted(files.items()):
            try:
                if not raw.strip():
                    raise ValueError('空文件')
                if file.endswith('.json') and raw.startswith(b'\xef\xbb\xbf'):
                    self.flag('错误', Row(file,1,'',''),'JSON 带 BOM','工程按 UTF-8 读取，请去掉 BOM')
                text = raw.decode('utf-8-sig')
                if file.endswith('.json'):
                    self.parse_json(file, text)
                else:
                    self.parse_csv(file, text)
            except (ValueError, UnicodeError) as err:
                self.flag('错误', Row(file,getattr(err,'lineno',0),'',''),'读取失败',str(err))
        if sum(r.file==RAIL for r in self.terms)>180:
            self.flag('错误',Row(RAIL,1,'',''),'术语表超限','rail_terms.py 当前限制为 180 条')
        groups = defaultdict(list)
        for row in self.terms:
            if row.domain=='station' and row.en.strip() not in self.stations:
                self.flag('复核',row,'站名缺区域','请核对 routes.json 的 stations')
            groups[norm(row.en)].append(row)
        for group in groups.values():
            for i,row in enumerate(group):
                prev = group[:i]
                alias = next((x for x in prev if row.file==x.file and
                              row.en.strip()!=x.en.strip()),None)
                if alias and row.file != RAIL:
                    if row.zh != alias.zh:
                        self.flag('复核',row,'规范化后同键异译','大小写、空格或 Unicode 形式不同',alias)
                    else:
                        self.flag('别名',row,'同文件同译变体','可能是游戏原键的大小写变体，请勿批量合并',alias)
                clash = next((x for x in prev if x.file != row.file and x.zh != row.zh),None)
                if clash:
                    self.flag('复核',row,'跨文件同词异译','可能有区域或 DLC 差异，不能凭此判错',clash)
        return self


def report(scan, files, sha, out):
    out.mkdir(parents=True,exist_ok=True)
    counts = Counter(x[0] for x in scan.issues)
    sizes = Counter(r.file for r in scan.terms)
    def save(name, header, rows):
        with (out/name).open('w',encoding='utf-8-sig',newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)
    def record(issue):
        level,kind,r,other,note = issue
        loc = f'{other.file}#{other.line}' if other else ''
        return [level,kind,r.file,r.line,visible(r.en),visible(r.zh),loc,
                visible(other.en) if other else '',visible(other.zh) if other else '',note,
                f'https://github.com/r11234567/tsw-cn/blob/{sha}/{r.file}#L{r.line}' if r.line else '']
    for name,levels in [('01_先处理.csv',('错误','格式')),('02_人工复核.csv',('复核',)),
                        ('03_大小写等变体.csv',('别名',))]:
        save(name,['级别','检查项','文件','行','原文或配置键','当前值','对照位置','对照键','对照值','建议','GitHub 定位'],
             [record(x) for level in levels for x in scan.issues if x[0]==level])
    save('04_文件清单.csv',['文件','词条行数','配置叶字段','错误','格式','复核','别名'],
         [[f,sizes[f],scan.routes if f==ROUTES else 0]+
          [sum(a==lv and r.file==f for a,k,r,_,_ in scan.issues) for lv in ('错误','格式','复核','别名')]
          for f in sorted(files)])
    lines = ['# TSW7 词典格式扫描','',f'检查 [GitHub 快照 {sha[:8]}](https://github.com/r11234567/tsw-cn/tree/{sha})。',
             f'共读取 {len(files)} 个文件，{len(scan.terms)} 行词条（含重复），另有 {scan.routes} 个线路配置叶字段。',
             '',f'错误 {counts["错误"]} 项，格式提示 {counts["格式"]} 项，人工复核 {counts["复核"]} 项，别名提示 {counts["别名"]} 项。',
             '', '## 优先检查','']
    for lv in ('错误','格式','复核'):
        for level,kind,r,other,note in scan.issues:
            if lv!=level:
                continue
            loc = f'[{r.file} 第 {r.line} 行](https://github.com/r11234567/tsw-cn/blob/{sha}/{r.file}#L{r.line})'
            detail = f'，对照 {other.file} 第 {other.line} 行「{visible(other.zh)}」' if other else ''
            lines.append(f'- **{kind}**　{loc}　{visible(r.en)} → {visible(r.zh)}{detail}。{note}。')
    lines += ['', '## 判读方法','',
              '01 表优先处理错误，再看排版提示。02 表是不同作用域的译法差异或疑似分类问题。03 表的同译变体可能用于精确匹配游戏原键，请保留有用途的变体。04 表给出逐文件计数。',
              '仅读取提交中的 L1、L2、L3、rail_terms.tsv、glossary.csv、curated_overrides.json 和 routes.json。glossary.csv 无表头。routes.json 只核对配置结构和站名映射。原始行号以 GitHub 快照为准。',
              '本次只做规则检查，不做译文正确性裁决。未修改词典。']
    (out/'00_结果摘要.md').write_text('\n'.join(lines)+'\n',encoding='utf-8-sig')
    print('\n'.join(lines[:6]))
    print(out.resolve())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ref', default='origin/main', help='local Git ref or commit SHA')
    parser.add_argument('--out',type=Path,default=BASE/'output'/'dictionary_format')
    args = parser.parse_args()
    sha, files = snapshot(BASE,args.ref)
    scan = Scan().run(files)
    report(scan,files,sha,args.out)
    return int(any(s[0]=='错误' for s in scan.issues))


if __name__ == '__main__':
    raise SystemExit(main())
