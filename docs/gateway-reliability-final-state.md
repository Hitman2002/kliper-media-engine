# Gateway Reliability: konačno stanje faze

Integraciona grana `feature/local-media-pipeline` na `d98d667fb521e5eea973d61f6670a51b04041f2e` (početna osnova faze: `8427130545685baf211b963eedc750a2cdfa4d30`). Svi merge-evi su obični merge commit-ovi, bez squash-a, force push-a i brisanja grana; svaki je odobren posebno.

## Integrisani PR-ovi (redosled je bio obavezan)

| # | PR | Prihvaćeni head | Merge SHA | Post-merge CI (Gateway / Channel Manager / DVR) |
|---|---|---|---|---|
| 1 | #29 failure-only dijagnostika (D1 redakcija, D2 best-effort dokazi ispravljeni) | `62d78e6` | `19c25d600cd4fe39f1dcb78d3047d22d7dc69554` | [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51333047654) · [CM](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51333047689) · [DVR](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51337412127) |
| 2 | #31 Listener preživljava klijenta koji nestane posle `srt_accept` | `534ab21` (funkcionalna korekcija `5b4d89f`) | `750e9a6407954d8f5ee141d53aaabeb74b139a86` | [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51342527944) · [CM](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51342528223) · [DVR](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51342590264) |
| 3 | #33 ograničeno čekanje na `Listening` u testu `peer_gone` | `316b17d` | `c668e226e4c7c4bb7e9dd99068cc6b3b5641e40c` | [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51377011230) · [CM](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51377011631) · [DVR](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51377079218) |
| 4 | #32 sintetički pošiljalac `linger=5` | `e12d5e7` | `d98d667fb521e5eea973d61f6670a51b04041f2e` | [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51397230188) · [CM](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51397230144) · [DVR](https://github.com/Hitman2002/kliper-media-engine/actions/runs/51397288345) |

DVR CI se ne pokreće na push u ovu granu (samo PR ili ručno), pa je posle svakog merge-a pokrenut ručno (`workflow_dispatch`).

## Šta je potvrđeno

- **Stvarna Gateway trka (potvrđen uzrok):** posle `srt_accept` klijent koji je već nestao ostavljao je `srt_setsockflag` na pokvarenom soketu sa `SRT_ECONNLOST`; Listener je izlazio iz petlje i završavao sa kodom 0 (`Stopping/shutdown`). Ispravljeno u #31: nestali klijent je „stale accept" (`rejected/peer_gone`, soket zatvoren, rezervacija oslobođena), a prava greška opcija na živom soketu je fatalna (`Error/socket_options_failed`, izlazni kod 3). Dokaz: deterministički regresioni testovi (pre popravke 3/3 padaju, posle 3/3 prolaze, ASan/UBSan čist). Dokumentacija: [gateway-listener-recovery.md](gateway-listener-recovery.md).
- **Dijagnostika (#29):** samo pri padu; podaci prolaze kroz allowlist i redakciju; čuvanje dokaza nikad ne menja tip neuspeha. Dokumentacija: [gateway-ci-diagnostics.md](gateway-ci-diagnostics.md).
- **Linger (#32):** SHA-256 celog 60 s toka (poslato i primljeno kroz Gateway) identičan sa `linger=5`, različit bez njega; kriterijum dekodiranja `-xerror` nepromenjen. Dokumentacija: [gateway-sender-linger.md](gateway-sender-linger.md).
- **Stabilnost testa (#33):** [gateway-peer-gone-test-stability.md](gateway-peer-gone-test-stability.md).

## Šta ostaje nepotvrđeno (namerno)

- **Konkretan raniji `decode_rc=183`** (`test_720p50_eight_mbps_sixty_seconds`): nije nezavisno reprodukovan, tačan uzrok je nepotvrđen. Izmereno je samo da primljeni tok bez linger-a gubi završnih ~0,37 s (i bez Gateway-a), a sa `linger=5` ne.
- **Konkretan CI pad testa `test_peer_gone_after_accept_keeps_the_listener`** (`'Connected' != 'Listening'`): nije reprodukovan lokalno; „vremenska trka u testu" (kašnjenje objavljenog `health.json` za logom) je najbolje objašnjenje koje dokazi podržavaju, ne dokazan uzrok. Ako se pad ponovi sa stanjem koje ostaje `Connected` posle 10 s, to je stvarni nalaz o Gateway-u.
- **Ranije otvoreni rizik frontenda** (WebKit „Povezivanje…", uzrok nepoznat) nije deo ove faze.

## Šta ova faza NIJE radila

Bez izmena `main` grane, VM-a, ISO-a, deploymenta i radnog servera. Gateway izvor se promenio samo u `gateway/gateway.c` i `gateway/tests/race.c` (PR #31, hook ključevi dostupni samo u test image-u) i test fajlovima.
