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

1. Jedan `srt_connect` (brojač `connect_attempts` u zdravlju). Posle prekida veze ili neuspeha **nema drugog pokušaja**.
2. Prelazi u terminalno stanje `Exhausted`, i dalje vezuje UDP 12020, drži proces živim i objavljuje heartbeat dok ne stigne SIGTERM (izlaz 0). Time slot ostaje jedna proverljiva invokacija (Authority vidi vezan port i isti proces), a Stop ostaje isti kontrolisani put.
3. Ključ je odbijen pri učitavanju ako je 0, negativan, veći od 1000, nije ceo broj ili je u Listener režimu. `--check-health` ne prihvata `Exhausted` kao zdravo stanje.
4. Granica je svojstvo **šablona**. Backend odbija šablon bez tačno `max_attempts == 1` (pravi `int`, ne `true`), pa je snapshot ne može podići.

Podrazumevano stanje `unknown`/`listening` u supervisor-u za Caller znači „UDP 12020 vezan od strane jedine invokacije“, a ne „prihvata veze“. Mapiranje u API ostaje isto, pa zadržavamo ista imena. Kratak prozor između zatvaranja soketa poslednjeg pokušaja i ponovnog vezivanja u `Exhausted` (do ~100 ms petlje) može se videti kao `unknown`. Isti obrazac važi i pri podizanju Listener-a.

### Zaštite koje ostaju

`AUTO_RECOVERY=False` (nije dirano), `Restart=no`, jedna invokacija preko brokera, `LIMIT=0.1`, `statement_timeout=80ms`, `jit=off`, `verified-artifact` i `channel.json` asertacije u jedinici, markeri, `LabGate`. Fajlovi paketa 2 (`worker.py`, `slot_authority.py`, `lab_service.py`) nisu menjani.

## 3. Izmenjeno

| Fajl | Izmena |
|---|---|
| `gateway/gateway.c` | `max_attempts`, `connect_attempts`, `Exhausted`, `hold_exhausted()` |
| `control_plane/systemd_backend.py` | Caller validacija (`_validate_caller`), `CALLER_TEMPLATE`; Listener putanja ista |
| `control_plane/migrations/007_caller_profile.sql` | `authority_state` sa dva fiksna profila |
| `lab/review/caller/` | šablon, nft, jedinica izvora |
| `lab/review/render.py` | `render.py NAME caller` (zaseban paket; Listener paket nepromenjen) |
| `docs/first-live-procedure.md` | ispravke procedure iz revizije Listener testa |

## 4. Testovi

**Izvršeno lokalno** (isključivo moji kontejneri i mreža, bez diranja tuđih resursa):

| Test | Rezultat |
|---|---|
| `gateway/tests/test_caller_attempt_limit.py` (5): bez limita ostaje beskonačan retry, jedan poziv bez peer-a → `Exhausted`, jedan poziv pa gubitak izvora, **drugi peer se nikad ne zove**, SIGTERM izlaz 0, nevažeći limiti odbijeni | 5/5 OK |
| Postojeći `test_gateway.py` (Listener i raniji Caller) sa novom slikom | 26 testova OK, 4 testa sa peer alatom pala samo na zastareloj lokalnoj peer slici, OK posle ponovne gradnje iz repoa |
| `control_plane/tests/test_caller_profile.py` (11): jedan Start sa pregledanom konfiguracijom i bez ponavljanja, `eligible` samo za Caller, SQL odbija druge portove/hostove i kad se backend zaobiđe, backend odbija sve druge snapshot-e i šablone, Listener nepromenjen, nedostajući šablon zatvara | 11/11 OK |
| `test_systemd.py` (osnovni, 68 testova sa migracijom 007) | OK |
| `test_caller_network.py` sa pravim `nft` u privatnom namespace-u: prolaze samo 12020↔12021, šest drugih parova odbijeno | OK |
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

Svaki korak traži odobrenje vlasnika posle prethodne revizije. Ništa od ovoga nije dozvoljeno ovim PR-om.

1. **Revizija ovog PR-a** (kod, migracija 007, nft, testovi, E2E).
2. **Gradnja artefakta** po `lab/review/build_artifacts.sh` iz spojenog SHA (dve nezavisne gradnje, isti ELF hash). Nov `elf_sha256`. Zasebno odobrenje.
3. **Ciljani paket 3** (gateway artefakt, `systemd_backend.py`, migracija 007, Caller datoteke, nft i jedinica izvora), po obrascu paketa 1 i 2: `check`/`apply`/`rollback`, rollback kopija prethodno, ISO. Zasebno odobrenje.
4. **Primena u VM-u bez NIC-a**: provere heševa, `AUTO_RECOVERY=False`, `jit=off`/80 ms, 88 negativnih provera, nft (`nft -c`), migracija 007 na lab bazi. Slot ostaje `stopped`, bez Start-a.
5. **Test C (Caller), jedan pokušaj**, nakon posebnog odobrenja i uz uslove iz plana SRT testova: preflight 60 s, markeri, jedan REST Start, jedan izvor-Listener, dokaz odlazne konekcije, jedan prihvat na izvoru, mediji primljeni, `reconnect_attempts=0`, `connect_attempts=1`, kontrolisani Stop, STOP+60 i MARKERS_REMOVED+60. Ne sledi automatski posle Listener testa.
6. Tek posle revizije ishoda razmatrati sledeće.
