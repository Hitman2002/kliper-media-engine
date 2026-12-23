# Phase 3A.2.7 · LAB-0A mrežni paket, korekcije F-1 i F-2 · draft PR #36

F-1: `tokens.json` zadržava vlasnika, grupu i mod kroz `identity-add`, `identity-remove` i rollback (neuspeh pre zamene ostavlja original). F-2: učitavanje pravila je isključivo `create table` (nikad `delete`), postojeća tabela se prihvata samo ako je tačno paketna, rollback briše samo dokazano našu i nepromenjenu tabelu; strana tabela nastala u razmaku ostaje. Sedam trajnih regresionih testova (`GuestCorrections`) pada na starom kodu i prolazi na novom ([opis](docs/integration/clipper-lab0/network-package/12-korekcije-f1-f2.md)). F-3 ostaje preporuka (traži promenu šeme). Ništa nije primenjeno; PR ostaje draft, bez merge-a.

# Phase 3A.2.5 · LAB-0A mrežni paket: grupisana korekcija N2–N5 · draft PR #36

Revizija LAB324 na `4a113a7` (N1 GO, N2–N5 NO-GO). Ispravljena cela klasa: **N2** šema sa tačnim tipom i oblikom svakog polja u sve tri faze (boolean nije verzija; nepoznato polje, dupli JSON ključ i NaN odbijeni); **N3** `rollback` i `identity-remove` brišu samo ono što žurnal dokazuje da je pokušaj napravio, tuđe ostaje netaknuto i prijavljeno; **N4** strogi uzročno-vremenski lanac opoziva (zahtev posle reload-a, najkasnije u dokazu, strogo pre uništenja fajla), logički status vraćanja diska i nova potvrda B2; **N5** pokušaj vezan za jedno nepromenljivo odobrenje (referenca, commit, oba digesta), kontradikcija = izlaz 5 pre izmene, `check approval`, `client_config_sha256` = digest adaptera. Sistematski negativni testovi (više od 1500 slučajeva u manifestu, 110 parova u zatvaranju, matrica tuđih objekata). 74 testa OK. Dokazi: [phase3a25](docs/integration/clipper-lab0/network-package/evidence/phase3a25/README.md). PR #28 i Gateway/DVR/API nisu menjani; PR #36 ostaje draft; LAB-0A NO-GO.

# Phase 3A.2.3 · PR #28 integrisan (`414c4d4`) · PR #36 usklađen, draft

PR #28 (prihvaćen SHA `7682f4e`) spojen običnim merge commit-om `414c4d4` posle usklađivanja sa `265d0fd` (`636f21e`), lokalnih 95 testova, matrice 40/40, E2E i zamrznutog paketa 2 95/95. CI na kandidatu: `integration` pass; `postgres` pao jednom na nepovezanom `test_lab_recovery` (budžet od 100 ms za razmenu sa bazom), ponavljanje istog SHA prošlo; analiza i predlog u [integration-pr28.md](docs/integration/clipper-lab0/network-package/evidence/integration-pr28.md). PR #36 ostaje draft, nije odobren za merge ni primenu; stvarni LAB-0A NO-GO.

# Phase 3A.2.2 · LAB-0A mrežni paket: ispravke N1–N5 (neprimenjen) · draft PR #36

Nezavisna revizija PR #36 na `5932c75` bila je NO-GO (N1–N5). Ispravljeno, uz reprodukciju pre i posle ([dokazi](docs/integration/clipper-lab0/network-package/evidence/README.md), [tabela nalaza](docs/integration/clipper-lab0/network-package/11-dokazi-n1-n5.md)): **N1** manifest u tri faze `draft` → `consent` → `record` (potpis pre mreže, izvršenje posle, budući događaj odbijen); **N2** tačne faze 15/15/20/10, jedna sonda, pinovani identitet paketa 2, pun commit, potpis vezan za SHA-256 sadržaja uz nezavisnu potvrdu identiteta, kontrolisan neuspeh za neispravan tip; **N3** `guest_ops.py` (nepromenljiv baseline po pokušaju, vlasništvo, idempotentni koraci, odvojena autorizacija otvaranja i hitnog zatvaranja; svaka tačka prekida dokazana testom nad stvarnim fajlovima); **N4** dogovoreni redosled zatvaranja sa dokazom 401 pre zatvaranja puta (bez deljenja tokena); **N5** inventar svih isporučenih fajlova, vezivanje paket ↔ manifest ↔ odobrenje, provera punog UUID-a, fajla tokena i izvoza. Modul `test_lab0a_network.py`: 50 testova OK (18 prethodnih sačuvano), `nft -c` obe nft datoteke u izolovanom namespace-u, renderovanje determinističko. Stvarni LAB-0A ostaje **NO-GO** (B2–B6 otvoreni); ništa nije primenjeno, nijedan VM ni kredencijal. Za PR #36 nijedan CI nije pokrenut (osnova nije integraciona grana); to nije uspešan CI rezultat. PR #35 je spojen, PR #28 još nije spojen; PR #36 ostaje draft.

