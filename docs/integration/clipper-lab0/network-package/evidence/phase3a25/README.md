# Phase 3A.2.5: dokazi pre i posle (N2–N5; N1 nepromenjen)

"Pre" = `4a113a7b1bea4be6e3bb722a62eaaa10b7c5aeb4`, "posle" = commit ove izmene. Sve sintetički i lokalno; ništa se ne šalje i ne menja. Nezavisne reprodukcije iz paketa LAB324 (SHA-256 provereni pre upotrebe) pokrenute su nepromenjene.

| Datoteka | Šta |
|---|---|
| `lab324-extra.py` | nezavisna reprodukcija revizora, nepromenjena |
| `lab324-extra-before.log` / `lab324-extra-after.log` | izlaz na `4a113a7` (revizor) i na novom stablu: 0 odstupanja (`DIFFERENCE`) na novom; `bool version` 1 u sve tri faze, zahtev posle uništenja 1, tuđa tabela: apply 4, rollback 6 i ruleset nepromenjen, druga referenca u istom pokušaju: izlaz 5, žurnal beleži referencu |
| `lab324-contracts-before.log` / `-after.log` | revizorov `contracts.py`: jedno `DIFFERENCE` u oba, isto: „complete demo“ je u starom obliku manifesta i ne zadovoljava strožu šemu (namerno) |
| `lab324-interruptions-after.log` | revizorov `interruptions.py` modelira redove starih shell skripti i ne može da čita omotače (IndexError, kao u reviziji); zamenjen testovima nad stvarnim efektima |
| `regression-before.txt` | nove klase testova nad starim kodom: `StrictTypes` 35 neuspeha i 5 grešaka, `CausalClosure` 21, `GuestOwnership` 45 i 3 |
| `suite-after.log`, `regression-after.txt` | ceo modul nad novim kodom |
| `nft-syntax.log` | `nft -c` obe nft datoteke u izolovanom namespace-u |
| `SHA256SUMS` | hash svake datoteke u ovom direktorijumu |

Ograničenja: nad fajlovima i lažnim komandama; stvarni `nft`, `systemd`, trajnost posle gubitka struje i QEMU nisu pokretani. CI: vidi izveštaj o isporuci.
