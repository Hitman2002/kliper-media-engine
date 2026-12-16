# Kliper Media Engine · Nezavisna revizija PR #11

16.12.2026. · [PR #11](https://github.com/Hitman2002/kliper-media-engine/pull/11) · `fix/phase1b2.6-squashfs-xattr`

**GO za integraciju i uslovni GO za ponovljenu instalaciju do kontrolnih servisa i negativnih OS provera. Prvi Start nije odobren.** Novi Gateway CI nalaz ostaje otvoren nezavisno od GW-SRT-1.

Baza `962e7be996438e5d434bbc1d629ee5593899c7cc` · potvrđeni PR i SOURCE_SHA `029bfeb5d6d90dfe8018190f4226e4ab821682da`. Pregledan je kompletan diff od baze, uključujući dokumentacioni commit 8c728db. Isporučeni pr11.diff je identičan. Sve provere iz SHA256SUMS dostavljenog ZIP-a su prošle.

| Predmet | Odluka | Granica |
|---|---|---|
| R-1 | APPROVED | Stvarni montirani runtime, 531/531. Zaključak važi za pinovanu sliku i provereni profil |
| PostgreSQL test_fence | APPROVED | Reprodukovana trka, stvarni lock, ograničeno čekanje i neizmenjena zaštita |
| Novi Gateway CI neuspeh | APPROVED WITH CONDITIONS | Otvoren rizik za nastavak do OS provera. Uzrok i stabilnost drugog povezivanja nisu potvrđeni |
| APP ISO | APPROVED | 140/140 i Git podudaranje, nepromenjen runtime |
| Prekid instalacije na prvoj grešci | APPROVED WITH CONDITIONS | Pomoćna skripta prenosi neuspeh. Pozivalac mora usloviti svaku sledeću etapu uspehom prethodne |
| Git integracija PR #11 | APPROVED | GO za navedeni SHA, bez promena streaming jezgra ili produkcionog fencing-a |
| Ponovljena instalacija | APPROVED WITH CONDITIONS | Čist overlay, novi APP, postojeći DEPS, bez markera i Start-a |
| Dodatno prihvatanje rizika za Live | CHANGES REQUIRED | Pre Start-a zatvoriti novi nalaz ili dobiti posebnu pisanu odluku vlasnika za jedan pokušaj |

## 1. R-1 i integritet slike

U jednokratnom QEMU okruženju u RAM-u, sa Ubuntu kernelom 6.8.0-139-generic iz instalacionih materijala, bez priključenih diskova, mreže ili deljenja, montirao sam stvarni runtime.sqfs izdvojen iz novog APP-a. Nije pokrenut postojeći lab VM. Mount je /dev/loop0, ro,nosuid,nodev, backing /runtime.sqfs, offset 0. Host mount konfiguracija nije menjana.

- Stari artifact_check.py reprodukuje errno 95 na /alpine/bin. Novi beleži 436 ENOTSUP i 95 praznih lista. Svih 531 zapisa odgovara runtime.json, uključujući sadržaj, tipove, modove, vlasnike i ciljeve linkova. Inventar je `7aff1ed1fb11a1802b41e4ea153d5405de92e805ff3340e8d05db0b32e5fa956`.
- **Zašto ovde nema skrivenog atributa.** SHA-256 montirane slike je `b514f5fdcac0af9b3ffc1e911073c182e30c426562d317dc62d24c9c0f47e500`, isti kao u ranijem APP-u i neuspešnoj sesiji. Superblok ima xattr_id_table_start = 0xffffffffffffffff i nula xattr ID-jeva. Slika nema tabelu u kojoj bi se takav atribut nalazio. Isti kernel na dve montirane kontrolne slike čita user.test i security.capability. Prvi menja očekivani inventar, drugi policy eksplicitno odbija. Nosuid nije korišćen kao dokaz odsustva atributa.
- Sam ENOTSUP nije univerzalni dokaz odsustva xattr-a. disk_attrs obrađuje samo taj kod iz listxattr. EIO, EACCES, EPERM, ENODATA i ENOENT se prenose. Kod getxattr prenosi se i ENOTSUP. Prošla su i tri DiskAttributeTests, uključujući montirani CI primer. Zadržati pin slike, proveru stvarnog mount-a bez dodatnih podstabala i LabGate. Za promenu slike ili kernela ponoviti proveru podrške za atribute.

Dokazi su mount.log, superblock, inspect11.py, kernel.sha256 i ram-*.txt.

## 2. PostgreSQL

[Originalni CI job](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49866042266/job/153663405642) pada u test_systemd.py:255. Očekuje None odmah nakon close(), ali authority_state još vraća queued Stop. SQL 005 proverava granted ExclusiveLock za backend, bazu i ključ (1263292240, 3). Lokalni povratak iz close nije potvrda da je server završio sesiju.

U izolovanom PostgreSQL 18.7, uz postojeću razvojnu zaštitu, zadržao sam isti backend kratkim pg_sleep tokom zatvaranja. Neposredno posle close u oba slučaja izmeren je granted=true na tom ključu. Stari test pada na istom redu i lock ostaje još oko 0,60 s. Novi prolazi bez promene očekivanja. Ovo potvrđuje vremensku grešku testa. Izvorni CI nema direktan uzorak pg_locks u trenutku pada.

DatabaseFixture.close_worker pre zatvaranja pamti PID i preko nezavisne admin konekcije proverava advisory lock-ove tog PID-a na 10 ms, sa monotoničnim rokom 10 s. Uz namerno zadržan lock očekivano prekida čekanje nakon 10,007 s. Prošlo je 30 različitih testova, uključujući sve izmenjene pozive i indirektne pozive preko new i interrupt_after. Prvi dodatni prolaz imao je grešku putanje mog modula za rok. Posle ispravke testnog okruženja sva tri dodatna testa su prošla. Oba izlaza su sačuvana. Produkcioni supervisor, worker, SQL, gateway i dev nemaju izmene. [Channel Manager CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49875813325) u prvom pokušaju beleži 143 kontrolna i 79 razvojnih testova, uključujući montirani fixture.

Dokazi su b2src-delay.log (stablo jednako integrisanoj bazi), src11-delay.log, pg-tests.log, pg-bound.log, pg-deadline.log i GitHub izvodi.

## 3. Otvoreni rizik drugog sender-a

[Prvi pokušaj, job 153697985850](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49875813239/job/153697985850) ima jednu grešku među 64 testa uz 10 preskočenih. [Drugi pokušaj](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49875813239/job/153707746243) prolazi na istom SHA-u. Oznaka ovog izveštaja je **PR11-GW-1**.

U gateway/tests/test_acceptance.py:75–79 i 218–236 prvi sender od pet sekundi završava, test vidi Listening, output_limit, očekivani Error File Sink-a, živ gateway i sent_bytes jednak received_bytes. Drugi sender od dve sekunde ne završava docker run / FFmpeg communicate u 22 s. Tačka pada prethodi proveri ponovnog Listening i sledećim proverama napretka i gubitaka. Timeout ne utvrđuje da je FFmpeg uopšte stigao do SRT povezivanja. Log nema njegov parcijalni stderr, stanje drugog kontejnera, SRT odbijanja, tadašnji health ni metrike opterećenja.

U gateway.c:979–1005 normalno oslobađanje vlasnika prethodi povratku u Listening. To smanjuje osnov za tvrdnju da je stara rezervacija ostala aktivna. Provera stanja nema identifikator nove sesije. Nije moguće izdvojiti Docker, FFmpeg, SRT, raspoređivanje runner-a ili gateway kao uzrok. Test output_reserve sa istim obrascem prolazi u prvom pokušaju. Raniji GW-SRT-1 je kod 10 posebnog peer-a pri brzom reconnect-u. Zajedničko je ponovno povezivanje, ali veza nije dokazana. Nije pokretan lokalni gateway, menjan rok ili oslabljen test. Jedan CI rerun već pokazuje da greška nije stalna.

**Uticaj na Live.** Slot 01 ima isključen File Sink i izvor sa TS kopiranjem na loopback-u. Ne ulazi u output_limit i plan nema drugi sender. Zajednički SRT prijem ostavlja rizik pri prekidu ili ponovnom povezivanju. Ranije vlasnikovo prihvatanje pokriva postojeći gateway artefakt i GW-SRT-1 samo za izolovani lab. Za PR11-GW-1 preporučujem zasebno pisano prihvatanje za jedan slot, jedan izvor i jedan pokušaj bez automatskog ili ručnog reconnect-a. Pri izostanku RX, napretka media bajtova ili HLS-a, gubicima ili prekidu zaustaviti izvor, sačuvati stderr, health, SRT odbijanja i CPU/RAM, pa kontrolisani Stop potvrđene invokacije. Novi pokušaj zahteva novu odluku. Ako se traži dijagnoza pre prihvatanja, ciljano ponoviti samo ovaj test u izdvojenom CI-ju sa istim rokom i navedenom telemetrijom.

## 4. Mediji i sledeća instalacija

| Fajl | Izračunati SHA-256 |
|---|---|
| APP | `500c957f43e083d2db2c0ee12cb654f9a418401d33544b03fa66ef80a54390ab` |
| APP manifest | `db1afabf1e3ebce2c94986765ac31225a4486ef648316a4ef128fde97c38de81` |
| DEPS | `b28473be54b3d56acf4ff167ec9edbd4831c7e7183e271b0182e198677328262` |

Interni i spoljni manifest, ZIP, SOURCE_SHA i uključeni Git izvori se poklapaju. Nema dodatnih ili izostalih fajlova. OCI, MediaMTX, SquashFS, runtime inventar, slot, wheels, source.ts i migracije 001–006 su nepromenjeni. Novi docs/phase1b2.6-results.md je u Git-u, dok APP i dalje pakuje dva prethodno definisana vodiča.

Dnevnik u Git-u odgovara originalu bajt po bajt. U 19:28:30 runtime završava sa 1, a u 19:28:38 počinje prva DB priprema, završena sa 0. Drugi prolaz, mrežni plan, kontrolni servisi i negativni testovi nisu izvedeni. Tabela i opis odstupanja su tačni. Kasniju rečenicu da nijedan sledeći korak nije izvršen treba uskladiti sa prvim DB pozivom. Raniji tekst o neprimenjenom predlogu odnosi se na stanje pre ispravke.

Pomoćni session/guest.py je van Git-a. Funkcija run sada prenosi neuspeh kroz SystemExit. Bez QMP veze, sa simuliranim serijskim izlazom, samo rc=0 dopušta sledeću etapu. Kodovi 1, 7, 127 i timeout prekidaju kontrolni niz. Neuspeh vraća nenulti status, originalni rc ostaje u poruci. Helper ne može sam sprečiti novi nezavisni poziv.

1. Ponovo proveriti bazu i aktivni overlay neposredno pre pokretanja. Sada baza ima očekivani ba9fbd80… hash, chain je ispravan, qemu-img check čist, nula alociranih opsega na nivou overlay-a. Sačuvan je privatni lab01.20261216T183534Z.qcow2.old.
2. **offline/KLIPER_APP.iso još je stari 4d3bfe4.** Ista kopija je sačuvana u media/4d3bfe4. Pre pokretanja preimenovati stari offline fajl na slobodno ime bez prepisivanja. Kopirati isključivo media/029bfeb/KLIPER_APP.iso na prazno odredište, proveriti digest i priključiti oba ISO-a read-only. Zadržati izolaciju bez NIC-a.
3. Jedna etapa po guest.py run pozivu. Pozivalac mora koristiti lanac sa && ili eksplicitno prekinuti na svakom neuspehu, timeout-u ili nejasnom stanju. Ne grupisati etape tačka-zarezom. DB tek posle uspešnog runtime-a, inventara, systemd verify i mrežnih provera. Dva uspešna DB prolaza, ACL i prazan slot pre kontrolnih servisa.
4. Dozvoljen je nastavak do kontrolnih servisa i negativnih OS provera bez gateway-a i markera aktivacije. **Prvi stvarni Start ostaje posebna odluka vlasnika**, čak i uz prihvatanje novog rizika.

Nisam menjao repozitorijum, VM diskove, medije ili host mount-ove. Nema merge-a, instalacije paketa, pokretanja postojećeg VM-a, gateway-a ili stvarnog REST Start-a.
