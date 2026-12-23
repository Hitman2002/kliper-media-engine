# Integracija PR #28 (Phase 3A.2.3): činjenice i klasifikacija jednog CI pada

| Stavka | Vrednost |
|---|---|
| Prihvaćeni SHA PR #28 | `7682f4e4c1a97125abeb3c16c3a1821155964603` |
| Integraciona osnova pre | `265d0fdb7e5f48f9e924b26fb11b9d82b50b39b1` (PR #35); PR #34 (QA-1.1) draft, nespojen, osnova se nije menjala tokom rada |
| Usklađivanje | običan merge commit `636f21ea80d471a98d52a27c0edc28d900d5cf29`, bez konflikata; sadržaj PR #28 (docs/integration/clipper-lab0, lab) nepromenjen |
| Lokalno na kandidatu | 95 testova OK sa PostgreSQL 18.7 (pinovan digest), matrica 40/40 (`matrix.json`: 40 od 40 `ok`), lokalni HTTP E2E sa pravom aplikacijom u istom skupu, zamrznuti paket 2 (`control_plane` iz `aed40df` + test i sonda): 95 od 95 |
| CI na kandidatu | `integration` pass; `postgres` **prvi pokušaj fail**, ponavljanje istog SHA **pass** |
| Merge | običan merge commit `414c4d4e0a4498b7a88e120528505764c2daca5f` (`--match-head-commit` = kandidat), bez squash-a, force push-a i brisanja grana |

## Uzrok pada `postgres` (prvi pokušaj)

Pao je jedan test od 344: `test_lab_recovery.LabRecoveryTests.test_restart_with_a_live_gateway_adopts_and_never_starts`, u pomoćnoj `start()` (`test_lab_recovery.py:99`): `AssertionError: 'unknown' != 'listening'`. Neposredno pre pada log ima `event=evidence_unavailable slot=1`.

Mehanizam: `worker.py:351` hvata `Unavailable` i namerno ostavlja stanje `unknown` do sledećeg prolaza. `slot_authority.py` baca `Unavailable("slow exchange")` kad pojedinačna razmena sa bazom pređe `LIMIT = 0.1` s. Na sporom CI izvršiocu jedna razmena je prešla 100 ms, a `start()` radi tačno jedan `worker.poll()` bez ponavljanja, pa je test pročitao stanje pre nego što je sledeći prolaz mogao da ga potvrdi.

Zašto je klasifikacija (vremenski preduslov, ne regresija) opravdana:
- PR #28 menja samo `docs/integration/clipper-lab0`, `lab/network` i testove sonde; ne dira nijedan fajl pod `control_plane/` osim `tests/test_clipper_lab0a.py`, pa ni `worker.py` ni `slot_authority.py`.
- Ponavljanje istog SHA (ista slika, isti kod) prošlo je (`postgres` 8m59s, ceo skup).
- Ista klasa je već dokumentovana: commit `02d90fd` je isto popravio `test_authority_refuses_the_start_stage_of_a_recover` ponavljanjem zbog budžeta od 100 ms.
- Prethodni postgres/integration CI na `265d0fd` i ranije: zeleni.

Ograničenje: ponavljanje jednog uspeha ne dokazuje učestalost; dokazano je da se ponašanje objašnjava dokumentovanim budžetom, ne da se ne može ponoviti.

Predlog korekcije (nije primenjen, zaseban test-only PR): `start()` treba da ponovi `worker.poll()` do 5 puta dok `observed_state` ne postane `listening`, kao u `02d90fd`. Ne menja produkcioni kod ni budžet od 100 ms.

## Post-merge CI na `414c4d4`

Gateway ("Native gateway isolated CI") i Channel Manager CI su pokrenuti; rezultat se upisuje u izveštaj o isporuci. DVR CI i Admin frontend CI se **nisu pokrenuli**: njihovi filteri putanja (`dvr/**`, `gateway/**`, `frontend/**`, `docs/openapi.json`, njihovi workflow fajlovi) nisu dodirnuti spajanjem PR #28 (`git diff 265d0fd 414c4d4` ne sadrži te putanje). To nije uspešan rezultat; poslednji zeleni rezultati za iste putanje su na `265d0fd`.
