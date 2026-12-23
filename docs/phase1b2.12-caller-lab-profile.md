# Phase 1B.2.12 · izolovani SRT Gateway Caller lab profil

Status: **razvoj i priprema, draft PR.** Nema boot-a lab VM-a, novih ISO-a, primene paketa, REST Start-a, mrežnog pristupa ni rada na radnom serveru. Live Start za Caller i produkcija su **NO-GO** do nove odluke vlasnika. Prihvaćeni Listener profil nije funkcionalno menjan. [Test Listener-a](phase1b2.11-listener-test.md) se ne ponavlja.

## 1. Zašto poseban profil

Prihvaćeni plan SRT testova označava Caller na postojećem VM profilu kao NO-GO i traži: odvojene portove (lokalni bind i udaljeni izvor) na loopback-u, uska pravila, usklađen snapshot, backend i proveru Authority-ja, dokaz konekcije, tehničko ograničenje na **jedan pokušaj** i potvrdu podrške u prihvaćenom artefaktu. Postojeći profil je čvrsto Listener: backend, Authority SQL i nft pravila dozvoljavaju samo `127.0.0.1:12020` kao slušalac.

## 2. Dizajn

| Element | Listener (nepromenjen) | Caller (novo) |
|---|---|---|
| Gateway | sluša `127.0.0.1:12020` | vezuje lokalno `127.0.0.1:12020`, bira jednom `127.0.0.1:12021` |
| Sintetički izvor | FFmpeg Caller → `:12020` (`-stream_loop -1`) | FFmpeg **Listener** na `:12021`, jedan prolaz datoteke (bez petlje) |
| Snapshot | `mode=listener`, `allowed_cidrs=["127.0.0.1/32"]` | `mode=caller`, `remote_host=127.0.0.1`, `remote_port=12021`, `allowed_cidrs=[]`, `stream_id_policy=disabled`, bez tajne |
| Šablon | `lab/review/gateway-01.json` | `lab/review/caller/gateway-01-caller.json` (`reconnect_policy.max_attempts=1`) |
| nftables | `udp dport 12020` na `lo` | tačan par portova po smeru: `sport 12020→dport 12021` i `sport 12021→dport 12020`, samo `127.0.0.1`, uz isti uplink ka 10.63.1.1:8890 |
| Authority SQL | `eligible` samo Listener | migracija **007**: Listener **ili** tačno taj Caller |
| Systemd jedinica | `kliper-gw@.service`, `Restart=no` | ista, nepromenjena |

Dva porta su različita, pa Caller ne može da se poveže sam sa sobom ni sa tuđim portom iz opsega 12020–12029.

### Jedan unutrašnji pokušaj, bez automatskog retry-a

Gateway je dobio opcioni ključ `reconnect_policy.max_attempts` (1–1000). Bez ključa ponašanje je **identično ranijem** (beskonačan retry, pokriveno postojećim testovima). Sa `max_attempts=1`:

1. Jedan `srt_connect` (brojač `connect_attempts` u zdravlju broji **samo stvarno izvršene** pozive). Posle prekida veze ili neuspeha **nema drugog pokušaja**.
   - Ako lokalni UDP 12020 ne može da se veže, `srt_connect` se **ne poziva**: `connect_attempts` ostaje 0, `bind_failures` raste, stanje je `BindFailed` (događaj `bind_failed`), proces izlazi sa kodom 3 (završno stanje `Error`). Ograničen profil time potroši svoj jedan prolaz i ne dozvoljava drugi. To nikada nije uspešan Caller test: dokaz uspeha traži `connect_attempts=1`, primljene bajtove i jedan prihvat na izvoru.
2. Prelazi u terminalno stanje `Exhausted`, ponovo vezuje UDP 12020 (do **5 s** pokušaja na svakih 100 ms, jer se port posle zatvaranja poslednjeg soketa može kratko zadržati), drži proces živim i objavljuje heartbeat dok ne stigne SIGTERM (izlaz 0). Ako vezivanje ne uspe u tih 5 s, stanje je `BindFailed`, ne `Exhausted`. Time slot ostaje jedna proverljiva invokacija (Authority vidi vezan port i isti proces), a Stop ostaje isti kontrolisani put.
3. Ključ je odbijen pri učitavanju ako je 0, negativan, veći od 1000, nije ceo broj ili je u Listener režimu. `--check-health` ne prihvata `Exhausted` kao zdravo stanje.
4. Granica je svojstvo **šablona**. Backend (`_validate_caller`) sada poredi **ceo** instalacioni šablon sa fiksnim odobrenim profilom `CALLER_PROFILE` (tip i vrednost, ključ po ključ). Dozvoljena su samo tri polja koja snimak daje: `channel_id`, `configuration_revision`, `latency_ms`. Nepoznat, nedostajući ili izmenjen ključ (Stream ID `outgoing_stream_id="TEST"`, tajna, sink, `reconnect_policy`, `max_attempts` kao `true`/`1.0`, aktivacija...) odbija validaciju. Test prolazi svako pojedinačno polje i poredi repo šablon sa konstantom.

