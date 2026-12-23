# 3. API ugovor za LAB-0A: šest potvrđenih GET endpointa

Skup je potvrđen. **Ne implementiraju se dodatne REST rute**, a probe nikad ne traži ni jednu drugu GET rutu (test `test_only_the_six_confirmed_get_routes_are_ever_read`).

## 4. Endpointi

| # | Ruta | Auth | Telo |
|---|---|---|---|
| 1 | `GET /health/live` | ne | `{"status":"ok"}` |
| 2 | `GET /health/ready` | ne | `{"status":"ready"}`; 503 ako baza ili skup migracija nisu spremni |
| 3 | `GET /api/v1/channels` | `monitor` | lista `Channel`, **svi** slotovi |
| 4 | `GET /api/v1/channels/{channel_id}` | `monitor` | `Channel`, zaglavlje `ETag` = `"<revision>"` |
| 5 | `GET /api/v1/channels/{channel_id}/status` | `monitor` | `Status` |
| 6 | `GET /api/v1/channels/{channel_id}/telemetry` | `monitor` | `{"available":false,"reason":"supervisor_not_connected"}` |

**Telemetry nisu metrike Gateway-a.** U ovoj verziji ruta uvek vraća gornji odgovor, jer supervisor ne dostavlja posmatranja (`Telemetry` je konstanta u kodu). `available=false` znači „nema telemetrije“, nikad nulu bitrate-a ili gubitaka, i ne sme se prikazati kao zdravlje kanala. Probe zahteva tačno taj odgovor; svaki drugi (npr. `available=true`) je neuspeh `telemetry/contract`, dok se ugovor ne revidira.

## 5. Odgovori i šta se beleži

Primeri u [examples/](examples/) su **izlaz probe** nad pravom aplikacijom i PostgreSQL-om (lokalno, fixture sa dva kanala, bez gateway-a i bez gosta), u obliku **dozvoljenih polja**: skraćen `id` (8 znakova), `slot`, `revision`, `desired_state`, `mode`, `bind_host`, `bind_port`, `passphrase_configured`, polja statusa i verdikt. Oni **nisu** odgovori iz laboratorijskog gosta; ti se dobijaju tek u LAB-0A.

Ne beleži se: tokeni, passphrase, cela konfiguraciona tela (`name`, `remote_host`, `allowed_cidrs`, `*_stream_id`), playback URL-ovi i `session=` vrednosti. Test `test_nothing_secret_or_configuration_is_recorded` i `test_the_record_holds_only_allow_listed_fields` to proveravaju, a `test_the_token_never_appears_in_the_cli_outputs` proverava CLI izlaz.

Oblik stvarnog odgovora gosta u stanju `stopped`, iz dokaza Listener testa (20.12.2026): `stopped reliable=True quar=False age=4.0 inactive pid=0 lease=0` i, tokom rada, `observed_state=listening reliable=True process_health=healthy`.

## 6. Pravila OK, STALE i UNKNOWN

Engine sam odlučuje o pouzdanosti: status je pouzdan samo ako je posmatranje sveže (15 s), iz trenutne generacije, bez karantina i uz živu Authority sesiju. Inače daje `reliable=false`, `observed_state="unknown"`, `process_health="unknown"`.

**Tri strane iste stvari, koje se ne mešaju:**

1. **Verdikt API odgovora** (`classify`, samo nad VALIDNIM statusom):

| Uslov | Verdikt |
|---|---|
| `reliable=false` | **UNKNOWN**. Prikazati samo „nepoznato“. `last_confirmed_*` je istorija |
| `quarantined=true` | **UNKNOWN** (prednost ima nad starošću) |
| `reliable=true`, bez karantina, `age_seconds` ≤ 15 (granica je uključiva) | **OK** |
| `reliable=true`, bez karantina, `age_seconds` `null` ili > 15 | **STALE** (Engine tvrdi pouzdano, ali starost je van njegovog prozora) |

