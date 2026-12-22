"""Apply the DSH Skydive engine patch to a MiniSkydive folder, or take it back.

    python apply.py            patch %LOCALAPPDATA%\\Programs\\MiniSkydive
    python apply.py --check    only say what state the folder is in
    python apply.py --revert   restore the original files

Works only on the exact MiniSkydive version named below and changes nothing otherwise.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import sys

COMMIT = 'd72e5f66d0000db580ab7c07d94491f832c74a06'
HERE = Path(__file__).resolve().parent
# path: (git blob id before, or None for a new file; git blob id after)
FILES = {
    'src/skydive_agent/actions/windows_executor.py':
        ('db1cfeb3b6dd884ec6b69070a1ce4736631b8efa', '52dbf728df9719cec0b00d5fbb9afe3ed61bc147'),
    'src/skydive_agent/agent/runtime.py':
        ('da25effb8f36551d5830bdd43f54574b6febd8b8', '5538f0f087ebb4ea55062420dd132bff1ae1cab4'),
    'src/skydive_agent/api/server.py':
        ('4380b45d6b2ec37ff9027809ae9856c54efcdf96', '12327c7a7395e243c89934d27dfff177a4f73938'),
    'src/skydive_agent/actions/background_input.py':
        (None, '954b36c375a497262a80346a31c7f809652ecb39'),
    'src/skydive_agent/api/local_guard.py':
        (None, '10c6cfca29d45e094d13e3e309417a3bb5525ef8'),
}


def blob(data): return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def read(path): return path.read_bytes().replace(b'\r\n', b'\n') if path.exists() else None


def patched(name, data):
    """The file after its part of the patch. Every context line has to match."""
    text = (HERE / 'miniskydive-d72e5f66.patch').read_bytes().replace(b'\r\n', b'\n').decode('utf-8')
    part = re.search(r'^\+\+\+ b/' + re.escape(name) + r'\n(.*?)(?=^--- a/|\Z)', text, re.S | re.M)[1]
    lines, out, at = data.decode('utf-8').splitlines(True), [], 0
    for line in part.splitlines(True):
        head = re.match(r'@@ -(\d+)', line)
        if head:
            start = int(head[1]) - 1
            out += lines[at:start]
            at = start
        elif line[0] == '+':
            out.append(line[1:])
        else:
            if lines[at] != line[1:]:
                raise SystemExit(f'{name} does not match the patch at line {at + 1}; nothing was changed')
            if line[0] == ' ':
                out.append(lines[at])
            at += 1
    return ''.join(out + lines[at:]).encode('utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, default=Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs' / 'MiniSkydive')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--revert', action='store_true')
    args = parser.parse_args()
    if not (args.root / 'src' / 'skydive_agent').is_dir():
        sys.exit(f'MiniSkydive was not found in {args.root}; pass --root')
    now = {name: read(args.root / name) for name in FILES}
    is_new = {name: data is not None and blob(data) == FILES[name][1] for name, data in now.items()}
    is_old = {name: data is None if FILES[name][0] is None else data is not None and blob(data) == FILES[name][0] for name, data in now.items()}
    state = 'patched' if all(is_new.values()) else 'original' if all(is_old.values()) else 'other'
    print(f'{args.root}: {state}')
    if state == 'other':
        for name in FILES:
            if not is_new[name] and not is_old[name]:
                print('  unexpected version:', name)
        sys.exit(f'This patch needs MiniSkydive {COMMIT[:8]}. Nothing was changed.')
    if args.check:
        return
    if args.revert:
        if state == 'original':
            return
        backups = {name: args.root / (name + '.orig') for name, (before, _) in FILES.items() if before}
        for name, backup in backups.items():
            if read(backup) is None or blob(read(backup)) != FILES[name][0]:
                sys.exit(f'The backup {backup} is missing or changed. Nothing was changed.')
        for name, (before, _) in FILES.items():
            if before:
                (args.root / name).write_bytes(backups[name].read_bytes())
                backups[name].unlink()
            else:
                (args.root / name).unlink()
        return print('restored the original files')
    if state == 'patched':
        return
    result = {name: patched(name, now[name]) if before else read(HERE / 'files' / name) for name, (before, _) in FILES.items()}
    for name, data in result.items():
        if blob(data) != FILES[name][1]:
            sys.exit(f'Unexpected result for {name}. Nothing was changed.')
    for name, data in result.items():
        if FILES[name][0]:
            (args.root / (name + '.orig')).write_bytes(now[name])
        (args.root / name).write_bytes(data)
    print('patched; the original files are kept next to them as *.orig')


if __name__ == '__main__':
    main()
