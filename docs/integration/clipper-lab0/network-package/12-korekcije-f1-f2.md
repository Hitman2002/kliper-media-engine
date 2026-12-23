# Phase 3A.2.7 · korekcije F-1 i F-2 (nalazi ciljane revizije 3A.2.6)

Prethodno prihvaćene kontrole N1–N5 i PR #28 nisu menjani. Menjaju se samo `guest_ops.py` (rendered i izvor) i `guest-rules.load.nftconf`.

| Nalaz | Uzrok | Korekcija | Regresija (`GuestCorrections`) |
|---|---|---|---|
| **F-1** `identity-add` je menjao vlasnika i mod `tokens.json` (0640 → 0600, vlasnik root), rollback to nije vraćao | `atomic_write(..., 0o600)` pravi novi fajl sa fiksnim modom | `atomic_write(..., keep=True)` za `tokens.json`: privremeni fajl je 0600 dok se `fchown` i `fchmod` ne izjednače sa originalom; ako ih nije moguće ponoviti (nije root, drugi vlasnik) komanda staje sa 7 **pre** zamene, original ostaje nepromenjen i nema ostatka. Važi i za `identity-remove` i rollback | `test_f1_…keeps_owner_group_and_mode…`, `test_f1_a_file_that_cannot_keep_its_ownership…` |
| **F-2** strana tabela `kliper_lab0a` napravljena posle `rules:intent`, a pre učitavanja, brisala se (`nft -f` je radio `delete table`) | namera je upisana pre učitavanja, a učitavanje je brisalo i ponovo pravilo tabelu | učitavanje je **isključivo kreiranje** (`create table …` ispred pravila): ako tabela postoji, ceo transakcioni fajl pada i ništa se ne menja. `apply` nikad ne briše. Postojeća tabela se prihvata samo ako je tačno paketna (`nft list table` posle normalizacije jednak `guest-rules.nftconf`), tada se ništa ne učitava (ponovljen apply je bez dejstva); drugačija tabela → izlaz 4. Ako kreiranje padne jer je tabela nastala u razmaku, dnevnik dobija `rules:void` (namera poništena) i izlaz je 4. Rollback briše tabelu samo ako je namera dokazana, nije poništena **i** sadržaj je tačno paketni; inače je ostavlja (izlaz 6) | `test_f2_a_table_created_in_the_gap…`, `…repeated_apply…`, `…our_table_changed…`, `…load_file_creates_exclusively…`, `…with_the_real_nft…` (pravi `nft` u korisničkom namespace-u: neuspelo kreiranje ne menja strani skup pravila) |

Negativna kontrola: svih 7 novih testova pada na kodu pre korekcije (`7b0f12d`), prolazi posle.

**F-3** (vezivanje zapisa zatvaranja za manifest i prozor) nije obrađen: traži novo polje u šemi, manifestu i svim zapisima i proširio bi obim; ostaje preporuka. F-4 i F-5 ostaju beleške.

Granica: ništa nije primenjeno na pravi sistem; svi testovi koriste lažne `nft`, `ss`, `systemctl` u privremenom korenu, plus `nft` u izolovanom korisničkom namespace-u.