Podrazumevano stanje `unknown`/`listening` u supervisor-u za Caller znači „UDP 12020 vezan od strane jedine invokacije“, a ne „prihvata veze“. Mapiranje u API ostaje isto, pa zadržavamo ista imena. Prozor između zatvaranja soketa poslednjeg pokušaja i ponovnog vezivanja u `Exhausted` može trajati do 5 s (tipično nekoliko ms) i tada se može videti kao `unknown`. Isti obrazac važi i pri podizanju Listener-a.

### Zaštite koje ostaju

`AUTO_RECOVERY=False` (nije dirano), `Restart=no`, jedna invokacija preko brokera, `LIMIT=0.1`, `statement_timeout=80ms`, `jit=off`, `verified-artifact` i `channel.json` asertacije u jedinici, markeri, `LabGate`. Fajlovi paketa 2 (`worker.py`, `slot_authority.py`, `lab_service.py`) nisu menjani.

## 2a. Izbor mrežnog profila (`gateway.nft` naspram `gateway-caller.nft`)

Oba fajla definišu istu tabelu `inet kliper_slot`. Učitavanje drugog običnog fajla bi **dodalo** pravila, ne zamenilo ih, pa se profili ne smeju učitavati jedan preko drugog. Pravila izbora:

- Sveže podizanje namespace-a učitava tačno jedan fajl: Listener `gateway.nft` (nepromenjen, `sha256` pinovan u testu) ili Caller `gateway-caller.nft`. Podrazumevano ostaje Listener.
- Prelazak na živom namespace-u (samo dok je slot `stopped`) koristi `gateway-caller-switch.nft`, a povratak `gateway-listener-restore.nft`. Oba počinju sa `table inet kliper_slot` i `delete table inet kliper_slot`, pa jedna nft transakcija atomski menja tabelu. Pre prelaska `nft -c -f`.
- **N-24:** stanje konekcije (`ct state established,related`) se u Caller profilu prihvata samo na `uplink`. Na `lo` ga nema, jer bi tok zapamćen iz Listener profila (npr. 40111 ↔ 12020) posle zatvaranja soketa i zamene tabele i dalje bio „established“ i zaobišao par portova. Zamena tabele ne briše conntrack i to se ne koristi kao dokaz. Regresija ([izlaz](evidence/phase1b2.12/n24-conntrack.txt)): dvosmerni tok 40111↔12020 u Listener-u, zatvaranje, prelazak na Caller, isti par portova ponovo odbijen u oba smera, odobreni par 12020↔12021 radi, povratak Listener-a radi. Stara pravila padaju na koraku 5. Bez globalnog brisanja conntrack-a.
- Dokaz (test u privatnom namespace-u, pravi `nft`): Listener plan → ispis pravila → prelazak na Caller (samo par 12020↔12021 prolazi, Listener pravilo ne važi) → povratak → ispis pravila je **identičan** prvom. Listener `gateway.nft.in` je bajt-identičan prihvaćenom.

## 3. Izmenjeno

| Fajl | Izmena |
|---|---|
| `gateway/gateway.c` | `max_attempts`, `connect_attempts`, `Exhausted`, `hold_exhausted()` |
| `control_plane/systemd_backend.py` | Caller validacija (`_validate_caller`), `CALLER_TEMPLATE`; Listener putanja ista |
| `control_plane/migrations/007_caller_profile.sql` | `authority_state` sa dva fiksna profila |
| `lab/review/caller/` | šablon, nft, jedinica izvora |
| `lab/review/render.py` | `render.py NAME caller` (zaseban paket sa `gateway-caller.nft`, `-switch.nft`, `-listener-restore.nft`; Listener paket nepromenjen) |
| `lab/upgrade/caller/rollback-007.sql` | koordinisan povratak baze sa 007 na 006 (nije migracija), brave 1→2, okidač `caller_profile_guard` |
| `control_plane/database.py` `migrate` | uzima i lifecycle bravu 2 posle brave 1 |
| `lab/review/caller/gateway.nft.in` | stanje konekcije se prihvata samo na `uplink`, ne na `lo` (N-24) |
| `docs/first-live-procedure.md` | ispravke procedure iz revizije Listener testa |

## 4. Testovi

**Izvršeno lokalno** (isključivo moji kontejneri i mreža, bez diranja tuđih resursa):

