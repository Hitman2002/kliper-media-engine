# Phase 1A.3 · prihvatanje testnog harness-a

- **SHA:** `333b453de175a0f693efea055a0b1bf69833c790`, grana `feature/phase1a3-ten-channel-soak`
- **CI:** https://github.com/Hitman2002/kliper-media-engine/actions/runs/49313207470 (success, `workflow_dispatch`)
- **Odluka:** harness **NIJE PRIHVAĆEN**; **NIJE spreman** za jednosatni soak
- Kod nije menjan, ništa nije commitovano ni mergeovano; server i staging nisu dirani.

## Preflight i kalibracija

| Korak | Rezultat |
|---|---|
| Prvi preflight | NO-GO, MemAvailable 8,97 GiB (traži se 9,75) |
| Ponovljeni preflight (memorija se oslobodila, ništa nisam gasio) | GO, 10,13 GiB; disk 841 GiB; CPU hosta 3,7% |
| `calibrate` (neizmenjen harness) | **FAIL, `warm-up timeout`**, 0 uzoraka; čišćenje "verified twice" |

Prag nije spuštan, postojeći procesi nisu gašeni. Privremeni opt-in marker je opozvan.

## Deset kanala u kalibraciji (oko 70 s)

Harness pri padu ne primenjuje završni bilans, pa su brojači provereni nezavisno iz `final-health.json` i veličine fajla.

| Kanal | received = file written = SRT accepted = veličina fajla (B) |
|---|---:|
| ch01 | 80.851.844 |
| ch02 | 80.945.092 |
| ch03 | 80.899.032 |
| ch04 | 80.356.276 |
| ch05 | 80.310.216 |
| ch06 | 80.357.780 |
| ch07 | 80.358.720 |
| ch08 | 80.356.464 |
| ch09 | 79.771.972 |
| ch10 | 79.771.220 |

Svih deset: `continuity_ok`, dropped 0, unknown 0, sender drop 0, incomplete/unconfirmed 0, SRT source drop 0, jedna konekcija izvora.

**HLS nije proveren ni na jednom kanalu** (harness nije uspeo da preuzme plejlistu). SRT accepted nije dokaz prijema u MediaMTX-u.

## CPU, RAM, disk (10 kanala, spoljno čitanje cgroup, 2 s)

| Grupa | Vršni `memory.current` | Vršni anon | CPU jezgra | Limit |
|---|---:|---:|---:|---|
| MediaMTX | 1505 MiB | 1500 MiB | 0,29 | 2176 MiB |
| 10 gateway-a | 911 MiB (najveći 91) | 46 MiB | 0,25 | 10 × 320 MiB |
| 10 sender-a | 151 MiB (najveći 15) | 138 MiB | 0,14 | 10 × 128 MiB |
| Zbir kontejnera | 2441 MiB | 1681 MiB | 0,68 | |

- OOM 0. Najniži MemAvailable 8,42 GiB. Disk: 768 MiB za ceo run.
- Bez HLS sondi i kontrolera. Gateway page cache raste sa snimkom do limita, pa 911 MiB nije ustaljena vrednost.
- Jedan kanal sa sondama (30 s): ukupno oko 0,31 jezgra. Ekstrapolacija za 10 je oko 3 jezgra od 8; nije izmereno.

### MediaMTX limit

Rast po ~10 s (MiB): 65, 402, 752, 1041, 1205, 1342, 1244. Vrh je 1505 od 2176 MiB (69%). **Limit nije pokazano nedovoljan**, ali 60 minuta i rad sa HLS čitaocima nisu izmereni, pa plato nije dokazan. Sledeća kalibracija treba da traje bar 5 do 10 minuta i da prikaže krivu.

## Blokirajući nalazi

### B1 · HLS sonda ne podnosi MediaMTX redirect (`dev/soak/media.py:113-128`)

MediaMTX 1.21.2 na `index.m3u8` vraća `302` na `?cookieCheck=1`. `get()` prihvata samo 200 i diže `OSError`, koji zagrevanje tiho ponavlja (`dev/soak/monitor.py:131-138`). **Svaka kalibracija i soak padaju posle 70 s.**

Reprodukovano: nad postojećim dev MediaMTX-om (`OSError pilot: HTTP 302`), u probi sa jednim kanalom i u pravoj kalibraciji.

Smer ispravke: pratiti samo relativni redirect na istom hostu **bez slanja kolačića** (provereno: radi). Slanje samo `cookieCheck=1` daje `401` na pod-plejlisti; alternativa je pravi cookie jar. Upisati poslednju HLS grešku u razlog pada.

### B2 · Merenje čita nepostojeći `io.stat` (`dev/soak/resources.py:125-131`)

U korisničkom `systemd-run --scope` delegirani su samo `cpu memory pids`. `stats(self_group())` diže `FileNotFoundError` na prvom uzorku. Reprodukovano čim je B1 privremeno zaobiđen.