2. **Nevalidan odgovor nije nikakav verdikt.** Negativna ili nekonačna starost, nedostajuće ili višak polja, pogrešan tip, nepostojeći datum, nepoznato stanje ili protivrečna kombinacija prekidaju run i ne ulaze u brojanje. `classify` nije validator: poziva se tek posle `validate_status`.
3. **STALE prikaza Clipper klijenta** je zasebno pravilo klijenta: kad čitanje ne uspe (401, 403, 5xx, prekid veze), prikaz zadržava poslednji pouzdan podatak sa starošću i posle 15 s ga označava STALE. Kvar transporta se nikad ne pretvara u validan status. Ova probe staje na prvom neuspelom čitanju, pa tu putanju ne vidi.

- Odsustvo dokaza nije dokaz zaustavljenosti: dva uzastopna STALE/UNKNOWN ne postaju „stopped“.
- Čitanje na 5 s, nikad češće od 2 s. `exit_confirmed=true` je jedini dokaz da je proces završen.

## 5a. Stroga provera statusa (L-3)

`validate_status` odgovara stvarnom ugovoru paketa 2 (`Status` u `models.py`, migracije 003 do 005, `runtime_status`). Traži **sva** 17 polja i nijedno dodatno i tačno:

- `desired_state` `stopped` ili `running`; `source` `simulation`, `systemd` ili `none`; nikad `null`.
- `observed_state` iz skupa `unknown, stopped, listening, streaming, connecting, running, failed, orphaned`; `process_health` iz `unknown, inactive, exited, healthy, degraded`; nikad `null`. `last_confirmed_state` i `last_confirmed_health` iz istih skupova ili `null`.
- `reliable`, `quarantined`, `exit_confirmed` isključivo boolean (ne string, ne `null`).
- `runtime_generation`, `applied_revision`, `confirmed_generation`, `quarantine_generation` nenegativan ceo broj (ne boolean, ne razlomak) ili `null`; `age_seconds` konačan nenegativan broj ili `null` (NaN i beskonačno su nevalidni).
- `confirmed_at`, `quarantine_since`: stvarni RFC 3339 datum i vreme **sa vremenskom zonom** (`Z` ili `±HH:MM`), kalendarski ispravni (npr. `2026-02-30T27:01:00Z`, `2027-02-29…`, sat 24, minut 60 nisu), do 6 decimala sekunde, ili `null`. Datum bez zone je nevalidan.
- `quarantine_reason` string ili `null`.
- Doslednost (kako Engine gradi status): `reliable` ne sme biti pod karantinom ni sa `unknown` stanjem ili zdravljem; nepouzdan status ima `process_health=unknown`, `observed_state` `unknown` (ili `orphaned` pod karantinom), bez `exit_confirmed` i bez `applied_revision`; karantin traži razlog.

**Bez implicitne jednakosti (L-3a).** Svako poređenje podataka iz odgovora ide kroz `strict_equal`: tipovi moraju biti identični do dna (`0`, `0.0`, `"false"`, `null`, `[]` nisu `false`; `1` nije `true`; `1` nije `1.0`). Telemetrija je tačno `{"available": false, "reason": "supervisor_not_connected"}` sa pravim JSON boolean-om, istim ključevima i bez dodatnih; isto važi za stabilne podatke kanala (konfiguracija se poredi strogo), identitet slota 01 i dokumentovana tela `live` i `ready`.

**Tela očekivanih odbijanja (L-3b).** Kod statusa nije dovoljan. Očekivano odbijanje mora nositi tačno telo iz paketa 2 (`app.py`, `request_guard.py`): 401 `{"detail":"Authentication required"}`, 403 `{"detail":"Management permission required"}`, 404 `{"detail":"Channel not found"}`, 422 `{"detail":"Invalid request configuration"}`, a 405 za `DELETE` (samo fixture) `{"detail":"Method Not Allowed"}`. **Napomena o 405:** to očekivanje proizlazi iz zaključanih verzija FastAPI 0.128.0 i Starlette 0.50.0 (okvir sam odgovara na metod koji ruta ne definiše; DELETE nije deklarisan, a zamrznuti OpenAPI nema 405). Nije eksplicitna garancija produkcionog aplikacionog API ugovora paketa 2, već opažanje na zaključanim verzijama, proveravano samo u lokalnom fixture-u (DELETE se nikad ne šalje kroz stvarni transport). Prazno, nečitljivo, drugačije ili prošireno telo prekida run bez ijednog daljeg zahteva. Nema izuzetaka za prazna tela. Poll nema negativnih poziva.

