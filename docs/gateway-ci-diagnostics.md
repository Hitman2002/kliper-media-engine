# Gateway CI — dijagnostika dva neuspešna testa

Status: dijagnostika (draft PR). **Produkcioni Gateway kod, timeout-i, asercije i zaštite nisu menjani.** Menja se samo testna oprema: izveštaji se pišu isključivo pri padu.

Osnova: `927b284` (`feature/local-media-pipeline`, posle PR #24). Dokazi: [docs/evidence/gateway-ci-diagnostics/](evidence/gateway-ci-diagnostics/).

## Šta je dodato

| Fajl | Namena |
|---|---|
| `gateway/tests/ci_diagnostics.py` | `scrub` (briše tajne i kontrolne znakove, ograničava dužinu), `health_subset` (dozvoljena lista polja), `ts_report` (MPEG-TS: poravnanje, sync, brojači kontinuiteta), `save_sample/save_json` (samo ako je postavljen `KLIPER_DIAG_DIR`) |
| `gateway/tests/test_ci_diagnostics.py` | 9 jediničnih testova (bez Docker-a): redakcija, allowlist, TS izveštaj, bez zapisa bez direktorijuma |
| `gateway/tests/broadcast_probe.py` | pri `decode_rc != 0`: stderr dekodera, TS izveštaj, drugi dijagnostički prolaz bez `-xerror` (ne utiče na rezultat), uzorak; uvek: `host_load`, `sender_stderr` |
| `gateway/tests/test_gateway.py` | `test_aborted_and_rapid_disconnect_recovery`: vremenska linija po pokušaju, `health`, izlazni kod i izlaz Gateway procesa, host load, pri padu |
| `.github/workflows/gateway-ci.yml` | `KLIPER_DIAG_DIR` i korak `upload-artifact` (`if: failure()`, zakucan SHA, 7 dana) |

Semantika testova je očuvana: bez čekanja slobodnog slota, bez retry-a, bez novih timeout-a, bez izmene asercija. Jedina dodatna radnja u prolaznom toku je čitanje `health.json` posle svakog pokušaja. Dijagnostika ne može da sakrije pad: sve što prikuplja je u `try/except`, a asercija se izvršava posle.

**Poverljivi podaci:** `health` se kopira samo kroz listu dozvoljenih polja (nema stream ID-a, adresa ni putanja); tekst prolazi kroz `scrub`; test strujevi su sintetički (`testsrc2`, `sine`). Proveren je i test sa ubačenim `passphrase=...` u stderr (redigovano u poruci, JSON-u i uzorku); `grep` po `docs/evidence/` ne nalazi tajne.

## Nalaz 1 — `test_aborted_and_rapid_disconnect_recovery` (SRT error=1001)

**Utvrđeno (činjenice):**
1. Pad uvek nastupa kada Gateway **već nije živ**: u izveštaju je `state=Stopping`, `process_alive=false`, kontejner ne postoji. Izlaz Gateway-a pri padu: `{"state":"Error","reason":"socket_options_failed"}` pa `{"state":"Stopping","reason":"shutdown"}`; izlazni kod **0**.
2. Docker: kontejner koji pada ima `die exit=0` **bez prethodnog `kill`/`stop`**, tj. izašao je sam (11 kontejnera ugašeno testom sa `kill sig=15`, 1 izašao sam).
3. Pokušaj konekcije posle toga ističe sa `error=1001`, jer na portu niko ne sluša. `error=1001` je posledica, ne uzrok.
4. Lokalni debug image (samo privremena kopija, jedna linija loga, **nije deo PR-a**): `err=2001 sockstate=6`, tj. `SRT_ECONNLOST` na soketu u stanju `SRTS_BROKEN`.
5. Putanja u kodu: `gateway/gateway.c:1049–1052`. Posle `srt_accept` poziva se `srt_setsockflag(peer, SRTO_RCVSYN / SRTO_RCVTIMEO)`; ako ne uspe, `set_state("Error","socket_options_failed"); break;` izlazi iz petlje prihvatanja, a `main` upisuje `Stopping/shutdown` i izlazi sa 0.
6. Isti obrazac u `abort` fazi testa: peer se povezuje i odmah zatvara; ako je do `srt_setsockflag` već pukao (BROKEN), Gateway se gasi. Reprodukcije: lokalno samo pod CPU opterećenjem; 0 padova u 21 probi bez opterećenja.

**Zaključak:** pad **nije greška testne opreme**. Test ispravno otkriva stvarnu trku u Gateway-u: veza koju je udaljena strana prekinula posle `srt_accept` ruši ceo Listener umesto da bude odbijena kao „stale accept". Pritom se izlazni kod 0 i stanje `Stopping/shutdown` prepisuju preko `Error`, pa gašenje liči na uredno.

**Nije dokazano:** da li se isto dešava u produkciji sa pravim izvorima (zavisi od vremena); zašto je CI pao 3 od 3 puta na `4d669fc` (nema CI loga Gateway-a; ovaj PR ga sakuplja). Obrazac pada je isti na staroj (pre PR #24) i novoj osnovi (4/20 i 1/20 pod opterećenjem), a izmena `gateway.c` iz PR #24 (limit Caller pokušaja) ne dodiruje ovu putanju; zašto je CI ranije prolazio češće nije utvrđeno.

**Minimalni predlog korekcije (nije primenjen, traži posebno odobrenje):** u `gateway/gateway.c` kada `srt_setsockflag` na primljenom `peer` vrati grešku, a stanje soketa je `SRTS_BROKEN/CLOSING/CLOSED` (ili `SRT_ECONNLOST`), tretirati kao „stale accept": `srt_close(peer); owner_release(peer); log_event("rejected","peer_gone"); continue;`. Greška opcija na živom soketu ostaje fatalna. Zasebno: ne prepisivati `Error` sa `Stopping/shutdown` i vratiti nenulti izlazni kod pri `socket_options_failed`. Uz izmenu dodati regresioni test (peer koji se povezuje i prekida pre `setsockflag`).

## Nalaz 2 — `test_720p50_eight_mbps_sixty_seconds` (`decode_rc=183`)

**Utvrđeno (činjenice):**
1. `183` je niži bajt `AVERROR_INVALIDDATA`; `-xerror` pretvara svaku grešku dekodiranja u neuspeh.
2. Redosled upisa je ispravan: probe čeka da se poklope `output_written_bytes`, veličina fajla i prazan red pre dekodiranja; dekodiranje počinje tek posle toga.
3. Uhvaćen pad (instrumentirana probe, bez opterećenja, 1 od 6): stderr `corrupt decoded frame … Invalid data`; drugi prolaz bez `-xerror`: ista greška i `rc 0`; **TS struktura bez ikakve greške** (357055 paketa, `size % 188 = 0`, 0 sync grešaka, 0 prekida brojača kontinuiteta). Ponovljeno dekodiranje istog fajla daje istu grešku (determinističko, nije prolazna).
4. Poslednji video paket je 7162 B naspram oko 19,8 KB kod susednih; dekoder prijavljuje `concealing 1182 DC/AC/MV errors in P frame` tek posle EOF-a. **Tok se završava usred poslednjeg video kadra.** Gateway je izvestio `received == written == veličina`, bez gubitaka.
5. Kontrole (isti sintetički pošiljalac): upis u fajl bez SRT-a i Gateway-a: **0 od 32** grešaka dekodiranja. SRT na običan FFmpeg prijemnik **bez Gateway-a**: **2 od 48** (`corrupted macroblock`, rc 183). Preko Gateway-a u istoj formi opterećenja: 0 od 48 (a 1 od 6 u prethodnoj seriji).

**Zaključak (korigovan posle nezavisne revizije):** skraćenje završetka toka postoji i bez Gateway-a, pa je povezano sa kombinacijom „sintetički pošiljalac + SRT zatvaranje + stroga provera poslednjeg kadra". To je verovatno **ograničenje testne metodologije** (dekodiranje celog fajla sa `-xerror`), a ne dokaz funkcionalne regresije Gateway-a. Gateway ne može biti potpuno isključen kao doprinosilac (kontrole imaju mali uzorak; tačno mesto gubitka repa, pošiljalac ili libsrt ili prijem, nije utvrđeno).

**Nije dokazano:** da li je rep izgubljen u libsrt pri zatvaranju pošiljaoca ili pri prijemu; CI pad (`67 270 348 B`, 153 KB više od uobičajenih `67 117 128 B`) nije dobio dekoder-stderr jer ga tada probe nije beležio.

**Minimalni predlog (nije primenjen, menja asercije):** dekodirati samo do poslednje cele pristupne jedinice (odseći rep posle poslednjeg AUD-a) ili tolerisati grešku isključivo u poslednjem video paketu, a sve ostale greške ostaviti fatalnim. Alternativa: proveravati `ffprobe -count_frames` i dekodiranje bez `-xerror` uz zahtev da broj grešaka ne prelazi poslednji kadar.

## Kontrolisane lokalne probe (instrumentirani kod)

Domaćin: 8 jezgara. „Opterećenje" = 8 CPU petlji. Image-i sopstveni (`diag24b`), uklonjeni posle probe.

| Test | Bez opterećenja | Pod opterećenjem |
|---|---|---|
| `test_aborted_and_rapid_disconnect_recovery` | 0 / 21 | 1 / 30; 1 / 12 (sa Docker događajima); 1 / 10 (debug image) |
| `test_720p50_eight_mbps_sixty_seconds` | 1 / 6 (`decode_rc` 183) | 0 / 6 |
| Pošiljalac u fajl (bez SRT-a), 20 s | 0 / 32 (8 paralelno) | — |
| Običan FFmpeg SRT prijemnik, 10 s | — | 2 / 48 (6 paralelno) |
| Gateway, 10 s | — | 0 / 48 (6 paralelno) |

Ranije (neinstrumentirano): `aborted` na starom stablu 4/20 pod opterećenjem, na novoj osnovi 1/20; `test_720p50` 0/32 (stara i nova osnova, sa i bez opterećenja).

Ograničenja: mali uzorci; paralelne probe nisu strogo „bez opterećenja"; opterećenje je veštačko. Rezultati pokazuju mehanizam, ne tačnu učestalost na CI runneru.

## Šta ovaj PR očekuje od CI-ja

Ako neki od dva testa padne, artefakt `gateway-failure-diagnostics` sadrži JSON izveštaj (i uzorak toka) za nezavisnu analizu. Uspešan CI na ovoj grani ne dokazuje uklanjanje uzroka.

## Ispravke posle nezavisne revizije (D1, D2)

Nezavisna revizija je našla dva blokirajuća nalaza; oba su ispravljena u istom obimu (samo dijagnostika, bez izmene Gateway koda, asercija, timeout-a ili kriterijuma dekodiranja).

- **D1 — nepotpuna redakcija.** `scrub()` je propuštao `authorization: Bearer <token>` (redigovao samo reč „Bearer") i ceo citirani `passphrase="..."`. Regularni izraz sada obuhvata: ključ sa opcionim završnim navodnikom (JSON/Python rečnik), vrednost u dvostrukim ili jednostrukim navodnicima (sa razmacima), i par `<šema> <kredencijal>` (`Bearer`, `Basic`, `Digest`, `Token`). Nepovezani tekst ostaje netaknut (test `test_redaction_keeps_unrelated_text`).
- **D2 — prikupljanje dokaza je moglo da promeni tip neuspeha.** `save_json()` i `save_sample()` su sada best-effort: svaki izuzetak (npr. `KLIPER_DIAG_DIR` je običan fajl, pun disk, neserijalizabilan sadržaj) vraća `None` i beleži samo ime greške u `ci_diagnostics.last_error`. Nepotpuna kopija uzorka se briše i ne prijavljuje kao sačuvan dokaz. U `broadcast_probe.py` kopija `pilot.ts` se prihvata samo ako je `cat` završio kodom 0 i veličina odgovara; inače se beleži `collection_error` umesto strukturnog izveštaja nad parcijalnom kopijom.

Regresioni testovi (`gateway/tests/test_ci_diagnostics.py`, 15 umesto 9): redakcija svih nalaznih oblika, očuvanje nepovezanog teksta, neupotrebljiv direktorijum ne baca izuzetak, neserijalizabilan izveštaj, nepotpuna kopija se uklanja, i `failure_evidence()` sa neupotrebljivim direktorijumom vraća tekst dokaza umesto da prekine test pre njegove asercije. Dokazi pre/posle: `docs/evidence/gateway-ci-diagnostics-corrections/` (stari modul: 10 FAIL + 3 ERROR; ispravljeni: 15/15 OK).

**Status uzroka `decode_rc=183`:** nezavisna revizija nije uspela da reprodukuje konkretan CI pad (strogo dekodiranje je prošlo na svim referentnim i primljenim fajlovima), a ni ja ga nisam reprodukovao sa Gateway-om u kontrolisanim serijama. Tačan uzrok tog pada ostaje **nepotvrđen**. Potvrđeno je samo merljivo skraćenje završetka toka bez linger-a pošiljaoca (isto i bez Gateway-a) i njegov nestanak sa `linger=5`; vidi zaseban PR za linger.
