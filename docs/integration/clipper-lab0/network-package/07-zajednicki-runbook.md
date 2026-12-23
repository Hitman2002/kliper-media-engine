# 7. Bilateralni runbook: prvi zajednički LAB-0A termin (60 minuta)

**Nacrt. Ne izvršava se dok B2–B6 ([08](08-b2-b6-preduslovi.md)) nisu zatvoreni i dok se oba tima ne dogovore o terminu.** Bez Start-a, kanala, SRT signala i playback-a. Slot 01 ostaje `stopped`. Šest GET ruta, polling 5 s, svežina 15 s, OK/UNKNOWN/STALE iz [03, 6](../03-api-ugovor.md#6-pravila-ok-stale-i-unknown), neposredan prekid na nevalidnom odgovoru iz [03, 5a](../03-api-ugovor.md#5a-stroga-provera-statusa-l-3).

> **Kriterijumi 95 % OK i najviše dva uzastopna ne-OK očitavanja su PREDLOŽENI. Nijedna strana ih još formalno nije prihvatila.** Do bilateralne potvrde (upisane u manifest pre termina) rezultat termina je tehničko izvršenje plus izmerene vrednosti, ne "prolaz/pad" prema pragu.

## Uloge

| Oznaka | Strana | Radi |
|---|---|---|
| V | vlasnik Engine-a (konzola gosta, domaćin VM-a) | sve izmene gosta i QEMU-a, zapisnik |
| C | Clipper Quick | klijent/adapter, digest tokena, probe na svojoj strani |
| R | nezavisni posmatrač (opciono) | prati zapisnik |

## Vremenska linija

| Min | Faza | Korak | Ko | Dokaz | Prekid ako |
|---|---|---|---|---|---|
| T−N | pre termina | B2–B6 zatvoreni i upisani; `check manifest` bez `signed_off_by` daje samo očekivane praznine | V, C | [08](08-b2-b6-preduslovi.md) | bilo koji B otvoren |
| 0–15 | Preflight | P0–P10 iz [06](06-preflight-i-verifikacija-builda.md); manifest popunjen i potpisan; **rotacija završena pre mreže**; zatim (kat. C) novi start VM-a sa `qemu-net-apply.args`, `guest-apply.sh --apply`, unos `clipper-lab0` + restart samo `kliper-api`; `check guest-listeners --phase during`, `check host-ports --phase during`, `check nft --phase during` | V, C | zapisnik, izlazi provera | bilo koja provera ≠ 0, hash ≠ očekivanom, `AUTO_RECOVERY≠False`, UDP 12020 zauzet |
| 15–30 | Komunikacija | C pokreće `probe` u režimu `live` (21 provera), čita UUID slota 01 iz odgovora; V nezavisno čita isti `id` na konzoli; C konfiguriše adapter sa tim jednim UUID-om (`check adapter`); jednom pogrešan token → 401 prikazan kao greška čitanja; Clipper klijent čita šest ruta svojim kodom | V, C | `summary.json mode=live missing=[]`, `id8` jednak na obe strane | izlaz probe ≠ 0, 403 na GET za `monitor`, bilo koji zahtev izvan šest GET ruta |
| 30–50 | Monitoring | `probe --poll-seconds 1200 --interval 5`; V na konzoli samo posmatra (bez radnji) | C (probe), V (posmatra) | `poll-summary.json` (`execution` i `acceptance` odvojeno) | nevalidan odgovor, 503, prekid veze → odmah prekid, bez ponavljanja |
| 50–60 | Zatvaranje | [06, 3](06-preflight-i-verifikacija-builda.md#3-rollback-i-potpuno-zatvaranje-pristupa): rollback, `-nic none`, unos uklonjen, stari token 401, C uništava token, hash diska posle, `check closure`, potpis manifesta | V, C | šest kriterijuma a–f | — (zatvaranje ima prednost nad svim) |

## Pravila

- Prekoračenje faze ne produžava termin; zatvaranje ima prednost.
- Posle prekida: zatvaranje, izlaz se čuva, ništa se ne ponavlja bez novog odobrenja.
- Token se ne piše u poruke, logove, izlaz probe ni manifest; samo SHA-256 digest ide ka V kanalom koji V odredi, i ne objavljuje se u repozitorijumu ni PR-u.
- Ako se token pojavi bilo gde: odmah opoziv i poseban incident.
- Izlaz se pretražuje na token/digest pre objave. Objavljuju se samo dozvoljena polja (`id8`, bez konfiguracije drugih slotova).

## Izveštaj termina (oba tima)

1. Tehničko izvršenje (PASS/FAIL, broj očitavanja, `final_verified`).
2. Izmerene vrednosti: OK/UNKNOWN/STALE, procenat OK, najduži niz ne-OK.
3. Ocena prema **predloženim** kriterijumima, jasno označena "nepotvrđeno", osim ako su obe strane pre termina upisale prihvatanje u manifest.
4. Zapisnik zatvaranja (a–f).
