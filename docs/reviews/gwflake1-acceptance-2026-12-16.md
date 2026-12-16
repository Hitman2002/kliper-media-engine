# GW-FLAKE-1 Targeted Independent Acceptance — PR #8 (a1d6f66)

Datum: 2026-12-16 · Recenzent: Claude · **Status: KONAČAN** (kampanja izvršena posle vlasnikove `authorize` autorizacije; vidi §8, koji ima prednost nad §4 i §6 gde se razlikuju).

Kod nije menjan, ništa nije commitovano ni mergeovano, dev stack nije pokretan, VM/hipervizor/host DNS/globalni Docker nisu dirani. Jedine promene stanja: dve lokalne Docker slike (`kliper-gateway:gwflake-a1d6f66`, `kliper-srt-peer:gwflake-a1d6f66`) i `kliper-srt-peer:gwflake-diag`, sve sa mojim tagovima, izgrađene iz `git archive a1d6f66` u `gwflake-evidence/src/`.

## 1. Šta je pregledano
`git diff 69055a3..a1d6f66`: pod `gateway/` izmenjena su samo `tests/race.c` i `tests/test_gateway.py`. `gateway.c`, `media_sink.*`, `queue_lock.h`, `Dockerfile` i `.github/` nisu menjani (prazan diff). Ostalo su dokumenti i `gw-flake-1.json`. Dokazi: `gwflake-evidence/{GW-FLAKE-1.diff, mine.diff, orig/}`; `GW-FLAKE-1.diff` Codex-a i moj diff isti sadržaj za gateway/tests.

## 2. DNS ispravka (GW-FLAKE-1) — pregled koda
| Zahtev | Nalaz |
|---|---|
| Numerički IPv4 za race peer | `race.c`: `inet_pton(AF_INET, argv[4])`, `<netdb.h>` i `getaddrinfo` uklonjeni; port strogo `strtol`, 1–65535 |
| Pun container ID | `--cidfile` u privatnom tmp dir (van upisivog mount-a gateway-a), regex `^[0-9a-f]{64}$`, `docker inspect --type container <cid>` |
| Identitet testne mreže | `network_id` iz `docker network create`; `endpoint["NetworkID"] == network_id` |
| Neaktivan/pogrešan kontejner | proverava `Id`, `Name`, `Running is True`, `Status == "running"`; unit test menja svako polje |
| Neispravna adresa | odbijeni: prazno, hostname, IPv6, 0.0.0.0, loopback, link-local, multicast, reserved, 300.1.1.1, ne-string |
| DNS fallback / retry | nema ni jednog; nema petlje oko `srt_connect` |
| Pozivaoci `/race` | tri (`recovery`, `100 handshakes`, novi negativni) — svi dobijaju host kao `argv[4]`; mode je sada `argv[5]` |
| Ostali hostname/DNS testovi | `ffmpeg_sender`/`broadcast_sender` i dalje koriste `gateway` alias (default `host="gateway"`) |
| Streaming jezgro | nepromenjeno |
| Oslabljene garancije | nijedna: iteracije 10+10 i 100, `time.sleep(4.2)`, `communicate(timeout=8)`, `assertEqual(returncode, 0)`, ffprobe video+audio — netaknuti; dodate su dve provere |

Zapažanja (nisu blokade): (a) ostali senderi i dalje zavise od Docker DNS-a, pa klasa uzroka `getaddrinfo: Try again` ostaje moguća van `/race` putanja; (b) uzrok pada DNS-a u Docker-u i dalje nepoznat, ali je **stvarni stderr** originalnog pada (`race: getaddrinfo(gateway): Try again`, exit 2, pre ready) sačuvan u `gw-flake-1.json`, pa je za pad na d729816 mehanizam dokazan (peer nije razrešio ime), a ispravka ga uklanja iz race putanje. Raniji pad na 8e353e5 (`'' != 'ready'`) NIJE dokazan kao isti uzrok.

**Odluka GW-FLAKE-1 DNS ispravka: APPROVED.**

## 3. GitHub verifikacija (§6)
| Run | Workflow | Događaj | head_sha | Stvarni checkout | Zaključak |
|---|---|---|---|---|---|
| 49669646671 | Channel Manager | push | a1d6f66 | `origin/feature/…` = a1d6f66 | success |
| 49669646697 | Gateway | push | a1d6f66 | a1d6f66 | success |
| 49669653833 | Channel Manager | pull_request | a1d6f66 | **50156fb** (`refs/remotes/pull/8/merge`) | success |
| 49669653866 | Gateway | pull_request | a1d6f66 | **50156fb** | success |

