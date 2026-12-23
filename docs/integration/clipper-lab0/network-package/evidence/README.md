# Dokazi PR #36: pre i posle (N1–N5)

Sve nad sintetičkim podacima; ništa se ne šalje ni menja. "Pre" = `5932c75912de3928a5a366cd5f0f509fafb27366`, "posle" = commit ove izmene.

| Datoteka | Šta |
|---|---|
| `repro_n1_n5.py` | reprodukcija nalaza N1–N5 nad zadatim stablom (`python3 -I repro_n1_n5.py KOREN`) |
| `n1-n5-before.jsonl`, `n1-n5-after.jsonl` | izlaz nad starim i novim stablom (polje `defect` pokazuje nedostatak) |
| `regression-before.txt`, `regression-after.txt` | novi testovi nad starim i novim kodom |
| `suite-after.log` | ceo modul `test_lab0a_network.py` (verbose) |
| `reviewer-contracts-*.log`, `reviewer-interruptions-*.jsonl` | originalne skripte revizije LAB321 (`contracts.py`, `interruptions.py`), nepromenjene, nad starim i novim stablom |
| `nft-syntax.log` | `nft -c` obe nft datoteke u izolovanom user/mount/net namespace-u |
| `render-determinism.txt` | dva renderovanja i poređenje sa commit-ovanim |
| `base-and-ci.txt` | integraciona osnova, zavisnost od PR #28 i stanje CI-ja (bez pokrenutih provera za PR #36 se **ne** prikazuje kao uspeh) |
| `SHA256SUMS` | hash svake datoteke u ovom direktorijumu |

## Rezultati (sažetak)

| Provera | Pre (`5932c75`) | Posle |
|---|---|---|
| `repro_n1_n5.py`: slučajevi sa `defect: true` | 6 | 0 |
| novi modul testova (50) nad starim kodom / novim kodom | 11 neuspeha + 63 grešaka (stari kod nema nove funkcije) | OK |
| reviewer `contracts.py`: `DIFFERENCE` | 2 (faze 15/20/15/10, dva hasha sonde prihvaćeni) | 1: „complete demo“ koji skripta očekuje kao prihvaćen je odbijen jer koristi stari oblik manifesta, a događaji u budućnosti (30. 12.) se više ne prihvataju kao stvarni; namerna posledica N1/N2, ne regresija |
| reviewer `interruptions.py` | model dokumentovanih prekida starih skripti | ne može da pročita nove skripte (modelirao je red-po-red ljuske); zamenjeno testovima nad stvarnim efektima (`GuestOps`) |
| `nft -c` (`guest-rules.nftconf`, `guest-rules.load.nftconf`) | samo prva | obe, rc=0 |
| inventar `PACKAGE-SHA256SUMS` | 3 fajla | svi isporučeni fajlovi, `check inventory` = 0 |

Ograničenja: dokazi nad fajlovima i lažnim komandama; stvarni `nft`, `systemd`, trajnost posle gubitka struje i QEMU nisu pokretani. Nema CI-ja za PR #36 (vidi `base-and-ci.txt`).
