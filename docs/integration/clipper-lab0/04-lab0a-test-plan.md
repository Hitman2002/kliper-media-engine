# 4. Izvršni plan LAB-0A: termin od 60 minuta, redosled, prekid, čišćenje i blokade

Plan, nije izvršen. Dogovoren je sa Clipper timom. Slot 01 je `stopped` tokom celog testa: **bez REST Start-a, bez izvora, bez playback-a.** LAB-0A ne zavisi od F2, F3, PR #23 ni paketa 3: šest ruta postoji u kodu koji je već instaliran u VM-u (paket 2). Postojeći REST API se ne menja.

## 1. Dva odvojena testa

| | Lokalna regresiona matrica | Stvarni zajednički LAB-0A test |
|---|---|---|
| Gde | izolovani lokalni fixture: prava aplikacija + PostgreSQL, i skriptovani Engine | laboratorijski gost, kad blokacije iz odeljka 6 budu zatvorene |
| Probe | `mode="fixture"`: **40 provera** (21 čitanja + 19 negativnih probi upravljačkih ruta) | `mode="live"` (jedini koji komandna linija dostiže): **21 provera**, samo GET |
| Šta šalje | GET, POST, PUT, PATCH, DELETE sa tokenima koji ne smeju da menjaju | **isključivo šest dogovorenih GET ruta**, i dva poziva sa nepoznatim i neispravnim UUID-om na istim rutama |
| Status | izvršeno lokalno (31 test, evidence log) | planirano, nije izvršeno |

Negativne probe upravljačkih ruta (`POST /channels`, `PUT`/`PATCH .../configuration`, `start`, `stop`, `restart`, `DELETE`) **nikad ne idu ka stvarnom gostu**: komandna linija nema način da ih pošalje, a test `test_the_joint_test_mode_sends_only_the_six_confirmed_get_routes` dokazuje da `live` šalje samo GET.

## 2. Termin: 60 minuta

| Faza | Trajanje | Sadržaj |
|---|---|---|
| Preflight | 15 min | hashevi i manifest (odeljak 4), stanje gosta, mrežne provere, razmena potvrde da je rotacija završena |
| Komunikacija | 15 min | jedan `probe` (21 provera), pa Clipper klijent čita šest ruta svojim kodom; pogrešan token jednom (401 se prikazuje kao greška čitanja) |
| Kontinuirani monitoring | 20 min | `probe --poll-seconds 1200 --interval 5`: status i telemetry svakih 5 s, jednom u minuti live, ready, lista i kanal |
| Zatvaranje | 10 min | uklanjanje privremenog unosa, povratak mreže, završna provera gosta, potpis manifesta |

Prekoračenje faze nije razlog za produženje: ostatak se zatvara (zatvaranje ima prednost), a test se ponavlja u novom terminu.

## 3. Izvršenje i predloženi kriterijumi prihvatanja

Dva **odvojena** rezultata. Prvi je da li je kampanja tehnički izvedena, drugi da li njena očitavanja ispunjavaju kriterijume kvaliteta. Probe ih prijavljuje zasebno (`summary.json`: `execution` i `acceptance`).