# Phase 3A.1.12 · LAB-0A mrežni paket pripremljen (neprimenjen) · stackovan na PR #28

Izrađen zaseban nacrt mrežnog paketa ([network-package](docs/integration/clipper-lab0/network-package/README.md)): topologija 127.0.0.1:18181 → QEMU `restrict=on` forward → gost proxy → nepromenjen API; generator i samo-čitanje provere (`lab/network/lab0a/lab0a.py`), skripte gosta koje bez `--apply` i odobrenja samo ispišu plan, preflight, verifikacija builda, rollback i zatvaranje, negativni scenariji (18 testova, sintetički ulazi), bilateralni runbook 60 min, B2–B6 sa dokazima, poruka Clipper Quick. Server ne ograničava `monitor` token na jedan UUID; to sprovodi samo Clipper adapter. Kriterijumi 95 % OK i ≤ 2 uzastopna ne-OK i dalje samo predloženi. Ništa nije primenjeno; stvarni LAB-0A NO-GO do B2–B6. Merge PR #28 čeka završetak PR #35.

# Phase 3A.1.10 · Clipper LAB-0A trajno zatvaranje sesije · draft PR #28, čeka završnu nezavisnu reviziju

`run()` i `poll()` na jednom mestu zatvaraju sesiju kad izvršenje nije uspešno (svaka semantička provera, transport, neočekivan odgovor, neočekivana greška); `result.session.closed` je tačno, a eksplicitan naknadni zahtev podiže `Halt` bez poziva transporta. Regresije ne zatvaraju sesiju ručno. 95 testova, matrica 40/40, zamrznuti paket 2 95/95, sadržaj 15 tabela nepromenjen. Dokazi: [evidence/phase3a110](docs/integration/clipper-lab0/evidence/phase3a110/README.md). Bez komunikacije sa gostom, mreže, VM-a, merge-a.

# Phase 3A.1.8 · Clipper LAB-0A završna fail-closed korekcija L-3b · draft PR #28, čeka završnu nezavisnu reviziju

`Run.http` je fail-closed za svaku kombinaciju: jedini izlaz koji dozvoljava nastavak je očekivan kod sa tačnim dokumentovanim telom; svaki drugi odgovor (drugi kod sa praznim, nečitljivim, nevalidnim, pogrešnog tipa ili strukture tela, pa i sa ispravnim telom tog drugog koda) beleži neuspeh, zatvara sesiju i staje bez daljeg zahteva. Sistematska matrica za run (live, fixture) i poll. Minimalna reprodukcija LAB317: 3 zahteva ukupno, 0 posle. HTTP 405 u fixture-u dokumentovan kao očekivanje zaključanih FastAPI 0.128.0 / Starlette 0.50.0, ne garancija produkcionog ugovora. 91 test, matrica 40/40, sadržaj 15 tabela nepromenjen. Dokazi: [evidence/phase3a18](docs/integration/clipper-lab0/evidence/phase3a18/README.md). Bez komunikacije sa gostom, mreže, VM-a, merge-a.

# Phase 3A.1.6 · Clipper LAB-0A završne korekcije L-3a i L-3b · draft PR #28, čeka završnu nezavisnu reviziju

L-1 i L-2 su prihvaćeni i nisu menjani. L-3a: telemetrija i sva poređenja podataka iz odgovora idu kroz `strict_equal` (bez `0 == False`); prihvata se samo `{"available": false, "reason": "supervisor_not_connected"}` sa pravim boolean-om. L-3b: očekivana odbijanja 401, 403, 404, 405 (DELETE, fixture) i 422 moraju imati tačno telo iz zamrznutog paketa 2; prazno ili drugačije telo prekida run bez daljih zahteva, bez izuzetaka. Regresije u run() i poll(); pad na `fe0c87a`, prolaz posle. Dokazi: [evidence/phase3a16](docs/integration/clipper-lab0/evidence/phase3a16/README.md). Lokalno 85 testova, matrica 40/40, i protiv `control_plane` zamrznutog paketa 2. Monitoring, OK/UNKNOWN/STALE i predloženi (nepotvrđeni) kriterijumi nepromenjeni. Bez komunikacije sa gostom, mreže, VM-a, merge-a.