| Test | Rezultat |
|---|---|
| `gateway/tests/test_caller_attempt_limit.py` (6): bez limita ostaje beskonačan retry, jedan poziv bez peer-a (nedostupan izvor) → `Exhausted`, jedan poziv pa prekid aktivnog izvora, **drugi peer se nikad ne zove**, **zauzet UDP port → `BindFailed`, `connect_attempts=0`, izlaz 3**, SIGTERM izlaz 0, nevažeći limiti odbijeni | 6/6 OK, takođe pod ASan/UBSan |
| Postojeći `test_gateway.py` (Listener i raniji Caller) sa novom slikom | 26 testova OK, 4 testa sa peer alatom pala samo na zastareloj lokalnoj peer slici, OK posle ponovne gradnje iz repoa |
| `control_plane/tests/test_caller_profile.py` (13): jedan Start sa pregledanom konfiguracijom, `eligible` samo za Caller, SQL odbija druge portove/hostove i kad se backend zaobiđe, backend odbija sve druge snapshot-e, **svaku pojedinačnu izmenu, dodati ili uklonjeni ključ šablona (uključujući `outgoing_stream_id="TEST"`)**, Listener nepromenjen, nedostajući šablon zatvara | OK |
| `control_plane/tests/test_caller_rollback.py` (5), ukupno control_plane 249 testova OK (2 preskočena): NOT READY za 006 kod na 007 bazi reprodukovan, rollback daje 006/006 READY i roll-forward radi, odbijanja (Caller snimak bez tačnog ack, nezavršena operacija, 007 nije instalirana) | OK |
| `test_systemd.py` (osnovni, 68 testova sa migracijom 007) | OK |
| `test_caller_network.py` sa pravim `nft` u privatnom namespace-u: Listener plan → atomski prelazak na Caller (prolazi samo 12020↔12021) → povratak: ispis pravila identičan početnom; `gateway.nft.in` bajt-identičan | OK |
| `test_network_plan.py` (Listener plan) | OK |
| E2E u izolovanom Docker-u (`--network none`, zajednički loopback): sa izvorom i bez izvora ([skripta i izlazi](evidence/phase1b2.12/)) | jedna konekcija, `connect_attempts=1`, `reconnect_attempts=0`, 138368 B primljeno, `Exhausted`, UDP 12020 vezan sve vreme, SIGTERM izlaz 0, port slobodan; bez izvora jedan poziv pa `Exhausted` |

**Nije izvršeno** (traži odobrenje): bilo šta u VM-u, migracija 007 na lab bazi, novi paket, novi ISO, ELF/artefakt, REST Start, Caller sesija sa pravim MediaMTX-om, HLS iz Caller toka.

## 5. Ograničenja i otvoreno

- Gateway ELF se menja, pa su potrebni nov `elf_sha256`, nov runtime image/rootfs i novi pinovi u `lab/review/artifact.json`. To je deo kasnijeg paketa i ne radi se sada.
- Lab VM mora dobiti: migraciju 007, `gateway-01-caller.json`, nft pravila i jedinicu `kliper-source-listener`. Slot 01 ostaje u jednom profilu po testu.
- Migracija 007 menja očekivani skup migracija: `check_readiness` traži tačno 001–007. Zato API gosta posle ugradnje novog koda javlja `not ready` (503) dok se 007 ne primeni (`migrate`). To je deo koraka 4 plana primene, ne greška, i zahteva da se kod i migracija primene zajedno. Testovi koji broje migracije (`test_runtime`) usklađeni na 7.
- Hostname izvora nije dozvoljen (samo numerički loopback). Šifrovanje (`encryption`) i stream ID u ovom profilu nisu dozvoljeni.
- PR11-GW-1 ostaje otvoren (jednokratno prihvatanje važilo je samo za Listener test). B2-LAB-1 trajno rešenje potrebno pre produkcije. SEC-INC-LAB-1 rotacija lozinke gosta potrebna pre svakog mrežnog pristupa gostu. N-1 odvojeno. PR #18 (T-1) odvojen.

## 6. Plan primene za nezavisnu reviziju