Razlika SHA je očekivana: `head_sha` workflow-a je vrh grane PR-a (a1d6f66); `pull_request` događaj checkout-uje privremeni merge commit GitHub-a `50156fb` = „Merge a1d6f66 into f43f324“. Proverio sam preko API-ja: roditelji su `f43f324` i `a1d6f66`, **stablo je identično** (`ff2ba395…` za oba), PR je 6 commitova ispred baze, 0 iza, `MERGEABLE/CLEAN`. Znači push i PR provere su testirale isti sadržaj. Svih 4 su `attempt` prvi (nema rerun-a), svih 20 koraka Gateway job-a (uključujući 11–18, sanitizere) `success`; u logu: 79 dev testova, 64 gateway (skipped=10 — slika bez hook-ova), 1, 8, 8, 8, 8, 1, 1, 1, 11, bez ASan/UBSan prijava. `test_aborted_and_rapid_disconnect_recovery`, `test_100_synchronized…`, `RaceAddressTest` i `test_race_rejects_…` su `ok` u oba Gateway job-a. Napomena: baza PR-a je `feature/local-media-pipeline` (kao i PR #1–#7), ne `phase0/…`.

## 4. GW-SRT-1 — `test_aborted_and_rapid_disconnect_recovery`: `10 != 0`
**Reprodukcija nije izvršena.** Moj runner je koristio zaštitu `dev/local_docker.py` bez per-machine opt-in markera (`~/.config/kliper-engine/dev-host.json`, koji ne postoji i koji sme da odobri samo vlasnik). Sistem je to blokirao kao zaobilaženje zaštite i ja je ne zaobilazim. Posledica: nema novih SRT merenja, samo statička analiza i originalni Codex dokazi.

Unapred definisan protokol (spreman, nije pokrenut):
- Faza A: 20 uzastopnih izvršavanja pogođenog testa na a1d6f66, svaki log sačuvan (`runs/<label>/run-N.log`, `summary.txt`), bez ponavljanja do zelenog.
- Faza B (samo ako A da ≥1 pad, ili ako vlasnik odobri): do 30 izvršavanja instrumentisane kopije `diag/` (van repoa; `race.c` ispisuje `srt_getlasterror`, poruku, `srt_getrejectreason`, ms trajanja connect-a; test beleži mode/attempt, pauzu od izlaska prethodnog peer-a do novog connect-a, health pre i posle, `docker logs` gateway-a, health 500 ms kasnije). Stop posle 3 uhvaćena pada.
- Streaming jezgro i kriterijumi testa se ne menjaju; kopija je samo za dijagnostiku.

### Statička analiza (hipoteze, NE potvrđeni uzroci)
Činjenice iz koda i dokaza:
1. U `abort` režimu peer uvek vraća 0 (`return 0` stoji ispred provere `connected`). **Kod 10 može doći samo iz `disconnect` režima**, tj. iz druge polovine testa (blokirajući `srt_connect`, odbijen ili istekao).
2. U `on_listen` odbijanje `source_busy` nastaje čim je `owner_phase != IDLE`. Gateway je jedan-vlasnik po dizajnu; isti kod 10 je u testu „100 sinhronizovanih“ **očekivan** za gubitnike trke (Codex: kodovi `[0,10]`).
3. Rezervacija `RESERVED` se oslobađa tek u glavnoj petlji (`reservation_expire`, jednom po iteraciji; `srt_accept` na neblokirajućem listeneru pa `nanosleep` 100 ms), kada je socket BROKEN/CLOSING/CLOSED/NONEXIST ili posle 4000 ms. `CONNECTED` se oslobađa kada `srt_recvmsg2` vrati grešku i `receive_stream` se vrati.
4. Iz sačuvanog `observations.log` (3 prolazna izvršavanja, uzorkovanje ≈100 ms): posle **svakog** `abort-N` gateway prelazi u `last_reject=handshake_failed_or_timeout`, tj. rezervacija abortovanog peer-a se uvek rešava preko `reservation_expire`, ne preko accept-a. Ciklus peer-a je ≈250 ms (`docker run`). Rezervacija se dakle pospremi za ≤~100–200 ms, a sledeći peer stiže ~250 ms posle prethodnog. **Margina je reda desetina ms.** `rejected` je u svim sačuvanim uzorcima 0, pa u prolaznim izvršavanjima nije bilo ni jednog `source_busy`.
5. U `abort` režimu `source_busy` bi bio **maskiran** (peer vraća 0 bez obzira); vidljiv je tek u `disconnect`.
6. Pali run-1 nije imao observer (grupe u `observations.log` počinju 22:58:45, run-1 je trajao 22:58:29–36); indeks, razlog odbijanja i health nisu sačuvani. Pad je bio **prvi** u seriji (posle negativnih testova), a 4 sledeća su prošla; n=1, ne zaključujem iz toga.

Radna hipoteza H1 (najverovatnija prema kodu, NEPOTVRĐENA): test pretpostavlja da prethodna rezervacija/sesija nestaje pre nego što stigne sledeći `docker run` peer, a gateway je legitimno još zauzet (`source_busy`) u prozoru od ~1 iteracije glavne petlje; jitter Docker startup-a može da pomeri peer u taj prozor. H2: izgubljen `shutdown` paket pa gateway čeka peer idle timeout (SRT default 5 s) — retko na lokalnom bridge-u. H3: transportni/sistemski jitter (CPU kontenciju laptopa u prvoj iteraciji serije). H4: greška u lifecycle logici gateway-a — protiv: sva stanja su ograničena (RESERVED ≤4 s), završni korak testa (posle 4,2 s) i 100-handshake test prolaze, nema puta za trajnu blokadu u kodu. Nijedna hipoteza nije potvrđena; ne tvrdim uzrok.

## 5. Procena rizika (u granicama dokaza)
- Greška gateway-a? **Nije dokazana.** Nema statičkog puta ka trajnoj blokadi; odbijanje je ograničeno i bezbedno.
- Pogrešna pretpostavka testa? **Moguća (H1), nepotvrđena.** Test traži trenutno prihvatanje novog peer-a ~250 ms posle prethodnog, iako gateway po dizajnu smije kratko da bude zauzet.
- Trajna blokada kanala? Ne po kodu (4 s gornja granica za RESERVED, a završna provera posle 4,2 s uspeva u 4/5 lokalnih + 4/4 CI). Nije izmereno novim testom.
- Ugrožen prijem sledećeg validnog stream-a? Ne u granicama dokaza: sledeći peer se odbija (ne prihvata), proverava se `received_bytes > 10000` i ffprobe video+audio u svim prolaznim izvršavanjima.
- Mešanje sadržaja? Nema indikacije: model je jedan-vlasnik, odbijanje ne prihvata drugi izvor; 100 sinhronizovanih A/B pokušaja bez mešanja (Codex, e7a686d; ne ponavljano od mene).
- Granice dokaza: n=5 lokalno (1 pad), 4 CI; nema reject reason-a ni health-a za pali run; nijedna moja nova SRT merenja.

## 6. Odluke
| Stavka | Odluka |
|---|---|
| GW-FLAKE-1 DNS ispravka | **APPROVED** |
| GW-SRT-1 lokalni neuspeh | **OPEN — nereproduciran, uzrok nepotvrđen** (privremeno: APPROVED WITH CONDITIONS kao otvoren nalaz, ne blokira PR ako je upisan) |
| Očuvanje testnih garancija | **APPROVED** |
| Stabilnost streaming jezgra u okviru dokaza | **APPROVED WITH CONDITIONS** (jezgro nepromenjeno, CI + sanitizeri zeleni; uslov: GW-SRT-1 reprodukcija ili prihvaćen rizik) |
| Git integracija PR #8 | **APPROVED WITH CONDITIONS** (PRIVREMENO) |
| Početak Phase 1B.2.4 | **APPROVED WITH CONDITIONS** (samo kod i testovi; bez VM/instalacija) |

Uslovi za integraciju: (1) u docs dodati GW-SRT-1 kao otvoren nalaz sa tačnim brojevima (4/5 lokalno, 4/4 CI, uzrok nepotvrđen) — `phase1b2.3-results.md` to praktično već kaže, dovoljno je izdvojeno ime; (2) ili Faza A (20 izvršavanja) sa rezultatom, ili izričito prihvatanje rizika od vlasnika; (3) NE menjati kriterijume testa radi prolaza. Najmanja opravdana ispravka ako H1 bude potvrđena: ne dirati gateway; u testu čekati objavljeno oslobađanje (health `state=Listening`) pre sledećeg peer-a u `disconnect` fazi, uz isti rok i iste assertions — **samo posle potvrde mernim podacima**. Uslov za 1B.2.4: GW-SRT-1 mora biti zatvoren ili formalno prihvaćen pre izgradnje artefakta za prvi stvarni Start.

## 7. Šta je potrebno od vlasnika
Odobrenje per-machine opt-in-a (`python3 dev/local_docker.py authorize`, kako je Codex radio pa opozvao) da bih izvršio Fazu A/B, ili izričita odluka da se ide bez reprodukcije.

## 8. Kampanja GW-SRT-1 — stvarna merenja (izvršena)
Zaštita: `require_test_host()` prihvatila lokalno okruženje (marker `dev-host.json` postoji, 0600); korišćena prava zaštita, bez mog runnera. Slike iz `git archive a1d6f66`: gateway `861706924562`, peer `b37cb86cca44`. Test `test_aborted_and_rapid_disconnect_recovery` iz nepromenjenog repoa, bez izmene kriterijuma.

| Faza | Plan | Rezultat |
|---|---|---|
| A: original, uzastopno | 20 | **20/20 PASS**, 0 padova (`runs/orig/run-1..20.log`, `summary.txt`) |
| B: instrumentisana (planirana samo posle pada, najviše 30, stop posle 3 pada) | uslovna | **Nije aktivirana** (nema pada). Umesto toga jedan unapred zadat dodatak: 10 izvršavanja radi merenja margine (`runs/diag/`) → **10/10 PASS** |

Merenja iz dodatka (190 prelaza između peer-ova, 100 `disconnect` + 90 `abort`):
- pauza od izlaska prethodnog peer-a do novog connect-a: abort 127–149 ms (medijana 135), disconnect 129–153 ms (136);
- trajanje connect-a (go→exit): 97–137 ms;
- svi izlazni kodovi 0; health `rejected` = 0 u svakom uzorku; `last_reject_reason` samo `none` ili `handshake_failed_or_timeout` (reklamacija abortovanih rezervacija, očekivano);
- svako izvršavanje je prošlo završni korak: posle 4,2 s sender prima, `pilot.ts` > 10000 B, ffprobe video+audio → oporavak kanala i prijem narednog validnog stream-a potvrđeni u 30/30.

**Šta ovo znači (granice dokaza):** pad iz originalnog dokaza (1/5, run-1, prvi posle negativnih testova) nije reprodukovan u 30 pokušaja (0/30; gornja granica stope ≈10% uz 95%, „pravilo trojke“); sa Codex-ovih 5 lokalnih, 1/35 ukupno lokalno, uz 0/4 u CI. Uzrok nije utvrđen. Nema uhvaćenog odbijanja, pa **ne mogu** empirijski razdvojiti legitimno `source_busy` od problema u lifecycle logici; mogu samo reći: (1) u 190 prelaza nije bilo nijednog odbijanja; (2) razmak između peer-ova (~135 ms) je istog reda kao ciklus oslobađanja rezervacije (do ~100 ms glavne petlje), tj. margina je mala, što ostaje H1 (nepotvrđena); (3) nijedno merenje ne ukazuje na gateway bug, trajnu blokadu ili mešanje sadržaja. Tvrdnje o uzroku nema.

Čišćenje: uklonjene samo moje 3 slike; kontejneri, mreže, volumeni i slike identični pre/posle (`*-before/after.txt`); nema zaostalih `kliper-gateway-test-*` kontejnera; repo i worktree čisti. Marker `dev-host.json` je vlasnikov — nisam ga uklonio (preporuka: opozvati ga kad završite, kao što je radio Codex).

## 9. Konačne odluke
| Stavka | Odluka |
|---|---|
| GW-FLAKE-1 DNS ispravka | **APPROVED** |
| GW-SRT-1 | **APPROVED WITH CONDITIONS** — otvoren, nereproduciran (0/30), uzrok nepotvrđen; nije funkcionalna blokada u granicama dokaza |
| Očuvanje testnih garancija | **APPROVED** |
| Streaming jezgro u okviru dokaza | **APPROVED** (nepromenjeno; CI+sanitizeri zeleni; 30/30 lokalno uz prijem validnog stream-a) |
| Git integracija PR #8 | **APPROVED WITH CONDITIONS** |
| Početak Phase 1B.2.4 | **APPROVED WITH CONDITIONS** (samo kod i testovi; bez VM/instalacija) |

Uslovi: (1) u docs izdvojiti GW-SRT-1 kao otvoren nalaz sa brojevima: 1/5 lokalno kod Codex-a, 0/30 u ovoj reviziji, 0/4 u CI, uzrok nepotvrđen; (2) ne menjati kriterijume testa radi prolaza; (3) ako se pad ponovi u CI-ju, odmah pokrenuti instrumentisanu varijantu (`diag/`): predlog bez promene kriterija je da race peer na neuspešnom connect-u ispiše `srt_getlasterror` i `srt_getrejectreason` (tada poruka „10 != 0 : “ više nije prazna) — to je jedina preostala praznina u dokazima; (4) GW-SRT-1 mora biti zatvoren ili formalno prihvaćen pre izgradnje artefakta za prvi stvarni Start; (5) merge radi vlasnik (ja ne mergeujem).