# Phase 3A.1.4 · Clipper LAB-0A završne korekcije L-1, L-2, L-3 · draft PR #28, čeka nezavisnu reviziju

L-1: stvarni transport prihvata tačno `http://127.0.0.1:18181`; drugi portovi samo kroz `fixture_call` u izolovanom testnom okruženju, nedostižnom iz komandne linije. L-2: jednokratni run završava istim strogim dokazom kao monitoring (lista sa jedinstvenim `id` i `slot`, svaki kanal sa ETag-om, svaki ugrađen status); promenjen ETag uz isto telo pada; bez završnog dokaza nema PASS. L-3: status se validira prema ugovoru paketa 2 (nabrojive vrednosti, stvarni datumi sa vremenskom zonom, null pravila), a posle 503, greške transporta ili nevalidnog odgovora Engine ne vidi nijedan dalji zahtev, u oba režima (jedna sesija za sve zahteve). Monitoring razdvaja tehničko izvršenje od predloženih kriterijuma prihvatanja (najmanje 95 % OK, najviše dva uzastopna ne-OK), koji čekaju bilateralnu potvrdu. Dokazi pre i posle: [evidence/phase3a14](docs/integration/clipper-lab0/evidence/phase3a14/README.md). Lokalno 77 testova. PR #28 usklađen sa osnovom `19c25d6` običnim merge-om. Bez komunikacije sa gostom, mreže, VM-a, merge-a.

# Phase 3A.1.3 · Clipper LAB-0A korekcije L-1, L-2, L-3 · draft PR #28, čeka nezavisnu reviziju

L-1: transport probe-a je samo `http://` na loopback, samo GET šest ruta, bez automatskih preusmerenja, bez proksija iz okruženja, odgovor do 1 MiB; token ne može da stigne na drugi host. L-2: monitoring dokazuje stabilne podatke i ETag svih kanala na početku, najmanje svakih 60 s i završnom proverom bez koje nije prolaz; svaka greška prekida i pada. L-3: neočekivan HTTP kod (prvo 503), preusmerenje ili izostanak odgovora prekidaju run bez daljeg zahteva; statusni odgovori se strogo validiraju (sva polja, tipovi, doslednost). Reprodukcije pre i posle: [evidence/l1-l3-before-after.txt](docs/integration/clipper-lab0/evidence/l1-l3-before-after.txt). Lokalno 55 testa uključujući simuliranu 20-minutnu kampanju i pravi HTTP transport prema pravom Engine-u. Bez komunikacije sa gostom, mreže, VM-a, merge-a.

# Phase 3A.1.1 · Clipper LAB-0A korekcije spremnosti · draft PR #28, čeka nezavisnu reviziju

Potvrđeno šest GET endpointa, bez novih ruta. Probe zahteva preflight 200/200, slot 01 i UUID iz odgovora Engine-a, identitet po planu, izvršavanje svih obaveznih provera (live 21 samo GET za stvarni test, fixture 40 samo lokalno), i poredi samo stabilne podatke pre i posle (dinamičke samo po tipu). Beleže se samo dozvoljena polja. Mrežni predlog, razdvajanje čitanja od izmena gosta, LAB-0B (relativni TTL, monotono vreme, opoziv, razdvojena privilegija izdavanja) i izvršni plan sa blokadama su u [docs/integration/clipper-lab0/](docs/integration/clipper-lab0/README.md). Dogovoreni termin 60 min (15/15/20/10), zajednički manifest, bez namernog zaustavljanja supervisora. Lokalno 31 test. Gostu se ne pristupa, API ostaje na loopback-u, VM na `-nic none`. Ne zavisi od F2, F3, PR #23 ni paketa 3.

# Phase 1B.2.12 · Caller lab profil pripremljen · draft PR, čeka nezavisnu reviziju

