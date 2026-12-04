#!/usr/bin/env python3
"""Allinea la politica comune delle dipendenze fra le librerie della famiglia.

Ogni libreria tiene una copia di `plenora-dependencies.toml` in
`.ci/plenora-dependencies/` (database: `family-baseline.toml`, da cui
`scripts/manifesto_dipendenze.py --write` genera il proprio manifesto). Le copie
divergono quando una libreria aggiorna i propri riferimenti da sola. Questo
strumento le riunisce in una sola politica e la riscrive ovunque:

1. riferimenti (`[[references]]`, chiave crate+linea): la versione piu' alta fra
   le copie, con il checksum letto da un Cargo.lock della famiglia che la porta;
2. eccezioni (`[[exceptions]]`, chiave `id`): l'unione delle copie, meno quelle
   che `controlla_dipendenze.py` dichiara non piu' necessarie nel repo che le
   possiede;
3. le altre sezioni dalla copia canonica (la prima libreria passata);
4. per ogni libreria: copia, `.sha256`, `snapshot.sha256`, pin di
   `scripts/verifica_policy.py`; per database `family-baseline.toml`,
   `BASELINE_SHA`, manifesto rigenerato e pin nel notturno;
5. `controlla_dipendenze.py` in ogni libreria, con il verdetto nel resoconto.

Senza `--applica` non scrive nulla: stampa cosa cambierebbe. I lock non si
toccano mai: un riferimento piu' alto del lock di una libreria e' un
`cargo update -p <crate> --precise <versione>` che lo strumento stampa e che
resta una decisione di chi rilascia.

Uso:
  allinea_dipendenze.py --repo plenora-data-tools2=C:/pg/dt-lotto \\
      --repo plenora-IO-tools=C:/pg/io-lotto-1010 ... [--applica]
"""
from __future__ import annotations

import argparse
import importlib.util
import hashlib
import json
import pathlib
import re
import subprocess
import sys

DIRECT = 'plenora-dependencies.toml'
CHECKER = 'controlla_dipendenze.py'
BASELINE = 'family-baseline.toml'
DATABASE = 'plenora-database-tools'