Vrednosti se ne porede između očitavanja. Proverava se status ugrađen u listu i u svaki kanal, ne samo ruta `/status`. **Nevalidan status se ne objavljuje:** pri neuspehu `summary` i `examples` ostaju bez statusa.

**Jedna kapija za svaki zahtev.** I jednokratni run i monitoring šalju sve preko iste sesije. Posle bilo kog neočekivanog koda (prvo 503), preusmerenja, greške transporta, praznog ili neispravnog odgovora, ili neuspele provere sesija se zatvara i **nijedan dalji zahtev se ne šalje**, čak ni ako ga pozivalac traži. Test `test_l3_after_any_fault_no_request_follows_in_the_single_run_and_in_the_monitoring` meri broj zahteva koje je Engine video posle neispravnog odgovora: 0, u oba režima, za 11 vrsta kvara. **Sesija se trajno zatvara posle svakog neuspešnog izvršenja (3A.1.10).** `run()` i `poll()` zatvaraju sesiju na jednom mestu, pri povratku, čim rezultat nije uspešan, bez obzira na putanju kojom se do neuspeha stiglo (prazan 200 za `live` i `ready`, loš ETag, nevalidna telemetrija, bilo koja druga semantička provera, greška transporta, neočekivan HTTP odgovor) i na neočekivanu grešku. Vraćen rezultat nosi tu sesiju (`result.session`), `closed=true`, a eksplicitan naknadni `request` ili `read` podiže `Halt` bez poziva transporta. Testovi ne zatvaraju sesiju ručno.

**Neočekivan negativan odgovor takođe zatvara sesiju (3A.1.8).** Svaki odgovor koji nije tačno očekivani kod sa tačnim dokumentovanim telom za taj kod beleži se kao neuspeh i odmah prekida run, nezavisno od toga da li se primljeni kod poklapa sa očekivanim (npr. 403 umesto 401, bilo sa praznim, nečitljivim, nevalidnim ili strukturno pogrešnim telom, bilo čak i sa ispravnim telom za 403). Run.http ima jedan izlaz koji dozvoljava nastavak: očekivan kod i tačno telo. Nema „običnog neslaganja koje se beleži i nastavlja“. Matrica testova: očekivani i neočekivani kodovi (401, 403, 404, 405, 422, 200, 500, 302, bez odgovora) × telo (prazno, nečitljivo, nevalidan JSON, pogrešan tip, pogrešna struktura, ispravno za taj kod) za run (live i fixture) i za svako čitanje u monitoringu: svi FAIL, 0 naknadnih zahteva.

**Završni dokaz (L-2).** I run i monitoring završavaju istom proverom (`verify_all`): `live` i `ready` 200 sa dokumentovanim telom (prazno ili drugačije telo je neuspeh), lista sa **jedinstvenim `id` i jedinstvenim `slot`**, svaki kanal po `id` sa ETag-om koji imenuje reviziju, stabilni podaci jednaki početnim, svaki ugrađen status validan. ETag koji se promeni uz identično telo je neuspeh. Bez uspešnog završnog dokaza nema PASS, ni u jednom režimu. Isto se radi na početku i (monitoring) najmanje svakih 60 s.

## 6a. Stabilne naspram dinamičkih vrednosti u probi

| Grupa | Polja | Šta probe radi |
|---|---|---|
| **Stabilno** | `id`, `slot`, `revision`, `passphrase_configured`, `desired_state`, cela `configuration`, `ETag` | poredi pre i posle svih proba, za **svaki** kanal; svaka razlika je neuspeh |
| **Dinamičko** | `observed_state`, `process_health`, `source`, `reliable`, `quarantined`, `exit_confirmed`, `age_seconds`, `runtime_generation`, `applied_revision`, `confirmed_*`, `quarantine_*` | samo tip i opseg; nikad se ne porede, jer se legitimno menjaju između čitanja |

**Monitoring zatvara u slučaju greške (L-2).** Stabilni podaci svih kanala (lista i po `id`), ETag koji imenuje reviziju, stroga ispravnost svakog statusa te `live` i `ready` 200 dokazuju se na početku, najmanje svakih 60 s i **još jednom na samom kraju**. Run je prolaz samo ako je završni dokaz napravljen (`final_verified`). Promena stabilnih podataka ili ETag-a, odgovor liste koji se ne slaže sa kanalom, ili nemogućnost završne provere (veza pukla) prekida run odmah i daje neuspeh. Promena u poslednjim sekundama, posle poslednje minutne provere, hvata se završnom proverom.