M2 Listener je **ACCEPTED** ([sažetak testa](docs/phase1b2.11-listener-test.md), test se ne ponavlja). Odobrena je samo pripremna faza za izolovani Caller profil: gateway ograničenje na jedan unutrašnji pokušaj bez retry-a (`reconnect_policy.max_attempts`, podrazumevano ponašanje nepromenjeno), Caller šablon sa odvojenim loopback portovima 12020/12021, FFmpeg Listener izvor, migracija 007 (`eligible`), backend validacija i nft pravila po tačnom paru portova. Listener profil je funkcionalno nepromenjen. [Opis, testovi i plan primene](docs/phase1b2.12-caller-lab-profile.md). Nacrt [dijagnostike `evidence_unavailable`](docs/evidence-unavailable-diagnostics-plan.md) (80/100 ms nepromenjeni). Procedura ispravljena po reviziji Listener testa.

Nije izvršeno: boot VM-a, ISO, primena paketa, REST Start, mrežni pristup, radni server. Caller Live Start i produkcija su NO-GO. PR11-GW-1 otvoren, B2-LAB-1 trajno rešenje i SEC-INC-LAB-1 pre produkcije/mreže, N-1 i PR #18 odvojeni.

# Phase 1B.2.11 · PR #21 spojen (`22dabd8`) · drugi upgrade paket ponovo izgrađen · čeka ciljanu reviziju

`test_lab_recovery` je povremeno padao na `b615c29` jer authority sesija JIT-uje svaki upit (37 do 43 ms) dok tabele nisu analizirane. Ispravka je jedna linija u `Ledger._adopt` (`SET jit=off`), limit od 100 ms nepromenjen, bez retry-a. [Dokazi](docs/phase1b2.11-authority-jit.md). PR #13, #17 i Proxy modul #14 su očuvani. Prvi paket iz PR #19 više nije kandidat; PR #19 je usklađen sa osnovom i paket ponovo izgrađen (nije primenjen).

# Phase 1B.2.10 · drugi upgrade paket pripremljen · čeka Codex ciljanu reviziju

PR #17 je spojen (`a188032`, tree identičan pregledanom `02d90fd`). Za VM koji je na `3581146` pripremljen je [drugi ciljani paket i alat](docs/phase1b2.10-recovery-guard-upgrade.md) (draft PR). Nije primenjen: VM nije pokretan, ISO nije pravljen, Start nije poslat. T-1 (razlog odbijanja Authority-ja) je zaseban test-only PR. PR11-GW-1 je otvoren, N-1 odvojen. Novi Live Start i produkcija ostaju NO-GO.


# Phase 1B.2.9 · laboratorijski profil bez automatskog recovery-ja · draft PR, čeka Codex reviziju

PR #13 je spojen (`9ca799a`), a VM je 17.12.2026 ciljano nadograđen na `3581146` (sve provere prošle, slot `stopped`, gateway nije pokretan). B2-LAB-1 je prihvaćen samo za izolovani lab pod Codex uslovima. Ova celina tehnički sprečava automatski drugi Start u lab profilu ([rezultati i plan primene](docs/phase1b2.9-results.md)). Nije primenjena na VM: potreban je drugi ciljani paket i posebno odobrenje. Novi Live Start i produkcija ostaju NO-GO.

## Istorija

# Phase 1B.2.7.4 · B-2 poreklo procesa · čeka ciljanu potvrdu

Bez upisanog `start_job` proces se više ne usvaja kao potvrđen ([rezultati](docs/phase1b2.7.4-results.md)). B-1 i U-3 su prihvaćeni. Preostala slabost je [B2-LAB-1](docs/risk-b2-lab-1.md): predloženo uslovno prihvatanje samo u izolovanom lab VM-u, nije potvrđeno; blokada za radni server i produkciju. Merge, nadogradnja i Start ostaju NO-GO.

## Istorija

# Phase 1B.2.7.3 · B-1, B-2 i U-3 ispravljeni · čeka ciljanu potvrdu

Ciljane ispravke nalaza [revizije](docs/reviews/phase1b2.7.2-pr13-codex-2026-12-17.md) u draft PR #13 ([rezultati](docs/phase1b2.7.3-results.md)). VM nije pokretan ni menjan. Merge, nadogradnja i novi Start ostaju NO-GO do potvrde i odobrenja.

## Istorija

# Phase 1B.2.7.2 · nalazi revizije PR #13 ispravljeni · čeka ciljanu potvrdu

L-1 (nedovršen Start) i U-1 do U-4 sa rollback-om su ispravljeni u draft PR #13 ([rezultati](docs/phase1b2.7.2-results.md)). Proba nadogradnje u dvojniku iz prihvaćenog APP ISO-a prolazi. VM nije pokretan ni menjan. Merge, nadogradnja i novi Start su NO-GO do nove revizije i odobrenja.

