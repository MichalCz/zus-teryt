# Polish public-register importers

Run with Python 3.10+ from this directory. The office importers use the workbook readers in `requirements.txt`. The nationwide postcode import also requires `unzip` with Deflate64 and ZIP64 support (check `unzip -v`), and enough free space beside the output file for the staged download (about 564 MB at verification time) and a new database.

```sh
python -m pip install -r requirements.txt
python import_teryt.py
python import_zus.py
python import_tax_offices.py
python import_postcodes.py
python -m unittest discover -v
```

| Script | Official source | Default output and tables |
| --- | --- | --- |
| `import_teryt.py` | [GUS eTERYT full files](https://eteryt.stat.gov.pl/eTeryt/rejestr_teryt/udostepnianie_danych/baza_teryt/uzytkownicy_indywidualni/pobieranie/pliki_pelne.aspx), current basic editions | `data/teryt.sqlite`: `terc`, `simc`, `ulic` |
| `import_zus.py` | [ZUS office workbook](https://www.zus.pl/o-zus/kontakt/oddzialy-inspektoraty-biura-terenowe), from the institution’s own `zus.pl` domain, not `gov.pl` | `data/zus.sqlite`: `zus_offices` (primary address per office) |
| `import_tax_offices.py` | [KAS contact workbook](https://www.gov.pl/web/kas/dane-teleadresowe-jednostek-kas), only `US` and `WUS` units | `data/tax_offices.sqlite`: `tax_offices` |
| `import_postcodes.py` | [GUGiK PRG nationwide address points](https://www.geoportal.gov.pl/pl/dane/panstwowy-rejestr-granic-prg/) | `data/postcodes.sqlite`: `postcode_teryt(postcode, terc, simc, address_count)` |

All import scripts accept `--output PATH` and `--force`. Run the same command again to check for changes. Direct downloads use conditional GET (ETag or Last-Modified when available), then compare SHA-256 if the server sends a body. The office scripts first discover the currently published attachment. GUS uses form submissions rather than conditional downloads: it fetches the three archives and compares the underlying CSV bytes before deciding whether to rebuild.

Every output embeds the UTC `imported_at` and other run details in `import_metadata`, and requested and resolved URLs, HTTP validators where available, and SHA-256 digests in `import_sources`. An unchanged check keeps the existing database and timestamp; a failed refresh does not replace the previous successful snapshot. Schedule at most one writer per output path.

The postcode table records relationships **observed in PRG address points**, not official postal allocations or office jurisdictions. A postcode can match multiple TERC and SIMC codes. Records without a usable postcode or municipality code are excluded; an empty `simc` means no usable locality identifier was supplied. Codes are text, including leading zeroes.

```sql
SELECT terc, simc, address_count
FROM postcode_teryt
WHERE postcode = '00-001'
ORDER BY address_count DESC;
```

Live imports built all four databases. The nationwide postcode import produced 73,864 mappings for 20,549 postcodes. During a separate timed run, the official ZIP downloaded at about 0.36 MB/s (roughly 26 minutes for the 564 MB transfer at that rate); processing had not started after 10 minutes. An unchanged rerun after the successful import took 0.15 seconds and preserved the import timestamp.

## Offline ZUS branch audit and lookup

Save the official ZUS workbook linked in the source table above. Use the same version as the ZUS snapshot: the audit checks its SHA-256 against `data/zus.sqlite`. The commands below use only local files and do not call the ZUS lookup service.

```sh
python audit_zus.py --workbook /path/to/official-zus-workbook.xls
python lookup_zus.py 16-400 --explain
```

The audit writes `data/zus_audit.sqlite` with workbook row references, original territorial text, candidate codes, and mapping results. It matches published ZUS coverage names to TERYT identities and checks every observed PRG mapping for a postcode. It returns a branch only if all mappings support the same branch. It does not choose an inspectorate, vote by address count, or fall back to a live query.

This verifies consistency with the downloaded publications, not legal jurisdiction for every address. Duplicate names, incomplete mappings, and district rules that cannot be distinguished at the available granularity can prevent resolution. `--explain` lists the postcode's individual mappings and audit outcomes. Exit status `1` means unresolved or not observed; `2` means invalid input or an audit-file error.
