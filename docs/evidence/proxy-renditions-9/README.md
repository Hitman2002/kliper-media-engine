# PROXY-RENDITION-9 — A2, B2, D i sopstvena revizija (kandidat 62daca9)

| Nalaz | Pre (`before-62daca9.log`) | Posle |
|---|---|---|
| A2 | isto ime `ep-…/a0/000000000.ts`: 440 Hz, pa nedostupno, pa 880 Hz (SHA bcbd1c0a… → 1f7ab30b…), `publish`=2 u istoj epohi | ime sa drugim bajtovima pokreće novu epohu; stari URI vraća prvobitne bajtove ili `FileNotFoundError`/`Expired`; ista imena sa istim bajtovima i normalno klizanje ostaju u istoj epohi |
| B2 | posle `os._exit` i jednog `reap`: video [1,2], audio [0,1] | posle jednog `reap` sva tri playlista [1,2] (roll-forward iz `.window`) |
| D | `renditions.spec.ts` i `playwright.config.ts` ignorisani (`*.ts`) | verzionisani (`!proxy/browser/*.ts`), provera iz čistog checkout-a (vidi dole) |

Mehanizam: epoha vodi knjigu svih imena koja je služila (SHA-256 izvora) i zapis potvrde `.window` (svi playlisti + master + knjiga) kao jednu atomsku datoteku; pogledati `docs/proxy-audio-renditions.md` (R3).

Nova testovna matrica `proxy/test_renditions_live.py` (seed-ovi fiksirani, `RENDITIONS_SEEDS`): nepromenljivost URI-ja (6), prekid u svakoj tački zamene (pre/posle `_replace_text`, `_write`, `_restore_text`, > 20 tačaka) i oporavak jednim `reap` (3), neispravni indeksi (14 slučajeva + simbolički linkovi + CRLF), nasumični nizovi (sekvencijalni i konkurentni). Dugi prolazi: seed-ovi 1–60 sekvencijalno i 100–160 konkurentno prolaze. Novi testovi padaju na starom kodu (62daca9): interrupt matrica i nasumični nizovi, provereno.
`after-tests.log`: 111 testova CI liste (test_proxy, test_v2, test_bench + sve rendition), OK, 1 preskočen (`external legacy samples`, od ranije).
`after-reproductions.log`: prepare, republish, rates, scan, ts, readers, repeat, live iz paketa PR47v8 prolaze; `cleanup-serialised.py` prolazi.

Sopstvenom revizijom dodatno zatvoreno: negativno trajanje je dizalo `ZeroDivisionError`, nenumeričko `ValueError`, dupli segment u prozoru i apsurdno trajanje (`1e400`) su prolazili — sada `SegmentError` pre objave; `MAX_LEDGER` ograničava knjigu (20 000 imena).