## Istorija

# Phase 1B.2.7.1 · L-1 i L-2 ispravljeni u kodu · čeka reviziju

Uzroci su reprodukovani: razdvojeno čitanje systemd stanja (L-1) i SIGTERM writer podprocesu zbog `KillMode=control-group` (L-2). Ispravke su u grani `fix/phase1b2.7.1-lifecycle` ([rezultati](docs/phase1b2.7.1-results.md)). Instalirani VM nije menjan; [ciljana nadogradnja](docs/lab-upgrade.md) čeka odobrenje. Novi Start je NO-GO.

## Istorija

# Phase 1B.2.7 · FIRST LIVE FAIL · 17.12.2026.

[Jedini odobreni Start](docs/phase1b2.7-results.md) stigao je do Listener-a i karantina backend pre izvora. Stop succeeded, dokaz izlaska potvrđen, markeri uklonjeni, VM ugašen. Systemd beleži izlaz 3. Novi Start nije odobren.

## Istorija

# Phase 1B.2.6 · čista instalacija potvrđena · čeka odluku o prvom Start-u

PR #12 je spojen (`ab09fc3`), oba CI workflow-a su prošla. Čista instalacija bez korekcija, pet kontrolnih servisa i negativne provere su prošli; slot 01 je `stopped` ([rezultati](docs/phase1b2.6-results.md)). Prvi Start je NO-GO: nije odobren, PR11-GW-1 je otvoren. Novi nalaz N-1 (gašenje baze pri reboot-u). Gateway nije pokretan.

# Phase 1B.2.6 · ispravke R-2 do R-4 čekaju potvrdu · NO-GO za Start

Dijagnostička instalacija na potrošnom overlay-u prošla je do kontrolnih servisa i negativnih provera ([rezultati](docs/phase1b2.6-results.md)). Ona nije prihvaćena instalacija. Potrebni su nezavisna potvrda, merge i ponovljena instalacija od čistog overlay-a. PR11-GW-1 je otvoren.

## Prethodni pokušaj · R-2

PR #11 je spojen (`02e4bbf`), oba CI workflow-a su prošla. U gostu je R-1 potvrđen kao rešen, a `runtime.sh` sada pada na neispravnoj sintaksi `reader.nft` ([rezultati](docs/phase1b2.6-results.md)). Baza i kontrolni servisi nisu pokretani. Overlay je vraćen na čist. PR11-GW-1 je otvoren. Gateway nije pokretan.

## Prethodni pokušaj · R-1

PR #10 je spojen (`962e7be`). Praktična instalacija je stala: `runtime.sh` pada na proveri inventara ([rezultati](docs/phase1b2.6-results.md)). Overlay je vraćen na čist. Gateway nije pokretan.

[B2](docs/phase1b2.5-results.md) iz [ciljane revizije](docs/reviews/phase1b2.5-pr10-b1b2-codex-2026-12-16.md) je ispravljen, B1 je prihvaćen. PR #10 ostaje draft. Instalacija u gostu nije izvršena. Gateway provenance i GW-SRT-1 su otvorene odluke.

[B1 i B2](docs/phase1b2.5-results.md) iz [nezavisne revizije](docs/reviews/phase1b2.5-pr10-codex-2026-12-16.md) su ispravljeni i pokriveni testovima. PR #10 ostaje draft. Instalacija u gostu nije izvršena. Gateway provenance i GW-SRT-1 su otvorene odluke.

[Rezultati](docs/phase1b2.5-results.md) · D-1 i D-1b prolaze na dvojniku i PostgreSQL-u. Dva offline medija, APT simulacija bez nerešenih zavisnosti i [instalacioni vodič](docs/lab-installation.md). PR #10 ostaje draft. Prazan gost i streaming jezgro su nepromenjeni. Javni lifecycle 501.

