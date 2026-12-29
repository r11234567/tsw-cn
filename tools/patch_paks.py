"""Apply reviewed key-level edits to existing localization PAKs offline."""
import argparse
import csv
from pathlib import Path, PurePosixPath
import subprocess
import tempfile

from tools import locres
from tools.qa_check import REPAK
from tools.text_ops import is_valid_translation


def patch_paks(base, edits, output, *, repak=REPAK):
    names = ('TSW7-ZH-DLC.pak', 'TSW7-ZH-Mods.pak', 'TSW7-ZH-Assets.pak')
    output.mkdir(parents=True)
    plans = {}
    with edits.open(encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            pak = row['file']
            rel = PurePosixPath(row['slot'])
            if pak not in names[:2] or rel.is_absolute() or '..' in rel.parts or '\\' in row['slot'] or rel.suffix != '.locres':
                raise ValueError(f'Invalid patch target: {pak} {rel}')
            key = (pak, rel, row['key'])
            if key in plans or not is_valid_translation(row['source'], row['zh']):
                raise ValueError(f'Duplicate or invalid translation: {key}')
            plans[key] = row
    if not plans:
        raise ValueError('No edits')

    def unpack(pak, dest):
        subprocess.run([str(repak), 'unpack', str(pak), '-o', str(dest), '-q'], check=True)
        return {p.relative_to(dest).as_posix(): p for p in dest.rglob('*') if p.is_file()}

    with tempfile.TemporaryDirectory(dir=output) as tmp:
        work = Path(tmp)
        for name in names:
            original = base / name
            patch = {k: v for k, v in plans.items() if k[0] == name}
            if not original.is_file() and name == names[-1]:
                continue
            dest = work / name
            if not patch:
                dest.write_bytes(original.read_bytes())
                continue
            stage = work / (name + '.src')
            files = unpack(original, stage)
            expected = {}
            for (_, rel, key), row in patch.items():
                rel = rel.as_posix()
                if rel not in expected:
                    expected[rel] = locres.read(files[rel])
                table = expected[rel]
                h = int(row['hash'])
                if table.get(key) != (h, row['old_zh']):
                    raise ValueError(f'Base version mismatch: {name} {rel} {key}')
                table[key] = h, row['zh']
            for rel, table in expected.items():
                locres.save(files[rel], table)
            subprocess.run([str(repak), 'pack', str(stage), str(dest), '--version', 'V11',
                            '--compression', 'Zlib', '-q'], check=True)
            rebuilt = unpack(dest, work / (name + '.check'))
            if rebuilt.keys() != files.keys():
                raise ValueError(f'File list changed: {name}')
            for rel, p in rebuilt.items():
                verified = (locres.read(p) == expected[rel] if rel in expected
                            else p.read_bytes() == files[rel].read_bytes())
                if not verified:
                    raise ValueError(f'Round-trip check failed: {name} {rel}')
            print(f'{name}: {len(patch)} revised keys; all {len(files)} files verified.')
        for name in names:
            staged = work / name
            if staged.exists():
                staged.replace(output / name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--edits', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repak', type=Path, default=REPAK)
    args = parser.parse_args()
    patch_paks(args.base, args.edits, args.output, repak=args.repak)