Test `test_a_correct_engine_passes_with_changing_dynamic_values` to dokazuje (starost, stanje i vremena se menjaju, probe prolazi). **HTTP 200/403/401 nije dokaz nepromenjenog stanja:** testovi `test_a_refusal_that_still_changed_the_configuration_is_caught` i `..._bumped_the_revision_...` koriste server koji tačno odbija sa 403, a ipak menja stanje, i probe ga hvata. Na pravoj bazi se dodatno uporedi broj redova u `channels`, `lifecycle.operations` i `lifecycle.snapshots` pre i posle.

## 7. Matrica HTTP odgovora

Izvršeno lokalno u **fixture** režimu: svih 40 obaveznih provera (21 čitanja + 19 negativnih probi upravljačkih ruta), 40/40 izvršeno. U stvarnom zajedničkom testu radi samo **live** režim (21 provera, samo GET; vidi [04](04-lab0a-test-plan.md#1-dva-odvojena-testa)) ([matrix.json](examples/matrix.json), [summary.json](examples/summary.json), [log](evidence/test-clipper-lab0a.log)). Ćelije sa † važe po kodu, jer je `identify` prva zavisnost svake rute, i nisu posebno probane.

| Zahtev | Bez tokena | Pogrešan token | `monitor` |
|---|---|---|---|
| `GET /health/live` | **200 (obavezno)** | 200 | 200 |
| `GET /health/ready` | **200 (obavezno za preflight)**; 503 je neuspeh preflight-a | isto | isto |
| `GET /api/v1/channels` | 401 | 401 | 200 |
| `GET .../{id}`, `/status`, `/telemetry` | 401 | 401† (status) | 200 |
| isti, nepoznat UUID | 401† | 401† | **404** |
| isti, neispravan UUID | 401† | 401† | **422** |
| `POST /api/v1/channels` | 401 | 401 | **403** |
| `PUT`/`PATCH .../configuration` | 401 | 401 | **403** |
| `POST .../start`, `/stop`, `/restart` | 401 | 401 | **403** |
| `DELETE .../{id}` | n/a | n/a | **403 ili 405** |

503 se ne računa kao „očekivani“ uspeh nikad: u probi je 503 za `ready` neuspeh preflight-a i run staje bez ijednog daljeg zahteva (`test_preflight_requires_200_for_live_and_ready_and_stops_there`). 503 se proverava samo posebnim negativnim testom sa nedostupnom bazom (`test_ready_is_503_when_the_database_is_unreachable_and_the_preflight_fails`), gde se dokazuje i da `live` ostaje 200 i da lista daje 503.

## 8. Negativne autorizacione probe mutacija (samo lokalni fixture)

**Ne šalju se stvarnom gostu.** `mode="fixture"` postoji samo u lokalnim regresionim testovima; komandna linija dostiže samo `live`.

Šest mutirajućih ruta × tri identiteta (`monitor`, bez tokena, pogrešan token) plus DELETE. Ni jedna mutacija se ne šalje tokenom koji sme da menja. Prolaz znači: ispravni kodovi **i** nepromenjeni stabilni podaci svih kanala **i** nepromenjen `ETag`. Na pravoj bazi još: isti broj kanala, operacija i snimaka.

## 9. Šta probe zahteva da bi bila uspešna

1. preflight 200/200 (inače staje); 2. slot 01 tačno jednom, ispravan UUID, jedinstven, identitet po planu (i opcioni `--channel-id`); 3. sve obavezne provere režima (live 21, fixture 40) **izvršene** (neizvršena je neuspeh, ne preskakanje); 4. stabilni podaci identični pre i posle; 5. status samo po tipu; 6. telemetry tačan ugovor. Izlaz 0 samo ako su svi ispunjeni. Ovo je **tehničko izvršenje**; kriterijumi prihvatanja monitoringa su zaseban rezultat ([04](04-lab0a-test-plan.md#3-izvršenje-i-predloženi-kriterijumi-prihvatanja)).