**Tehničko izvršenje** (izlaz probe 0 ili 1): svi odgovori 200 (bilo koji drugi kod, prvo 503, prekida odmah i bez daljeg zahteva), svaki status strogo ispravan ([03, 5a](03-api-ugovor.md#5a-stroga-provera-statusa-l-3)), stabilni podaci i ETag svih kanala dokazani na početku, najmanje svakih 60 s i **završnim dokazom** (bez njega nije prolaz), jedinstveni `id` i `slot` u svakoj listi, `id` slota 01 nepromenjen, telemetry tačno `available=false`, `supervisor_not_connected` (ovo **nisu** metrike Gateway-a). Transport: tačno `http://127.0.0.1:18181`, samo GET šest ruta, bez preusmerenja i proksija ([02, 1.3](02-mreza-i-identiteti.md#13-transport-l-1)).

**Predloženi kriterijumi prihvatanja (NISU formalno prihvaćeni, čekaju bilateralnu potvrdu obe strane):** najmanje 95 % OK očitavanja i najviše dva uzastopna ne-OK očitavanja (STALE i UNKNOWN se broje kao ne-OK). Procenat se računa tačno, bez zaokruživanja (`100·OK ≥ 95·očitavanja`). Procenjuju se samo kad je izvršenje uspelo; neuspelo izvršenje se ne ocenjuje. Izlaz probe ih ne koristi (izlaz 0 znači izvršenje), a ispis uvek nosi oznaku „unconfirmed“.

**Virtuelnih 20 minuta (simulirani sat, skriptovani Engine, 241 očitavanje, 22 dokaza, 592 zahteva):** sva četiri scenarija nezavisne revizije su tehnički izvršena (`final_verified`), a predlog daje:

| Scenario | OK / UNKNOWN / STALE | OK % | Najduži ne-OK | Izvršenje | Predlog (nepotvrđen) |
|---|---|---:|---:|---|---|
| Autor | 121 / 120 / 0 | 50,21 | 12 | PASS | ne ispunjava |
| Pozitivna granica | 229 / 12 / 0 | 95,02 | 1 | PASS | ispunjava |
| Ispod 95 % | 228 / 13 / 0 | 94,61 | 1 | PASS | ne ispunjava |
| Tri uzastopna | 238 / 3 / 0 | 98,76 | 3 | PASS | ne ispunjava |

([campaign-scenarios.json](examples/campaign-scenarios.json); `test_the_four_independent_scenarios_separate_execution_from_the_proposal`.)

## 4. Zajednički manifest

[manifest.template.json](manifest.template.json) popunjavaju obe strane na početku termina: verzije i hashevi **stvarno instaliranog** paketa 2 (paket, `worker.py`, `slot_authority.py`, `lab_service.py`, ELF, rootfs, MediaMTX, hash diska pre), Clipper verzija, commit i hash build-a, hash probe i klijentske konfiguracije, `id8` slota 01, potvrda rotacije. Instalirane vrednosti se čitaju iz gosta (konzola), pa se porede sa očekivanim; razlika je prekid (odeljak 5). Bez tokena, digesta i lozinki.

## 5. Redosled

| Korak | Radnja | Vrsta | Prihvatanje |
|---|---|---|---|
| R0 | **Rotacija lozinke gosta (SEC-INC-LAB-1) završena lokalno preko konzole, pre svakog mrežnog pristupa.** Potvrda upisana u manifest sa vremenom | C | potvrda postoji pre koraka P3 |
| P1 | Domaćin: slobodni TCP 18181 i UDP 11020–11029, `qemu-img check`, kopija i hash diska | A | slobodni, zapisano |
| P2 | Boot gosta (odobren), konzola: hashevi u manifest, `AUTO_RECOVERY=False`, šest servisa active bez restarta, `ready`, `stopped`, zakup 0, 0 operacija, UDP 12020 slobodan | B | sve jednako očekivanom |
| P3 | Omogućavanje mrežnog pristupa **tek posle R0**: dodavanje `clipper-lab0` (`monitor`) i restart samo `kliper-api`, mrežne provere | C | API `ready`, `ss -ltn` kako treba |
| K | Komunikacija (odeljak 2) | A | `probe` izlaz 0, `summary.json` `mode=live`, `missing=[]` |
| M | Monitoring 20 min (odeljak 3) | A | `poll-summary.json` `ok=true` |
| Z | Zatvaranje po [kriterijumima](02-mreza-i-identiteti.md#16-kriterijumi-zatvaranja-laboratorijskog-pristupa): uklanjanje unosa i restart, povratak `-nic none`, nema nove operacije ni snimka, zakup 0, hash diska, potpis | C | (a) do (f) |

Redosled je uslov: **rotacija se završava pre omogućavanja mrežnog pristupa**; bez R0 se P3 ne izvodi.

## 6. Namerno zaustavljanje supervisora

**Nije deo osnovnog zajedničkog LAB-0A testa.** Zastarelost se dokazuje lokalnim testovima pravila OK/STALE/UNKNOWN. Ako se kasnije želi stvarna proba, to je poseban test sa posebnim odobrenjem (menja stanje gosta, kategorija C).

## 7. Kriterijumi prekida (odmah, bez ponavljanja)

Hash se ne poklapa ili `AUTO_RECOVERY` nije `False`; probe izlazi različito od 0; stabilni podaci se promene ili nastane operacija, snimak ili zakup; `monitor` dobije 403 na GET; token ili digest se nađe u izlazu, logu ili poruci; gateway nije `stopped` ili je UDP 12020 zauzet; pokušaj mreže izvan `127.0.0.1:18181`. Posle prekida: zatvaranje (Z), izlaz se čuva, ništa se ne ponavlja bez novog odobrenja.

## 8. Stvarne blokade LAB-0A (sve moraju biti zatvorene, svaka posebnim odobrenjem)

| Blokada | Stanje |
|---|---|
| B1 nezavisno prihvatanje PR #28 | otvoreno |
| B2 rotacija lozinke gosta (SEC-INC-LAB-1), lokalno preko konzole | otvoreno, mora pre mreže |
| B3 prihvaćen zaseban mrežni plan ([02](02-mreza-i-identiteti.md)) i odobren mrežni paket sa `check/apply/rollback` | otvoreno, paket ne postoji |
| B4 odobren boot VM-a, uz kopiju diska i hash | otvoreno |
| B5 Clipper strana poslala SHA-256 digest tokena kanalom koji vlasnik odredi | otvoreno |
| B6 popunjen i potpisan manifest (odeljak 4) | otvoreno |

## 9. Otvoreni nalazi koji LAB-0A NE blokiraju

Ostaju otvoreni i vode se odvojeno: PR11-GW-1 i B2-LAB-1 (Start i produkcija), N-1, PR #18 (T-1), PR #27 (paket 3, Caller profil), F2, F3, PR #23 (DVR i admin frontend), LAB-0B. LAB-0A ne koristi Start, Gateway metrike, DVR ni playback.

## 10. Izvršeno ovde i planirano

Izvršeno lokalno, bez VM-a i gosta: `test_clipper_lab0a.py`, 95 testova nad pravom aplikacijom i PostgreSQL-om i skriptovanim Engine-om (fixture matrica 40/40, `live` 21/21, 20 min monitoringa na simuliranom satu, pravi HTTP transport prema pravom Engine-u, reprodukcije L-1 do L-3). Planirano, nije izvršeno: sve iz odeljaka 2 i 5.