Plan paketa 3 sa **koordinisanim rollback-om** je u [odeljku 7](#7-rollback-paketa-3-koordinisan-povratak-na-006006-ready).

Svaki korak traži odobrenje vlasnika posle prethodne revizije. Ništa od ovoga nije dozvoljeno ovim PR-om.

1. **Revizija ovog PR-a** (kod, migracija 007, nft, testovi, E2E).
2. **Gradnja artefakta** po `lab/review/build_artifacts.sh` iz spojenog SHA (dve nezavisne gradnje, isti ELF hash). Nov `elf_sha256`. Zasebno odobrenje.
3. **Ciljani paket 3** (gateway artefakt, `systemd_backend.py`, migracija 007, Caller datoteke, nft i jedinica izvora), po obrascu paketa 1 i 2: `check`/`apply`/`rollback`, rollback kopija prethodno, ISO. Zasebno odobrenje.
4. **Primena u VM-u bez NIC-a** (pre toga isti preduslovi kao u 7.2 koraci 1, 2 i 6: `quiet-check.sql` u režimu `running`, pa zaustavljanje pisaca i strogi režim, `conntrack_check.py` vezan za promenu profila, pisci zaustavljeni) (kod, migracija 007, artefakt i mrežni profil se primenjuju kao jedna celina): provere heševa, `AUTO_RECOVERY=False`, `jit=off`/80 ms, 88 negativnih provera, nft (`nft -c`), migracija 007 na lab bazi. Slot ostaje `stopped`, bez Start-a.
5. **Test C (Caller), jedan pokušaj**, nakon posebnog odobrenja i uz uslove iz plana SRT testova: preflight 60 s, markeri, jedan REST Start, jedan izvor-Listener, dokaz odlazne konekcije, jedan prihvat na izvoru, mediji primljeni, `reconnect_attempts=0`, `connect_attempts=1`, kontrolisani Stop, STOP+60 i MARKERS_REMOVED+60. Ne sledi automatski posle Listener testa.
6. Tek posle revizije ishoda razmatrati sledeće.

## 7. Rollback paketa 3: koordinisan povratak na 006/006 READY

**Nezavisno reprodukovan problem:** kod 006 sa bazom 007 daje NOT READY (`check_readiness` traži tačno migracije koje kod poznaje). Obrnuto, kod 007 na bazi 006 takođe nije spreman dok se ne primeni 007. Zato se baza i kod nikada ne vraćaju odvojeno, i samo uz mirovanje slota. `test_caller_rollback` reprodukuje oba smera.

### 7.1 Protokol zaključavanja (R-24)

Jedan redosled svuda: **migraciona brava `(1263292240,1)`, pa lifecycle brava `(1263292240,2)`, nikada obrnuto.**

- Svi lifecycle pisci (`save_config`, `enqueue_operation`, `register_worker`, `claim_operation`, `certify_exit`, `confirm_empty`, `certify_vacant`) već uzimaju bravu 2 i drže je do commit-a. Niko ne uzima bravu 1 dok drži bravu 2, pa ciklus (deadlock) nije moguć.
- `migrate()` (izmenjen) i `rollback-007.sql` uzimaju 1 pa 2 i drže obe do commit-a. Zahtev koji je već u toku završava pre njih i **vidi ga provera mirovanja**. Novi zahtev ne može da počne dok baza ne bude na 006.
- Provera mirovanja (zakup, nezavršena operacija, Caller snimci) radi se posle obe brave, i ponovo neposredno pre brisanja reda 007 i `COMMIT`-a, još uvek pod obe brave.
- **Izolacija READ COMMITTED i njen tačan obim.** Relevantni su svi učesnici koji uzimaju lifecycle bravu 2 ili čitaju stanje posle čekanja na nju. Spisak i ko garantuje:
  - **API pisci** (`save_config`, `enqueue_operation`), **supervisor** (`register_worker`, `claim`, observe) i **`migrate`**: `database.connect()` traži `default_transaction_isolation=read committed` i eksplicitni `BEGIN ISOLATION LEVEL READ COMMITTED`; `migrate()` proverava nivo posle `SET LOCAL ROLE`. `register_worker` i `claim` ga dodatno proveravaju u SQL-u (migracija 003).
  - **Authority** (`certify_exit`, `confirm_empty`, `certify_vacant`, kroz `slot_authority.Ledger`): sesija je autocommit, pa svaki poziv radi pod podrazumevanim nivoom uloge. **Izmena koda (F-1):** `Ledger._adopt` postavlja `default_transaction_isolation='read committed'` i odbija sesiju (`BackendError`) ako `transaction_isolation` nije READ COMMITTED. To su dve naredbe pri preuzimanju sesije (i pri svakom ponovnom povezivanju), nijedno po zahtevu, pa budžet 80/100 ms ostaje nepromenjen. Obrazloženje: te funkcije čekaju bravu 2 unutar jednog izraza i moraju da vide ono što je prethodni držalac potvrdio. Testovi: sesija sa `serializable` i uloga `kl_authority` sa `serializable`, uključujući ponovno povezivanje (`test_authority_session.py`); staro stanje pada na oba.
  - **`rollback-007.sql`**: `BEGIN ISOLATION LEVEL READ COMMITTED` i provera u obe provere. **`quiet-check.sql`**: isto, samo čitanje.
  - **Šta SQL ne proverava:** `save_config`, `enqueue_operation`, `certify_*` nemaju SQL potvrdu nivoa (promena bi tražila novu migraciju). DB-nivo odbijanje postoji za Caller snimke (`caller_profile_guard`), `register_worker` i `claim`. Svi klijenti su naš kod i ulogama sa lozinkom, pa se garancija oslanja na to da se ne dodaje drugi klijent bez ovih postavki.
  - **Originalna reprodukcija:** REPEATABLE READ pisac je uzeo snimak dok je 007 bio u registru, rollback je potvrđen, pa je isti pisac ostavio Caller snimak u 006 bazi. Staro stanje (`bd06b1a`) ne podiže grešku, novo je odbija ([izlaz](evidence/phase1b2.12/rr-reproduction.txt)).
- **Posle oslobađanja brave** čekajući pisac radi na 006. Obična operacija je tamo važeća i prolazi. Start Caller kanala bi ostavio Caller snimak u 006 bazi, pa to sprečava okidač `caller_profile_guard` (instalira ga rollback): dok 007 nije u registru, upis snimka sa `mode=caller` baca `caller profile is not installed`. Posle roll-forward-a (`migrate`) isti zahtev je opet važeći.
- Dokaz: determinističke konkurentne regresije sa stvarnim ulogama i PostgreSQL transakcijama (`Concurrency007`): rollback čeka operaciju u toku pa je vidi i odbija, Caller Start koji čeka je odbijen posle rollback-a bez snimka i bez operacije, obična operacija prolazi, `migrate` čeka rollback pa ponovo primenjuje 007, `migrate` čeka pisca u toku, mešovito konkurentno korišćenje bez `40P01`. Stara verzija skripta (b4c23d2) pada na 3 od tih testova ([izlaz](evidence/phase1b2.12/r24-old-script-fails.txt)).

### 7.2.0 Izvršavanje SQL-a

Sve SQL datoteke se pokreću kao OS korisnik `postgres` preko lokalnog soketa, isto kao `lab/upgrade/upgrade.sh`, i **uvek sa `-v ON_ERROR_STOP=1`**:

```
PSQL='runuser -u postgres -- /usr/lib/postgresql/18/bin/psql -X -At -h /run/kl-pg -p 55432 -v ON_ERROR_STOP=1'
# korak 1 (pisci rade):
$PSQL -c "SET kliper.quiet_mode='running'" -f lab/upgrade/caller/quiet-check.sql kliper
# koraci 2 i 7 (pisci zaustavljeni, podrazumevani strogi režim):
$PSQL -f lab/upgrade/caller/quiet-check.sql kliper
# korak 3 (ack samo ako Caller snimci postoje, tačan broj):
$PSQL -c "SET kliper.rollback_007_ack='<broj>'" -f lab/upgrade/caller/rollback-007.sql kliper
```

- Uspeh je izlaz **0** i, za proveru mirovanja, izlazni red `quiet`. Odbijanje daje izlaz **3** i poruku `ERROR:`. Svaki izlaz različit od 0 ili izostanak reda `quiet` zaustavlja postupak.
- **Zašto je flag obavezan:** bez `ON_ERROR_STOP=1` `psql` nastavlja posle greške i vraća izlaz 0 iako je provera odbijena. Test `test_without_on_error_stop_a_refusal_still_exits_zero` to dokazuje stvarnim `psql`-om.
- `-c` i `-f` rade u istoj sesiji i po redosledu navođenja, pa `SET` stiže do skripta (isti test dokazuje to nevažećim režimom koji skript odbija).
- **Uloga:** `postgres` (superuser) ili član `pg_read_all_stats`. `kl_owner` i aplikativne uloge **nisu** dozvoljene: PostgreSQL tada skriva stanje tuđih sesija, pa bi „idle in transaction“ ostalo nevidljivo. Skript to sam odbija porukom `run as the PostgreSQL superuser or a pg_read_all_stats member` i odbija i kad vidi sesiju čije je stanje skriveno, umesto da prođe (test `test_a_role_that_cannot_see_session_states_is_refused_not_passed`). Unutar `rollback-007.sql` se uloga prebacuje sa `SET LOCAL ROLE kl_owner` samo za DDL, a provere ne koriste podatke o sesijama.
- **Q-1, stanja sesija koja se ne mogu pouzdano odrediti:** pored skrivenog stanja (`NULL`), skript odbija svaku tuđu klijentsku sesiju (u bilo kojoj bazi) čije stanje nije `idle`, `active` ili `idle in transaction`: `disabled` (sesija ima `track_activities=off`, pa PostgreSQL ne kaže da li je transakcija otvorena), `fastpath function call` i svako nepoznato stanje koje buduće izdanje doda. Ranije je otvorena Authority transakcija sa stanjem `disabled` davala lažno `quiet` i izlaz 0 u oba režima. Legitimne `idle` i `active` sesije (Authority i Broker koriste ulogu `kl_authority`, nisu pisci iz spiska) i dalje prolaze u oba režima. Poruka: `N session(s) have a state that is not reliably known`. Testovi: `test_q1_*` (stvarna reprodukcija sa `ALTER ROLE kl_authority SET track_activities=off`, kroz pravi `psql` izlaz različit od 0 bez reda `quiet`, svako nepoznato stanje kroz zamensku `pg_stat_activity`, legitimne sesije prolaze). Stara skripta pada na tim testovima ([izlaz](evidence/phase1b2.12/q1-old-script-fails.txt)).
- Tačna komanda za datoteke se proverava testom sa pravim `psql`-om (`PsqlInvocation`) u kontejneru, sa istim flagovima osim načina povezivanja.

### 7.2a Referentni mrežni profili, očekivani profil po fazi i nezavisne kapije (N-1)

**Dva referentna profila, nikad jedan „sačuvani ispis“.** Ranije je jedan sačuvani `nft` ispis služio i kao stanje „pre paketa 3“ i kao cilj povratka. Kad se rollback pokrene iz Caller profila, to je davalo dve različite istine u koracima 1, 6 i 7. Sada postoje tačno dva referentna profila, svaki određen **fajlom**, a ne ispisom pamćenim sa neke prošle faze:

- **Listener referenca:** `gateway.nft` (izvor `lab/review/gateway.nft.in`, bajt-identičan prihvaćenom, `sha256` pinovan u testu).
- **Caller referenca:** `gateway-caller.nft` (izvor `lab/review/caller/gateway.nft.in`).
- **Heš profila** je SHA-256 normalizovanog izlaza `nft list table inet kliper_slot` posle učitavanja tog fajla u prazan, privremen namespace **istim `nft` na istoj mašini** (`unshare -n`). Zato se heš ne prenosi između mašina (verzije `nft` mogu da daju drugačiji ispis), nego ga računa alat pri svakoj proveri i ispisuje skraćen u zapisnik. Obe reference se uvek računaju u gostu iz fajlova paketa.

**Alat (samo čitanje):** `ip netns exec kl-gw01 python3 -I lab/upgrade/caller/profile_check.py --expect listener|caller --listener gateway.nft --caller gateway-caller.nft`. Poredi stvarnu tabelu u namespace-u slota sa obe reference. Izlaz **0**: tabela je tačno očekivani profil. Izlaz **1**: tabela je drugi profil ili nijedan (`matches=caller|listener|neither`). Izlaz **2**: ne može da se utvrdi (nema tabele, nema `nft`, referenca se ne učitava). I 1 i 2 zaustavljaju postupak. Ne piše, ne ispisuje pravila ni adrese. Testovi na pravom `nft`-u: prazan namespace daje 2; Listener, Caller i izmenjena tabela (`neither`) daju tačne kodove; prelazak i povratak; alat ništa ne menja (`test_the_profile_check_tells_listener_caller_and_neither_apart`).

**Očekivani profil po fazi:**

- Pre primene paketa 3 (stanje paketa 2): **Listener**.
- Posle primene paketa 3, pre prvog Caller testa: **Listener** (paket ne menja podrazumevani profil).
- Tokom Caller testa (samo dok je slot `stopped` pre prelaska i posle povratka bez izvora): **Caller**.
- Početak rollback-a (korak 1): **bilo koji od dva**, ali se zapisuje koji (`matches=`) i `neither` zaustavlja postupak. Ovo je jedina faza u kojoj očekivani profil nije unapred jedan.
- Posle koraka 6, korak 7, 7.4 i svako pokretanje pisaca: **Listener**. Cilj rollback-a je uvek Listener, bez obzira na početni profil.

**Nezavisne obavezne kapije za nastavak.** Nijedna ne koristi API, supervisor ni `/health/ready`. Svaka mora biti zadovoljena, redom, i neuspeh bilo koje zaustavlja postupak:

- **K1 mirovanje:** `quiet-check.sql` (korak 1 `running`, koraci 2 i 7 strogo).
- **K2 profil pre promene (korak 1):** `profile_check` sa očekivanim profilom `listener` ili `caller`; zapisati koji; `neither` ili 2 stopira.
- **K3 conntrack:** `conntrack_check.py --require-table --wait 150` neposredno pre promene profila (korak 6), vezan `&&`.
- **K4 profil posle promene (korak 6):** `profile_check --expect listener`, izlaz 0.
- **K5 artefakti:** heševi iz `MANIFEST`-a.
- **K6 profil pre pokretanja pisaca (korak 7):** `profile_check --expect listener`, izlaz 0, uz ponovljeno strogo mirovanje.

**API readiness ne dokazuje ni mrežni profil ni potpunost rollback-a.** Stvarni 006 kod sa bazom 006 odgovara HTTP 200 na `/health/ready` i kad je u namespace-u slota preostao Caller profil, jer `check_readiness` proverava samo bazu i skup migracija. To je ispravno za svrhu readiness-a i **semantika se ne menja**; zato je READY samo dodatna potvrda posle kapija, nikad kapija. Test `test_n1_ready_is_200_on_006_even_with_a_leftover_caller_network_profile` na pravoj bazi 006 i pravom `nft`-u pokazuje oba istovremeno: `/health/ready` 200, a K4/K6 izlaz 1 (`matches=caller expected=listener`). **Pogrešan mrežni profil blokira nastavak čak i kad API vraća READY.**

### 7.2 Redosled rollback-a

1. **Preduslovi pre ikakvog vraćanja fajlova (samo čitanje, bez menjanja).** Ne oslanjaju se na API ni na `/health/ready`, koji su u međustanju NOT READY:
   - `lab/upgrade/caller/quiet-check.sql` kao PostgreSQL superuser ([7.2.0](#720-izvršavanje-sql-a)) u režimu **`running`** (`SET kliper.quiet_mode = 'running';`), jer su pisci u ovom koraku još aktivni. Režim dozvoljava tačno očekivanu supervisor sesiju (sa sesijskom bravom 3) i `kl_api` sesije, a odbija sesiju „idle in transaction“, bilo koju `kl_migrator` sesiju, više od jedne supervisor sesije, držanu ili očekivanu lifecycle bravu 1 ili 2, zakup i nezavršenu operaciju. **Prolaz dokazuje samo da je slot miran i dozvoljava zaustavljanje pisaca, ne rollback.** (Ranije je ova provera bila stroga i protivrečila je stanju u kome se pokreće, jer pisci još rade.)
   - Shell provere: `MainPID=0` za `kliper-gw@01`, UDP 12020 slobodan, markeri uklonjeni, `profile_check.py` ([7.2a](#72a-referentni-mrežni-profili-očekivani-profil-po-fazi-i-nezavisne-kapije-n-1), K2) pokrenut i zapisano koji profil je učitan (`matches=`; `neither` ili izlaz 2 stopira), heševi instaliranih artefakata (ELF, `systemd_backend.py`, `database.py`, jedinice) zapisani u poređenju sa `MANIFEST`, broj Caller snimaka zabeležen.
   - **Prethodno Caller conntrack stanje se ovde ne proverava.** Izvor i gateway se tek u koraku 2 zaustavljaju, pa bi svaki rezultat ovde bio ili nepotreban ili obmanjujući. Jedina obavezna provera je ona u koraku 6, vezana za promenu profila, posle zaustavljanja izvora. Bez globalnog brisanja conntrack-a. Dozvoljena alternativa je svež namespace `kl-gw01` pod odobrenjem. Od N-24 loopback pravila ne koriste stanje konekcije, pa provera nije jedina zaštita.
   - Ako bilo šta ne važi: STOP rollback-a, ništa nije menjano.
2. **Kontrolisano zaustavljanje i završetak svih lifecycle pisaca.** Redom: `kliper-source-listener`, `kliper-supervisor`, `kliper-api` (`systemctl stop`, zatim `is-active` = inactive za svaku). Zatim pokrenuti `quiet-check.sql` u **strogom** režimu (podrazumevani, bez `quiet_mode`): nijedna `kl_api`/`kl_supervisor`/`kl_migrator` sesija i nijedna lifecycle brava bilo koje vrste. Samo strogi režim odobrava korak 3. On dokazuje da nijedna sesija pisca ne postoji i da nijedna lifecycle brava nije držana, dakle nijedan zahtev nije u toku. Tek tada sledi korak 3. Broker i Authority ostaju radi provere. Ručne `psql` sesije se ubrajaju: svaka sesija otvorena kao pisac se prekida samo kontrolisano (kraj transakcije), ne ubijanjem tuđih procesa.
3. **Baza (jedan korak):** `lab/upgrade/caller/rollback-007.sql` kao PostgreSQL superuser ([7.2.0](#720-izvršavanje-sql-a); skript sam traži `BEGIN ISOLATION LEVEL READ COMMITTED` i proverava ga u obe provere; ne pokretati ga u već otvorenoj transakciji), sa `SET kliper.rollback_007_ack='<broj>'` samo ako Caller snimci postoje. Ako **odbije** (greška), ništa nije promenjeno: ostati u stanju 007/007, ne nastavljati sa fajlovima, ispraviti uzrok (npr. dovršiti operaciju) i ponoviti korak 3. Na uspeh baza je 006 i `check_readiness` sa 006 kodom je READY.
4. **Aplikacija i venv** (ciljani `rollback` paketa 3 po obrascu paketa 1 i 2, heševi sa `MANIFEST`): `systemd_backend.py`, `database.py`, `systemd_slot`, venv kopije, Caller datoteke i jedinice. Ako ovaj korak ne uspe posle koraka 3: baza je 006, kod je 007, što je NOT READY i bezbedno (supervisor i API su zaustavljeni, Start nije moguć). Ponoviti `rollback` paketa; ako ne ide, vratiti rollback kopiju overlay-a napravljenu pre primene paketa 3.
5. **Runtime artefakt** (ELF, rootfs, `verified-artifact` pin i jedinica): vraća se sa paketom (korak 4), pa se proverava `artifact_check` i heš ELF-a iz paketa 2 pre bilo kog pokretanja.
6. **Mrežni profil, uz dokaz prestanka Caller conntrack stanja neposredno pre promene.** Izvor (`kliper-source-listener`) i gateway su već zaustavljeni (korak 2 i provera `MainPID=0`). Dokaz i promena su jedna naredba, pa promena ne može da se izvrši bez dokaza: `ip netns exec kl-gw01 python3 -I lab/upgrade/caller/conntrack_check.py --require-table --wait 150 && nft -c -f gateway-listener-restore.nft && nft -f gateway-listener-restore.nft`. Alat samo čita `/proc/net/nf_conntrack` u namespace-u `kl-gw01`, čeka do 150 s da UDP unosi sa portom 12020 ili 12021 isteknu (podrazumevani UDP tajmeri su 30 s i 120 s za tok sa odgovorom), izlazi 0 samo kad ih nema, 1 ako ostanu i 2 ako se tabela ne može pročitati (tada ništa nije dokazano). Nikad ne briše conntrack, ne dira drugi namespace i ne menja sysctl. Posle promene se pokreće `profile_check --expect listener` (K4) i izlaz mora biti 0; ispis sačuvan u koraku 1 više nije mera, jer je mogao biti Caller. Isti postupak važi i u suprotnom smeru (Listener → Caller). Od N-24 loopback pravila ne koriste stanje konekcije, pa dokaz nije jedina zaštita.
7. **Završna provera nezavisno od API readiness-a:** ponoviti `quiet-check.sql` u strogom režimu (pisci su još zaustavljeni; zakup 0, nijedna queued/claimed/running operacija), pokrenuti `profile_check --expect listener` (K6, izlaz 0) i uporediti heševe artefakata sa `MANIFEST`-om, tek zatim pokrenuti `kliper-api`, `kliper-supervisor`. Ako profil nije Listener, pisci se **ne** pokreću čak ni kad bi API bio READY. Slot ostaje `stopped`. Tek posle toga se `/health/ready` koristi kao dodatna potvrda, ne kao dokaz ni mreže ni potpunosti rollback-a.

### 7.3 Oporavak od prekida

- Prekid pre koraka 3: ništa nije menjano, ponoviti od 1.
- Prekid u koraku 3: transakcija je atomska (sve ili ništa). Proveriti `schema_migrations`: 7 redova = nije primenjeno, 6 redova = primenjeno. Postupiti po tome.
- Prekid između koraka 3 i 4 ili 4 i 6: baza 006 + kod 007 ili mrežni profil Caller. Stanje je NOT READY i bez pisaca, što je bezbedno. **Posle koraka 4, ako je kod 006 na bazi 006, API je READY (HTTP 200) iako je profil još Caller**: to nije dokaz da je rollback gotov. Nastaviti se sme tek posle K6. Nastaviti od prvog nedovršenog koraka. Roll-forward (`migrate` + kod 007) je isto dozvoljen ako se odlučuje da se ostane u 007.
- Nikada ne vraćati bazu iz kopije kao deo ovog postupka, i nikada brisati snimke.

### 7.4 Dokaz konzistentnog READY

`quiet-check.sql` = „quiet“ u strogom režimu pre pokretanja pisaca i u režimu `running` posle njihovog pokretanja, `check_readiness` sa kodom 006 = READY, `schema_versions` = 001–006, funkcija `authority_state` jednaka 005 telu (test poredi `prosrc`), `AUTO_RECOVERY=False`, `jit=off` i 80 ms, šest servisa active bez restarta, slot `stopped`/pouzdan, heševi ciljeva = `MANIFEST` paketa 2, `profile_check --expect listener` izlaz 0 (nezavisno od READY), UDP 12020 slobodan, markeri odsutni.

**Zabrana destruktivnog vraćanja:** skript odbija ako postoji zakup, nezavršena operacija, novija migracija od 007 ili bilo koji Caller snimak bez tačnog `kliper.rollback_007_ack`. Snimci se zadržavaju kao istorija i nikada se ne brišu. Rollback kopija celog overlay-a (kao pre paketa 2) pravi se **pre** primene paketa 3 i ostaje krajnja zaštita.

### 7.5 Kriterijumi buduće provere conntrack tabele u stvarnom gostu (F-4)

**Plan, nije izvršeno, ne izvršava se bez posebnog odobrenja.** CI dokazuje logiku alata, ali ne čitanje prave tabele (`/proc/net/nf_conntrack` nije vidljiv neprivilegovanom user namespace-u, pa CI koristi brojač koji može samo da da lažno „nije čisto“). Prava tabela se prvi put čita u gostu, u prozoru koji vlasnik odobri, bez Start-a gateway-a i bez izvora.

Preduslovi: odobren boot VM-a, SEC-INC-LAB-1 zatvoren, rollback kopija diska, slot `stopped`, zakup 0, `quiet-check.sql` u strogom režimu.

Merenja (samo čitanje, u `kl-gw01`, kao root):

1. **Čitljivost:** `ip netns exec kl-gw01 test -r /proc/net/nf_conntrack` i `ip netns exec kl-gw01 python3 -I lab/upgrade/caller/conntrack_check.py --require-table`. Kriterijum: izlaz 0 ili 1, ne 2. Izlaz 2 znači da tabela u gostu nije čitljiva i procedura se **ne** sme oslanjati na alat (nalaz se vraća na reviziju).
2. **Okruženje:** zapisati `uname -r`, `sysctl net.netfilter.nf_conntrack_udp_timeout net.netfilter.nf_conntrack_udp_timeout_stream`, `nft list table inet kliper_slot` i verziju `python3`.
3. **Negativna kontrola:** u `slot` stanju bez saobraćaja alat izlazi 0 i ne prijavljuje unose za 12020/12021. Ako prijavi unos bez ikakvog saobraćaja, zapisati pun red (bez adresa van `127.0.0.1`) i prekinuti.
4. **Pozitivna kontrola (samo uz izričito odobrenje, menja stanje):** jedan UDP par `40111` ↔ `12020` na `127.0.0.1` između dva privremena soketa unutar `kl-gw01` pod Listener profilom, zatim zatvaranje soketa. Kriterijum: alat odmah izlazi 1 i broj unosa je ≥ 1. Ovo je dokaz da alat u gostu stvarno vidi unose.
5. **Istek:** `--wait 150` posle pozitivne kontrole. Kriterijum: izlaz 0 u roku od 150 s i izmereno vreme isteka zapisano. Ako izlaz 1 ostane posle 150 s, prozor se ne sme skratiti nego se uzrok istražuje (jedinica tajmera iz tačke 2).
6. **Vezivanje:** `... --wait 150 && nft -c -f ... && nft -f ...` ne menja ruleset kad alat izlazi 1 ili 2 (uporediti `nft list table` pre i posle).

Zapisnik: sve izmerene vrednosti, ceo izlaz alata (brojevi, bez adresa), izlazni kodovi i razlika `nft` ispisa. Samo ako svih šest tačaka važi, procedura se smatra proverenom u gostu. Do tada se u izveštajima navodi „provera tabele u gostu: nije izvršena“.

### 7.6 Napomena za pripremu paketa 3

Izmena F-1 menja `control_plane/slot_authority.py`. Paket 2 je pinovan na `aed40df` i ostaje neizmenjen. Paket 3 mora da nosi nov heš `slot_authority.py` (kao i `database.py`), da ga unese u `MANIFEST`, da zadrži `AUTO_RECOVERY=False`, `jit=off` i 80/100 ms i da proveri da Authority u gostu posle primene prijavljuje `transaction_isolation=read committed`.
