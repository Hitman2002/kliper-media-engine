# Sintetički pošiljalac: `linger=5` u Gateway probi

Draft PR, zasebno od PR #29 (dijagnostika) i PR #31 (Listener). Odobreno nezavisnom revizijom ("Sintetički pošiljalac `linger=5` — GO").

## Šta se menja

Samo `gateway/tests/broadcast_probe.py`: SRT URL sintetičkog FFmpeg pošiljaoca dobija `&linger=5` (`sender_url()`, `SENDER_LINGER_SECONDS = 5`). Pošiljalac pre zatvaranja SRT soketa isprazni sopstveni bafer, najviše 5 s.

Nije promenjeno: Gateway kod, kriterijum dekodiranja (`ffmpeg -xerror` nad celim fajlom), asercije u `test_broadcast.py`, vremenski limiti, broj pokušaja. `broadcast_sender_cmd()` u `test_gateway.py` i ostali pošiljaoci nisu menjani (nisu deo odobrenog obima).

## Dokaz: SHA-256 celog 60-sekundnog toka

Skripta `docs/evidence/gateway-sender-linger/stream_integrity.py`: isti enkoder (720p50, H.264 CBR 8 Mbps, AAC 128 kbps, TS 9 Mbps) piše iste MPEG-TS bajtove kroz `tee` u SRT (Gateway, release image) i u lokalni referentni fajl; oba se heširaju (SHA-256) i strogo dekodiraju (`-xerror`).

| Režim | Run | Poslato B | Primljeno B | SHA-256 isti | Decode rc (poslato / primljeno) |
|---|---:|---:|---:|---|---|
| `linger=5` | 1 | 67 523 960 | 67 523 960 | da | 0 / 0 |
| `linger=5` | 2 | 67 523 960 | 67 523 960 | da | 0 / 0 |
| `linger=5` | 3 | 67 523 960 | 67 523 960 | da | 0 / 0 |
| bez linger-a | 1 | 67 523 960 | 67 117 880 | ne | 0 / 0 |

Sirovi rezultati (sa pojedinačnim SHA-256 vrednostima): `docs/evidence/gateway-sender-linger/integrity-60s-linger5.jsonl`, `integrity-60s-no-linger.jsonl`. Pošiljalac sa linger-om traje oko 0,9–1,0 s duže (60,9–61,0 s naspram 60,0 s); `measured_mbps` u probi se računa nad tim vremenom, a prag (> 7,5 Mbps) je ostao nepromenjen.

Originalni `test_720p50_eight_mbps_sixty_seconds` (neizmenjene asercije i `--decode` sa `-xerror`) lokalno prolazi sa ovom izmenom (63,7 s). Unit test `test_broadcast_sender_url.py` proverava parametre URL-a i da probe i dalje koristi `-xerror`.

## Šta ovo NE dokazuje

- **Konkretan `decode_rc=183` iz CI-ja nije nezavisno reprodukovan** (ni u nezavisnoj reviziji ni u mojim lokalnim serijama sa Gateway-om), pa njegov tačan uzrok ostaje **nepotvrđen**.
- Dokazano je samo: bez linger-a primljeni tok je pravilan prefiks poslatog, bez poslednjih ~0,37 s (18 video i 18 audio paketa), i to se dešava i na običnom FFmpeg SRT prijemniku bez Gateway-a; sa `linger=5` nedostajućeg repa nema u svim izvršenim probama. Da li je rep bio izgubljen baš u libsrt zatvaranju pošiljaoca nije potvrđeno kao mehanizam.
- Ne dokazuje se učestalost problema na CI runneru ni da je CI pad time uklonjen; uspešan CI ne dokazuje uzrok.