[PR #8](https://github.com/Hitman2002/kliper-media-engine/pull/8) je spojen na feature/local-media-pipeline kroz 1076155a853146be7f18a7ecb6097f2535b5a428. Oba integraciona workflow-a su prošla. [Kod i izolovani testovi za slot 01](docs/phase1b2.4-results.md) čekaju nezavisno prihvatanje. HTTP 501 ostaje. VM, instalacija, prvo paljenje i shared-server pilot su blokirani. G-1–G-3 i P-2 imaju implementaciju za proveru. Garancije R-4/R-5 na stvarnom OS-u ostaju otvorene.

## Istorija Phase 1B.2.3

[Nezavisna potvrda](docs/reviews/gwflake1-acceptance-2026-12-16.md) prihvata GW-FLAKE-1 i streaming jezgro. GW-SRT-1 ostaje otvoren uz uslovno prihvatanje za integraciju i razvoj. Lokalno 34/35, četiri CI provere uspešne. Uzrok koda 10 nije potvrđen.  Pre izgradnje artefakta za prvo paljenje zatvoriti GW-SRT-1 ili posebno prihvatiti rizik.

[PR #7](https://github.com/Hitman2002/kliper-media-engine/pull/7) integrisao je odobreni 35479e7 i dokumentaciju 451289c kroz merge f43f324d59abe53842a4bac929e84cb2af7b562e. [Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49605156092) i [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49605156257) prošli su na merge SHA-u. B-1–B-4 su prihvaćeni. [Faza 1B.2.3](docs/phase1b2.3-results.md) je [nezavisno prihvaćena uz uslove](docs/reviews/phase1b2.3-acceptance-2026-12-15.md). Nema provisioninga, stvarnog Start-a ili odobrenja za shared-server pilot.

**Phase 1B.1 je integrisana.** [PR #6](https://github.com/Hitman2002/kliper-media-engine/pull/6) je spojen običnim merge commitom `e779128c8565f03fb5b5da7d51a284c53f62a6d7`. [Channel Manager CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49429397504) i [Gateway CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49429397480) prošli su na istom integrisanom SHA-u. [Nezavisna re-revizija](docs/reviews/phase1b1.1-acceptance-2026-12-15.md) ostaje merodavna za uslove. [Dizajn supervisora](docs/adr-phase1b2-supervisor.md) je uslovno prihvaćen. [DB osnova](docs/phase1b2.1-results.md) je dobila CHANGES REQUIRED. [Ciljane ispravke](docs/phase1b2.1-remediation-results.md) su lokalno proverene. [Testni worker](docs/phase1b2.2-results.md) je prošao lokalne regresije. Oba commita su nezavisno prihvaćena uz uslove. Shared-server pilot je blokiran.

**Phase 1A.3 APPROVED.** Na `54f1515bcd57250a501fbb5cf139b48d6b782cf9` svih deset kanala ima najmanje 3609,600 s A/V pokrića. [Završni rezultati](docs/phase1a3-final-results.md) beleže 18.018 HLS segmenata i 37,886 GiB snimaka. Phase 1A.2 je prihvaćena. Shared-server pilot ostaje blokiran.

[Nezavisna revizija](docs/reviews/phase1a3-final-acceptance-2026-12-14.md) potvrđuje potpune snimke i prihvata lokalni profil. [Dokumentacioni SHA 92b340a3d587948821e135ede775d91e55809b2f](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49382634375) sadrži originalne rezultate. Svaki Media Sink je pre merenja imao jedan očekivani reconnect. Uzrok retransmisija od 0,22% ostaje otvoren. Kratki prozori mogu preceniti trend memorije.

**Phase 1B APPROVED WITH CONDITIONS.** Phase 1A.3 je integrisana u `21f7e8d463125d9815d7fbf09a48ea27946e66d8` uz [zeleni CI](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49404842108). [Phase 1B.1](docs/phase1b1-results.md) implementira konfiguraciju, autorizaciju, perzistenciju i audit. Kontrolni sloj je prihvaćen uz uslove iz nezavisne re-revizije i integrisan. [Plan implementacije](NEXT_TASK.md) polazi od integrisanog SHA. Za buduće probe uvrstiti automatsku proveru celih snimaka posle testa. Privatne originale, kontrolne sume i inventar čuvati van privremenih direktorijuma. Brisanje snimaka i testnih direktorijuma zahteva posebno odobrenje vlasnika.

## Lokalna priprema 1A.3

Osnova je [integrisani SHA 9a2e783793b3623df3b176a10babb2f89f6b0ffb](https://github.com/Hitman2002/kliper-media-engine/commit/9a2e783793b3623df3b176a10babb2f89f6b0ffb) posle [PR #4](https://github.com/Hitman2002/kliper-media-engine/pull/4) sa [uspešnim CI-jem](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49297782914).

Na grani `feature/phase1a3-ten-channel-soak` [ispravke H01–H05](docs/phase1a3.1-results.md) prošle su kratku proveru sa 10 aktivnih HLS čitalaca na `5493f6afb5f5ca0fcba3320b8dc98c9194a1d85c`. Zajednički interval 35,046 s, 190 segmenata, bez utvrđenog gubitka. MediaMTX memorija je još rasla. Nije potvrđen dugotrajan kapacitet. [Nezavisna revizija](docs/reviews/phase1a3.1-acceptance-memory-2026-12-14.md) prihvatila je H01–H05.

[Produžena kalibracija](docs/phase1a3.2-results.md) na `44c54a53f8f5fd386128eaba07e4fe9354199e03` posle [zelenog CI-ja](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49342767034) i GO preflight-a završila se sa **FAIL**. Tokom 610,153 s potvrđeno je 3060 segmenata bez prijavljenog gubitka. Vrh MediaMTX-a je 1681,40 MiB, trend −0,29 MiB/min. Pad krajnjih medijana od 67,27 MiB prekoračio je apsolutnu granicu 64 MiB. [Nezavisna revizija](docs/reviews/phase1a3.2-memory-acceptance-2026-12-14.md) potvrdila je funkciju i dala uslovno mišljenje o memorijskoj stabilnosti. [Phase 1A.3.3](docs/phase1a3.3-results.md) uvodi jednostrane kriterijume, HLS potvrdu i aktivni preventivni prag. Za sat rada primenjen je [operativni vodič](docs/phase1a3.md).

## Šta je potvrđeno

- [Phase 0](docs/poc.md) i [0.1](docs/phase0.1-results.md) daju osnovu za SRT. [1A.1](docs/phase1a1-results.md), [1A.1.1](docs/phase1a1.1-results.md) i [1A.1.2](docs/phase1a1.2-results.md) pokrivaju native gateway i pouzdanost prenosa.
- [1A.2](docs/phase1a2-results.md) povezuje lokalni gateway, dva izlaza i Live HLS. [1A.2.1](docs/phase1a2.1-results.md) donosi ispravke B1–B5 i razvojne zaštite. [1A.2.2](docs/phase1a2.2-results.md) zatvara R01, R02, R03 i R05. [Prethodna revizija](docs/reviews/phase1a2.2-targeted-review-2026-12-14.md) ostavila je R04-A i R04-B otvorenim.
- [1A.2.3](docs/phase1a2.3-results.md) zatvara oba nalaza. [Originalni nezavisni izveštaj](docs/reviews/phase1a2.3-final-review.md) potvrđuje R04-A i R04-B na 467e402, 42/42 razvojna i 9/9 safe-stop testova. Mreža bez dokaza vlasništva ostaje netaknuta. Gašenje podnosi nestanak sender-a sa automatskim brisanjem i prijavljuje stvarne Docker greške.

## Evidencija integracije

Cilj je [feature/local-media-pipeline](https://github.com/Hitman2002/kliper-media-engine/tree/feature/local-media-pipeline), počev od `ec8583823e7ed66052969ce17d749243e457a127`. Obični merge commit-i čuvaju istoriju. Svaki link u poslednjoj koloni vodi do provere stvarnog merge commita.

| Grana i PR | Odobreni SHA | Provera pre spajanja | Merge SHA i CI |
|---|---|---|---|
| [dev/zorin-linux-setup #1](https://github.com/Hitman2002/kliper-media-engine/pull/1) | `dfe90dd6a81167255011654e414a59a600991504` | [PASS](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49163740441) | `67823921883c7062bd85bb00a31ada9b0bbbba97` [PASS](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49286197915) |
| [fix/media-pipeline-acceptance #2](https://github.com/Hitman2002/kliper-media-engine/pull/2) | `467e4029040c68a7bbed2f7f062a0a20c434df41` | [izvor PASS](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49280974086) · [PR PASS](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49286244649) | `f7045ae146a9cf211346773e519173cd430250f0` [PASS](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49290016568) |
| [docs/project-scope-clarification #3](https://github.com/Hitman2002/kliper-media-engine/pull/3) | `b0df942764e1d97639aa12d79df0eb6928b1bbef` | [PR PASS](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49290029451) | `6722b9c0c8a21eceb30fb3963886fe5ef82f5144` [rezultat](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49293756232) |

Završni dokumentacioni PR sa grane `docs/phase1a2-handoff` dodaje ovu evidenciju. Za konačni SHA i rezultat posle spajanja koristi GitHub evidenciju. Na svežem klonu proveri da SHA testiranog checkout-a odgovara izabranom uspešnom push run-u. Na kasnijim verzijama u istoriji pronađi merge dokumentacionog PR-a.

```sh
git fetch origin
git log -5 --first-parent --format='%H %s' origin/feature/local-media-pipeline
gh run list --branch feature/local-media-pipeline --event push --limit 5 --json headSha,conclusion,url
```

## Otvoreni rizici

- **Lokalno.** Pre starta proveriti RAM marginu, rast MediaMTX memorije, disk i izdvojene resurse. Aplikativna rezerva nije atomska. SRT prihvatanje ne potvrđuje isporuku. Pratiti nepotvrđena zatvaranja, odstupanje raspoređivača, health na disku za snimanje i posledice zastoja writer-a. Stara dev mreža bez oznake ostaje na mestu. Up i send je odbijaju. Za soak koristiti nezavisan projekat.
- **Prenosivost.** WSL sa Docker Desktop-om zahteva stvarni runtime test. Zorin rezultati ga ne pokrivaju.
- **Pre produkcije.** Istražiti retransmisije i UDP bafere, testirati WAN gubitke, prekide izvora i oporavak, duže trajanje, više istovremenih HLS gledalaca po kanalu, različite bitrate, GOP i video profile. Definisati storage retention, kvote i kapacitet za oko 38 GiB/h na ovom profilu.
- **Pre servera.** Ostaju TSan upozorenja i provera oporavka mutex-a, filesystem kvota, deploy identitet, usklađivanje ADR-011 sa pravilima izolacije i [raniji nalazi R1–R3, N12, M1 i R8](docs/reviews/phase1a2-zorin-review-2026-12-13.md). Zelen CI ne daje dozvolu za pilot ili deployment.

[Obim](PROJECT_CONTEXT.md) · [Naredni zadatak](NEXT_TASK.md) · [Roadmap](docs/roadmap.md) · [Standard dokumentacije](docs/documentation-plan.md)

## Paralelna Phase 2C

[Proxy Video](docs/proxy-video.md) · Implementiran samostalan MPEG-TS potrošač sa Live HLS, mapom kadrova i redom za DVR. Provereno na lokalnim sintetičkim CPU parovima. Integracija sa servisima i provera na NVIDIA hardveru ostaju otvorene.

## Phase 2C.2 · Proxy Contract 2.0

[Implementiran Proxy deo i primeri za DVR](docs/proxy-contract-v2.md). Lokalni CPU testovi su prošli. Trajni v2 prijem i zajednički adapter ostaju za DVR integraciju.

[Phase 2C.2 · P1](docs/proxy-contract-v2.md) · Proxy ograničava istoriju gubitaka na 128 opsega. Zajednički test sa DVR 5df1335 potvrđuje prijem završetka sa 1026 prvobitnih opsega i očuvanje stvarnih rupa.

[Proxy P1 · watchdog](docs/proxy-contract-v2.md) · Usklađeno sa osnovom a188032 posle PR #13 i #17. Rok od 50 ms proveren pri zadržavanju ostatka poruke 600 ms. Lokalno prošla 22 postojeća testa i dve nove regresije.

## QA-1.1 · Deterministic Media Fixtures

Na zasebnoj QA grani implementiran i lokalno proveren referentni skup deset kratkih izvora sa dve audio trake, nezavisnim validatorima i PTS ugovorom. 12 QA testova i 30 ciljanih postojećih regresija prolazi. [Vodič, ograničenja i dokazi](docs/qa-1.1-media-fixtures.md). Predmet je nezavisne revizije draft PR-a.

## QA-1.1 integracija i QA-1.2

QA-1.1 je prihvaćen na `70f5639eea2cbb68c4a38d30bf9322d27e800087` i integrisan kroz PR #34 na `0d16d52b470e38afea8c239d710e7f1fbc62cc65` nakon zelenog post-merge CI-ja PR #28. Gateway, Channel Manager, DVR i Admin Frontend post-merge CI su uspešni. DVR-T ostaje otvoren i prag se ne menja. QA-1.2 lokalni draft uvodi [stvarnu Proxy semantičku proveru](docs/qa-1.2-proxy-content.md) sa 20 sesija source/half i očuvanim QA-1.1 referencama. Nezavisna revizija QA-1.2 je sledeća kontrolna tačka.
