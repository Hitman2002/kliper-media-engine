# 7. Bilateralni runbook: prvi zajednički LAB-0A termin (60 minuta)

**Nacrt. Ne izvršava se dok B2–B6 ([08](08-b2-b6-preduslovi.md)) nisu zatvoreni i dok se oba tima ne dogovore o terminu.** Bez Start-a, kanala, SRT signala i playback-a. Slot 01 ostaje `stopped`. Šest GET ruta, polling 5 s, svežina 15 s, OK/UNKNOWN/STALE iz [03, 6](../03-api-ugovor.md#6-pravila-ok-stale-i-unknown), neposredan prekid na nevalidnom odgovoru iz [03, 5a](../03-api-ugovor.md#5a-stroga-provera-statusa-l-3).

> **Kriterijumi 95 % OK i najviše dva uzastopna ne-OK očitavanja su PREDLOŽENI. Nijedna strana ih još formalno nije prihvatila.** Do bilateralne potvrde (upisane u manifest pre termina) rezultat termina je tehničko izvršenje plus izmerene vrednosti, ne "prolaz/pad" prema pragu.

## Uloge

| Oznaka | Strana | Radi |
|---|---|---|
| V | vlasnik Engine-a (konzola gosta, domaćin VM-a) | sve izmene gosta i QEMU-a, zapisnik |
| C | Clipper Quick | klijent/adapter, digest tokena, probe na svojoj strani |
| R | nezavisni posmatrač (opciono) | prati zapisnik |

## Pre termina (redosled je uslov, N1)

| # | Šta | Ko | Dokaz | Zaustavlja sledeći korak ako |
|---|---|---|---|---|
| 1 | **B2** rotacija lozinke gosta, lokalno preko konzole | V | vreme `rotation.done_at_utc` (bez vrednosti i bez hasha) | nije završena |
| 2 | **B4** odobren boot **bez mreže** (`-nic none`), `qemu-img check`, kopija i hash diska | V | `disk_sha256_before` | boot bez B4 |
| 3 | Čitanje sa konzole (kategorija B): hashevi šest fajlova, `AUTO_RECOVERY`, šest servisa, `ready`, slot 01 `stopped`, **pun UUID slota 01**, `ss -ltn`, `nft list ruleset` (početni snimak) | V | izlazi + njihovi SHA-256 | bilo šta ≠ očekivanom |
| 4 | **B5** token generiše Clipper (0600), šalje samo digest; `check token-entry`, `check token-file` (Clipper na svom domaćinu) | C | izlazi provera | digest kratak, duplikat, fajl nije 0600 |
| 5 | Clipper adapter konfiguracija sa tim jednim UUID-om; `check adapter`, `check identity manifest.json adapter.json uuid.txt` | C, V | izlaz 0 | UUID se ne poklapa |
| 6 | Manifest `draft`: `check manifest --stage draft` = 0 (jedan hash sonde na obe strane, pun commit, faze 15/15/20/10, vezivanje za pregledani paket: `package.git_commit`, `package.inventory_sha256`, `package.approval_ref`) | V, C | izlaz 0 | bilo koja kontradikcija |
| 7 | **B6** potpis: svaka strana potpisuje `statement_sha256` (SHA-256 sadržaja) a drugu stranu identifikuje nezavisno (`identity_confirmed_by`); `check manifest --stage consent` = 0 | V, C | potpisan manifest | potpis pre rotacije, posle početka prozora, drugačiji sadržaj, neidentifikovan potpisnik |
| 8 | **B3** pisano odobrenje primene; `LAB0A_APPROVAL_REF` = `package.approval_ref`, `LAB0A_REVIEWED_COMMIT` = `package.git_commit`, `LAB0A_INVENTORY_SHA` = `package.inventory_sha256`, `LAB0A_PACKAGE_SHA` = `package.rendered_sha256` (SHA-256 `rendered/SHA256SUMS`); `check inventory PACKAGE-SHA256SUMS --root .` = 0 na isporučenom stablu | vlasnik | odobrenje | isporuka ≠ odobrenom SHA |

Tek tada se zakazuje prozor. Mreža se **ne** omogućava dok koraci 1–8 nisu zatvoreni; planirano vreme (`window.*`) nikad nije stvaran događaj.

## Vremenska linija prozora

| Min | Faza | Korak | Ko | Dokaz | Prekid ako |
|---|---|---|---|---|---|
| 0–15 | Preflight | P0–P10 iz [06](06-preflight-i-verifikacija-builda.md) ponovo (stanje se nije promenilo od pre termina); zatim, svaka stavka posebno (kat. C): novi start VM-a sa `qemu-net-apply.args`, `guest-apply.sh --apply`, `guest-identity-add.sh --apply`; **tek tada** se upisuje `rotation.network_enabled_at_utc`; `check guest-listeners/host-ports/nft --phase during` | V | izlazi provera, hash `ss`/`nft` izlaza | bilo koja provera ≠ 0, `REVIEW` nft, hash ≠ očekivanom |
| 15–30 | Komunikacija | C pokreće `probe` u režimu `live` (21 provera); jednom pogrešan token → 401 prikazan kao greška čitanja; Clipper klijent čita šest ruta svojim kodom | C, V | `summary.json mode=live missing=[]` | izlaz probe ≠ 0, 403 na GET za `monitor`, zahtev izvan šest GET ruta |
| 30–50 | Monitoring | `probe --poll-seconds 1200 --interval 5`; V na konzoli samo posmatra | C, V | `poll-summary.json` (`execution` i `acceptance` odvojeno) | nevalidan odgovor, 503, prekid veze → odmah prekid, bez ponavljanja |
| 50–60 | Zatvaranje | redosled iz [06, 3](06-preflight-i-verifikacija-builda.md#3-rollback-i-zatvaranje-pristupa-dogovoreni-redosled-i-dokazi-n4): identitet uklonjen → API ponovo učitan → Clipper dokazuje 401 starim tokenom dok put još postoji → token uništen → jedinice i pravila uklonjeni → VM zaustavljen → `-nic none` → host/gost/ruleset/disk dokazi; `check closure`; `check manifest --stage record` | V, C | `closure.json` | — (zatvaranje ima prednost) |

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
