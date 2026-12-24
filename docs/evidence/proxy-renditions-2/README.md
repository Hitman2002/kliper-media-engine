# PROXY-RENDITION-2 · dokazi (pre i posle korekcije)

`repro.py` koristi samo javni `publish(directory)` i sintetičke lavfi tokove (privremeni direktorijumi, bez mreže), pa radi na bilo kom kodu:

    PYTHONPATH=<koren> python3 repro.py

| Nalaz | Pre (`c14fb73`, `before-c14fb73.json`) | Posle (`after.json`) |
|---|---|---|
| R1 strogo dekodiranje `v.m3u8` / `master.m3u8` (25, 59,94, Half) | 183 / 183 na sva tri profila | 0 / 0 na sva tri profila |
| R1 neoznačeni prekidi brojača (v, a0, a1) | 16, 16, 16 po profilu | 0, 0, 0 |
| R1 originalni segmenti i `index.m3u8` (SHA/mtime) | netaknuti | netaknuti |
| R2 `BANDWIDTH` (izmereni vrh video + najzahtevnija audio traka) | 400000 (izmereno 503840) | 485040 (izmereno 485040) |
| R3 posle 2 → 1 traka | master ostaje, `v/a0/a1.m3u8` ostaju | master i svi derivati povučeni |
| R3 zamena redosleda traka pod istim imenima | `a0` je i dalje 440 Hz (zastareo) | `a0` je 880 Hz |
| R3 prazan izvedeni fajl posle ponovne objave | ostaje 0 B | zamenjen (43992 B) |

Nezavisni paket revizije (`outputs/PR47.zip`, SHA-256 prema `PR47.zip.sha256`: OK) korišćen je kao polazna tačka; sva tri uzorka (`media/match/0..2`) posle korekcije prolaze strogo dekodiranje za `index`, `v`, `a0`, `a1` i `master` (rc 0), a izračunat `BANDWIDTH` je 4108928, 4297871 i 4128480.
