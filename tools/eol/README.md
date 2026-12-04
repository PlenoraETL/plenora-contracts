# Fine riga dei file tracciati: regola di famiglia

Ogni file di testo tracciato e' LF nel repo e nel checkout, su ogni sistema:
`.gitattributes` di ogni libreria comincia con `* text=auto eol=lf` e dichiara
le sole eccezioni binarie (semi del fuzz, reperti, copie storiche confrontate
sui byte originali).

Perche' una regola: le impronte sui file di testo (registri, rinvii, lock, pin)
si calcolano sui byte del working tree. Con `core.autocrlf=true` e senza
`eol=lf` un checkout Windows ha CRLF dove la CI ha LF, e la stessa revisione da'
impronte diverse (casi del 14-15/11: tree_sha256 di interop, guardia CHANGELOG,
impronta A3, rinvii fuzz). Un attrezzo che riscrive un file conservandone il
CRLF lascia il working tree fuori regola anche dopo, perche' `git checkout` non
tocca un file che considera uguale.

`controlla_eol.py` dice se un working tree rispetta la regola e la ripristina:

```
python tools/eol/controlla_eol.py C:/pg/io-lotto-1010 C:/pg/dt-lotto C:/pg/db-ldb2 \
  C:/pg/st-lotto C:/pg/rest-lotto [--ripristina]
```

Esce con 1 se resta un file di testo con CRLF nel working tree o un blob di
testo conservato con CRLF (da rinormalizzare con `git add --renormalize .`,
controllando prima quali blob cambiano). Stato al 04/12/2026: sei repo a zero.