def sha(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def blocks(text: str) -> list[str]:
    """Spezza il TOML in blocchi: intestazione, poi uno per tabella o array di tabelle."""
    return re.split(r'(?=^\[\[?[a-z_]+\]\]?$)', text, flags=re.M)


def field(block: str, name: str) -> str | None:
    match = re.search(rf'^{re.escape(name)} = "([^"]*)"$', block, re.M)
    return match.group(1) if match else None


def version_key(version: str) -> tuple:
    parts = []
    for piece in re.split(r'[.+-]', version):
        parts.append((0, int(piece)) if piece.isdigit() else (1, piece))
    return tuple(parts)


class Policy:
    def __init__(self, text: str):
        self.head: list[str] = []
        self.references: dict[tuple[str, str], str] = {}
        self.exceptions: dict[str, str] = {}
        self.others: list[str] = []
        self.order: list[tuple[str, object]] = []
        for block in blocks(text):
            if block.startswith('[[references]]'):
                key = (field(block, 'crate') or '', field(block, 'line') or '')
                if key in self.references:
                    raise SystemExit(f'riferimento doppio {key}')
                self.references[key] = block
                self.order.append(('ref', key))
            elif block.startswith('[[interfaces]]'):
                key = ('interface:' + (field(block, 'crate') or ''), '')
                self.references[key] = block
                self.order.append(('ref', key))
            elif block.startswith('[[exceptions]]') or block.startswith('[[alignments]]'):
                ident = field(block, 'id') or field(block, 'key') or ''
                if not ident:
                    raise SystemExit('blocco senza id: ' + block[:120])
                ident = ('alignment:' if block.startswith('[[alignments]]') else '') + ident
                self.exceptions[ident] = block
                self.order.append(('exc', ident))
            else:
                self.others.append(block)
                self.order.append(('other', len(self.others) - 1))

    def render(self) -> str:
        out = []
        seen_exc = set()
        for kind, key in self.order:
            if kind == 'ref':
                if key in self.references:
                    out.append(self.references[key])
            elif kind == 'exc':
                if key in self.exceptions:
                    out.append(self.exceptions[key]); seen_exc.add(key)
            else:
                out.append(self.others[key])
        for ident, block in self.exceptions.items():
            if ident not in seen_exc:
                out.append(block if block.endswith('\n\n') else block.rstrip('\n') + '\n\n')
        text = ''.join(out)
        return text.rstrip('\n') + '\n'


def lock_checksums(repo: pathlib.Path) -> dict[tuple[str, str], str]:
    found = {}
    for lock in [repo / 'Cargo.lock', *repo.glob('fuzz/Cargo.lock'), *repo.glob('vendor/*/Cargo.lock')]:
        if not lock.is_file():
            continue
        text = lock.read_text(encoding='utf-8')
        for m in re.finditer(r'\[\[package\]\]\nname = "([^"]+)"\nversion = "([^"]+)"\n(?:source = "[^"]*"\n)?checksum = "([0-9a-f]{64})"', text):
            found[(m.group(1), m.group(2))] = m.group(3)
    return found


def lock_versions(repo: pathlib.Path) -> dict[str, set[str]]:
    versions: dict[str, set[str]] = {}
    for lock in [repo / 'Cargo.lock', *repo.glob('fuzz/Cargo.lock')]:
        if lock.is_file():
            for m in re.finditer(r'\[\[package\]\]\nname = "([^"]+)"\nversion = "([^"]+)"', lock.read_text(encoding='utf-8')):
                versions.setdefault(m.group(1), set()).add(m.group(2))
    return versions


def committed(repo: pathlib.Path, path: pathlib.Path) -> str:
    """La copia della politica all'ultimo commit (il file di lavoro se non e' tracciato)."""
    relative = path.relative_to(repo).as_posix()
    result = subprocess.run(['git', 'show', f'HEAD:{relative}'], cwd=repo, capture_output=True)
    if result.returncode:
        return path.read_text(encoding='utf-8')
    return result.stdout.decode('utf-8').replace(chr(13) + chr(10), chr(10))


def policy_path(name: str, repo: pathlib.Path) -> pathlib.Path:
    return repo / '.ci/plenora-dependencies' / (BASELINE if name == DATABASE else DIRECT)


def load_checker(repo: pathlib.Path):
    """Il controllore di famiglia della prima libreria: da' la regola delle chiavi."""
    spec = importlib.util.spec_from_file_location('controlla_dipendenze', repo / '.ci/plenora-dependencies' / CHECKER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def merge(copies: dict[str, Policy], checksums: dict[tuple[str, str], str], report: list[str], checker=None) -> Policy:
    names = list(copies)
    canonical = Policy(copies[names[0]].render())
    for key in sorted({k for c in copies.values() for k in c.references}):
        candidates = {n: field(c.references[key], 'version') for n, c in copies.items() if key in c.references}
        best = max(candidates.values(), key=version_key)
        winner = next(n for n, v in candidates.items() if v == best)
        block = copies[winner].references[key]
        if len(set(candidates.values())) > 1:
            report.append(f'{key[0]} (linea {key[1] or "-"}): {candidates} -> {best}')
            crate = key[0].removeprefix('interface:')
            if (crate, best) in checksums and field(block, 'checksum') != checksums[(crate, best)]:
                block = re.sub(r'^checksum = "[0-9a-f]{64}"$', f'checksum = "{checksums[(crate, best)]}"', block, flags=re.M)
        canonical.references[key] = block
        if ('ref', key) not in canonical.order:
            canonical.order.append(('ref', key))
    for name, copy in copies.items():
        for ident, block in copy.exceptions.items():
            if ident not in canonical.exceptions:
                canonical.exceptions[ident] = block
                report.append(f'blocco {ident} preso da {name}')
    if checker is not None:
        # Un blocco la cui chiave non e' l'impronta dei suoi campi e' superato (la
        # regola delle chiavi e' cambiata): si scarta, il controllore lo rigenera.
        for ident in list(canonical.exceptions):
            block = canonical.exceptions[ident]
            fact = {k: field(block, k) or '' for k in ('repo', 'file', 'rule', 'crate', 'version', 'source')}
            if field(block, 'key') != checker.fingerprint(fact):
                del canonical.exceptions[ident]
                report.append(f'blocco {ident} scartato: chiave superata')
    return canonical


def write_direct(repo: pathlib.Path, text: str, pin_script: pathlib.Path | None, checker: str) -> str:
    home = repo / '.ci/plenora-dependencies'
    toml = home / DIRECT
    toml.write_text(text, encoding='utf-8', newline='\n')
    # Il controllore e' uno per la famiglia: la copia della prima libreria passata.
    (home / CHECKER).write_text(checker, encoding='utf-8', newline='\n')
    digest = sha(toml)
    (home / 'plenora-dependencies.sha256').write_text(f'{digest}  {DIRECT}\n', encoding='ascii', newline='\n')
    snapshot = home / 'snapshot.sha256'
    rows = []
    for row in snapshot.read_text(encoding='ascii').splitlines():
        _, name = row.split('  ', 1)
        rows.append(f'{sha(home / name)}  {name}')
    snapshot.write_text('\n'.join(rows) + '\n', encoding='ascii', newline='\n')
    if pin_script and pin_script.is_file():
        source = pin_script.read_text(encoding='utf-8')
        source, n = re.subn(r'PIN = "[0-9a-f]{64}  plenora-dependencies\.toml"', f'PIN = "{digest}  {DIRECT}"', source)
        if n:
            pin_script.write_text(source, encoding='utf-8', newline='\n')
    pin_workflows(repo, digest)
    return digest


def write_database(repo: pathlib.Path, text: str, python: str, checker: str) -> str:
    home = repo / '.ci/plenora-dependencies'
    (home / BASELINE).write_text(text, encoding='utf-8', newline='\n')
    (home / CHECKER).write_text(checker, encoding='utf-8', newline='\n')
    baseline_sha = sha(home / BASELINE)
    script = repo / 'scripts/manifesto_dipendenze.py'
    source = script.read_text(encoding='utf-8')
    source, n = re.subn(r"BASELINE_SHA = '[0-9a-f]{64}'", f"BASELINE_SHA = '{baseline_sha}'", source)
    if n != 1:
        raise SystemExit('database: BASELINE_SHA non trovato')
    script.write_text(source, encoding='utf-8', newline='\n')
    # --write rigenera il manifesto e poi lo verifica: un verdetto rosso qui e'
    # un'eccezione da potare o un lock da allineare, letti dal giro di controllo.
    subprocess.run([python, str(script), '--write'], cwd=repo, check=False, capture_output=True)
    manifest_sha = sha(home / DIRECT)
    (home / 'plenora-dependencies.sha256').write_text(f'{manifest_sha}  {DIRECT}\n', encoding='ascii', newline='\n')
    snapshot = home / 'snapshot.sha256'
    rows = []
    for row in snapshot.read_text(encoding='ascii').splitlines():
        _, name = row.split('  ', 1)
        rows.append(f'{sha(home / name)}  {name}')
    snapshot.write_text('\n'.join(rows) + '\n', encoding='ascii', newline='\n')
    pin_workflows(repo, manifest_sha)
    return manifest_sha


def pin_workflows(repo: pathlib.Path, digest: str) -> None:
    """Il pin inline dei workflow: `echo '<sha>  plenora-dependencies.toml' | sha256sum -c -`."""
    pattern = re.compile(r"echo '[0-9a-f]{64}  plenora-dependencies\.toml' \| sha256sum -c -")
    for workflow in (repo / '.github/workflows').glob('*.yml'):
        text = workflow.read_text(encoding='utf-8')
        new, n = pattern.subn(f"echo '{digest}  {DIRECT}' | sha256sum -c -", text)
        if n:
            workflow.write_text(new, encoding='utf-8', newline='\n')


def check(name: str, repo: pathlib.Path, python: str) -> dict:
    home = repo / '.ci/plenora-dependencies'
    out = repo / 'target' / 'dipendenze-allineamento.json'
    out.parent.mkdir(exist_ok=True)
    result = subprocess.run([python, str(home / 'controlla_dipendenze.py'), '--repo', str(repo), '--nome', name, '--json', str(out)],
                            cwd=home, capture_output=True, text=True)
    report = json.loads(out.read_text(encoding='utf-8')) if out.is_file() else {'result': 'ERRORE', 'errors': [], 'counts': {}}
    report['stdout'] = result.stdout.strip().splitlines()[-1:] if result.stdout else []
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--repo', action='append', required=True, metavar='NOME=PERCORSO')
    parser.add_argument('--applica', action='store_true', help='scrive le copie; senza, stampa soltanto')
    parser.add_argument('--python', default=sys.executable)
    parser.add_argument('--giri', type=int, default=3, help='giri di potatura delle eccezioni non piu necessarie')
    args = parser.parse_args()
    repos = {}
    for item in args.repo:
        name, _, path = item.partition('=')
        repos[name] = pathlib.Path(path).resolve()
    report: list[str] = []
    # Le copie si leggono dall'ultimo commit di ogni libreria: una prova a secco o
    # un giro precedente non devono diventare l'input del giro seguente.
    copies = {name: Policy(committed(repo, policy_path(name, repo))) for name, repo in repos.items()}
    checksums: dict[tuple[str, str], str] = {}
    for repo in repos.values():
        checksums.update(lock_checksums(repo))
    first = next(iter(repos.values()))
    canonical = merge(copies, checksums, report, load_checker(first))
    for name, repo in repos.items():
        versions = lock_versions(repo)
        lagging = []
        for (crate, line), block in canonical.references.items():
            reference = field(block, 'version')
            # Solo le versioni del lock sulla stessa linea del riferimento: un
            # crate con due linee nel lock e' un'eccezione dichiarata, non un ritardo.
            present = {v for v in versions.get(crate, set()) if not line or v == line or v.startswith(line + '.')}
            if present and reference not in present and all(version_key(v) < version_key(reference) for v in present):
                lagging.append(f'  cargo update -p {crate}@{sorted(present)[-1]} --precise {reference}   # {name}')
        if lagging:
            report.append(f'{name}: lock dietro ai riferimenti:\n' + '\n'.join(lagging))
    print('\n'.join(report) if report else 'copie gia identiche nei riferimenti e nelle eccezioni')
    if not args.applica:
        print('(prova a secco: niente scritto; --applica per scrivere)')
        return 0
    checker = committed(first, first / '.ci/plenora-dependencies' / CHECKER)
    for round_ in range(args.giri):
        text = canonical.render()
        for name, repo in repos.items():
            if name == DATABASE:
                write_database(repo, text, args.python, checker)
            else:
                write_direct(repo, text, repo / 'scripts/verifica_policy.py', checker)
        pruned = 0
        verdicts = {}
        for name, repo in repos.items():
            result = check(name, repo, args.python)
            verdicts[name] = result
            for error in result.get('errors', []):
                if error.get('error') == 'eccezione_non_piu_necessaria' and error.get('exception', 'E-' + error.get('key', '')) in canonical.exceptions:
                    del canonical.exceptions[error.get('exception', 'E-' + error['key'])]
                    pruned += 1
        print(f'giro {round_ + 1}: eccezioni potate {pruned}; ' + ', '.join(f"{n}={v.get('result')}" for n, v in verdicts.items()))
        if not pruned:
            break
    failed = [n for n, v in verdicts.items() if v.get('result') != 'SUPERATO']
    for n in failed:
        print(f'{n}: ' + json.dumps(verdicts[n].get('errors', [])[:5], ensure_ascii=False)[:800])
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