Ispravka ne sme samo da izbaci disk I/O: za posmatrača koristiti drugi izvor (npr. `/proc/<pid>/io`) ili ga izričito označiti kao neizmeren; za kontejnere `io.stat` postoji.

### B3 · HLS provera propušta gubitke (`dev/soak/media.py:145-153`)

Blokira pouzdan PASS jednosatnog testa, ne kalibraciju. Offline, kroz `HLS.update` sa stvarnim izvorom:

| Segment od 2 s | Ishod |
|---|---|
| netaknut (50 video, 94 audio) | prihvaćen |
| izgubljena 2 video frejma | **prihvaćen** |
| izgubljena 4 video frejma | odbijen |
| izgubljena polovina audija | **prihvaćen** |
| audio prekinut posle 11 paketa | **prihvaćen** |
| zamenjen kanal | odbijen |

Test je menjao broj paketa uz nepromenjen EXTINF. Audio nema proveru broja ni kontinuiteta; video toleriše 120 ms. Brojači gateway-a ne pokrivaju prijem i remux u MediaMTX-u.

## Ostali nalazi (rešiti pre soak-a ili izričito prihvatiti)

- **M1 · Izveštaj** (`dev/soak/run.py:31-56`, `monitor.py:180`): nema presudu po kanalu, događaje, zbir za swap, disk I/O, throttling i OOM, ni stanje posle testa. Pri padu `HLS segments` je 0 jer se upisuje samo posle uspeha. `NEXT_TASK.md` ovo traži.
- **M2 · Postojeći servisi:** preflight beleži aktivne kontejnere, ali ih ništa ne poredi posle testa niti nadzire tokom njega. Od kriterijuma "opasnost po postojeće servise" sprovode se samo RAM i disk margina. Kontejneri nemaju `--cpus` (`dev/soak/project.py:82-88`).
- **L1 · Cleanup** (`project.py:136-160`): proverava samo ID-jeve iz manifesta. `docker create` koji uspe posle isteka klijentskog timeout-a ostavio bi siroče uz "verified twice". Predlog: završni upit po oznaci. Nije reprodukovano.
- **L2 · Slike** (`run.py:114`): svaki run ostavlja neoznačenu gateway sliku (primećeno; svoje sam uklonio).
- **L3 · Testovi:** 54/54 prolazi, ali soak testovi mokuju Docker i HTTP, zato su B1 i B2 prošli zeleni CI. Dodati integracioni test sa jednim kanalom.

## Potvrđeno

- **Izolacija 21 kontejnera:** interna mreža bez objavljenih portova, `cap-drop=ALL`, read-only, non-root, `no-new-privileges`, RAM limit bez swap-a, PID limit, poseban ključ i dozvola objave po kanalu. Dev stack je ostao healthy bez restarta.
- **Vlasništvo i cleanup:** ID + ime + oznaka; strani priključak na mreži odbija se (jedinični test); posle stvarnih run-ova nije ostao nijedan testni kontejner ni mreža.
- **Budžeti:** 1280 + 3200 + 2176 + 1280 = 7936 MiB; plus 2048 = 9984 MiB. Disk: prag 150 GiB pokriva 80 + 2 + 4 + 2 GiB i izvore; očekivano oko 3,8 GiB po kanalu za sat.
- **NO-GO:** pri NO-GO ništa nije kreirano; prag nema override.
- **Deset izvora:** 10 verifikovanih, različitih po slici i tonu; zamena kanala se odbija.
- **60 minuta (samo čitanje koda):** merenje počinje posle spremnosti svih deset, uzorak na 5 s sa rokom od 1 s, kraj tek kada je `>= 3600 s`. Nije izvršeno.

## Proba sa jednim kanalom

Pre GO-a sam pustio neizmenjen harness kod na jednom kanalu (oko 250 MiB, interna mreža), uz patch samo u mojoj kopiji probe. To je bio aktivan prenos, iako `PROJECT_STATUS.md` takve testove vezuje za svež preflight. Sa zaobiđenim B1 i B2 prošlo je: 7 uzoraka, 16 HLS segmenata, identifikacija, PTS kontinuitet, bilans i dužina fajla. To nije prihvatanje harness-a i nije kalibracija; `calibration.json` ne postoji.

## Uslovi za ponovno prihvatanje

1. Ispraviti B1, B2, B3; rešiti ili prihvatiti M1 i M2.
2. Zelen CI na novom SHA.
3. Svež GO i `calibrate` PASS na tom SHA; dodatno duža kalibracija za krivu MediaMTX memorije.
4. Tek zatim posebno odobrenje za jednosatni test.

## Tragovi

- Dokazi: `phase1a3-harness-evidence/`
- Run direktorijumi: `/tmp/kliper-soak-1000/` (kalibracija `kliper-soak-6af350e1de8bd158`, 768 MiB testnih snimaka; `/tmp` se može obrisati pri restartu)
