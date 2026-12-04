"""Fine riga dei file tracciati: LF nel repo e nel checkout, su ogni sistema.

Regola di famiglia (04/12/2026). Le impronte sui file di testo tracciati
(registri, rinvii, lock, pin) si calcolano sui byte del working tree: un
checkout con CRLF e una CI con LF danno impronte diverse sullo stesso commit.
La regola sta in `.gitattributes` (`* text=auto eol=lf`, piu' le eccezioni
binarie dichiarate); questo strumento dice se un working tree la rispetta e,
con `--ripristina`, riporta a LF i file di testo puliti che un attrezzo ha
riscritto con CRLF (`git checkout` da solo non li tocca: li considera uguali).

    python tools/eol/controlla_eol.py C:/pg/io-lotto-1010 [C:/pg/dt-lotto ...] [--ripristina]

Esce con 1 se resta un file di testo con CRLF nel working tree o un blob di
testo conservato con CRLF (da rinormalizzare con `git add --renormalize .`).
"""
import argparse
import pathlib
import subprocess
import sys


def eol(repo: pathlib.Path) -> list[tuple[str, str, str, str]]:
    out = subprocess.check_output(['git', 'ls-files', '--eol'], cwd=repo, text=True, encoding='utf-8')
    rows = []
    for line in out.splitlines():
        head, _, path = line.partition('\t')
        index, tree, *attr = head.split()
        rows.append((index, tree, ' '.join(attr), path))
    return rows


def testo(attr: str) -> bool:
    return 'text' in attr and '-text' not in attr


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('repo', nargs='+', type=pathlib.Path)
    parser.add_argument('--ripristina', action='store_true', help='riporta a LF i file di testo puliti con CRLF nel working tree')
    args = parser.parse_args()
    esito = 0
    for repo in args.repo:
        rows = eol(repo)
        blob = [p for i, _, a, p in rows if i in ('i/crlf', 'i/mixed') and testo(a)]
        tree = [p for _, w, a, p in rows if w == 'w/crlf' and testo(a)]
        print(f'{repo}: {len(rows)} file tracciati; blob di testo con CRLF: {len(blob)}; working tree di testo con CRLF: {len(tree)}')
        for p in blob:
            print(f'  blob CRLF: {p}')
        if args.ripristina and tree:
            puliti = [p for p in tree if subprocess.run(['git', 'diff', '--quiet', '--', p], cwd=repo).returncode == 0]
            for p in puliti:
                (repo / p).unlink()
            subprocess.check_call(['git', 'checkout', '--', *puliti], cwd=repo)
            print(f'  ripristinati a LF: {len(puliti)} (modificati, lasciati: {len(tree) - len(puliti)})')
            tree = [p for _, w, a, p in eol(repo) if w == 'w/crlf' and testo(a)]
        for p in tree:
            print(f'  working tree CRLF: {p}')
        if blob or tree:
            esito = 1
    return esito


if __name__ == '__main__':
    sys.exit(main())
