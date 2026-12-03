# Politica comune delle dipendenze: allineamento di famiglia

Ogni libreria tiene in `.ci/plenora-dependencies/` una copia della politica
(`plenora-dependencies.toml`, `.sha256`, `snapshot.sha256`, `controlla_dipendenze.py`);
database tiene la copia come `family-baseline.toml` e ne genera il proprio manifesto
con `scripts/manifesto_dipendenze.py --write`. Le copie divergono quando una libreria
aggiorna i propri riferimenti da sola (03/12/2026: sei riferimenti e decine di eccezioni
diversi fra cinque copie).

`allinea_dipendenze.py` riunisce le copie e le riscrive ovunque:

```
python tools/dipendenze/allinea_dipendenze.py \
  --repo plenora-data-tools2=C:/pg/dt-lotto --repo plenora-IO-tools=C:/pg/io-lotto-1010 \
  --repo plenora-storage-tools=C:/pg/st-lotto --repo plenora-rest-tools=C:/pg/rest-lotto \
  --repo plenora-database-tools=C:/pg/db-ldb2 [--applica]
```

- riferimenti e interfacce: la versione più alta fra le copie committate, con il checksum
  letto da un lock della famiglia;
- eccezioni e allineamenti: l'unione per `id`/`key`, meno quelli che `controlla_dipendenze.py`
  dichiara non più necessari nella libreria che li possiede (fino a tre giri);
- le altre sezioni dalla prima libreria passata;
- per libreria: copia, digest, snapshot e pin (`scripts/verifica_policy.py`; per database
  `BASELINE_SHA`, manifesto rigenerato e pin nel notturno), poi il verdetto del controllo.

Senza `--applica` è una prova a secco. I lock non si toccano: una versione del lock dietro al
riferimento della stessa linea viene stampata come `cargo update ... --precise` e resta una
decisione di chi rilascia. L'input sono le copie all'ultimo commit di ogni libreria, così un
giro non diventa l'ingresso del successivo.
