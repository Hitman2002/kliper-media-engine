# Kliper Media Engine · Nezavisna ciljana revizija 1A.2.2
14. decembar 2026. · Zorin Linux · lokalni Docker Engine

[fix/media-pipeline-acceptance](https://github.com/Hitman2002/kliper-media-engine/tree/fix/media-pipeline-acceptance) · [69adb9676e873972c947c114c5e10a801d608ea2](https://github.com/Hitman2002/kliper-media-engine/commit/69adb9676e873972c947c114c5e10a801d608ea2) · [diff od f49dda925e2e1a7bba92a68d24906d68abbb6f7a](https://github.com/Hitman2002/kliper-media-engine/compare/f49dda925e2e1a7bba92a68d24906d68abbb6f7a...69adb9676e873972c947c114c5e10a801d608ea2) · [CI 49269745912, SUCCESS](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49269745912)

**Phase 1A.2.2 i lokalna Phase 1A.3 — CHANGES REQUIRED.** Otvoren je R04. Lokalni test deset kanala tokom 60 minuta odložiti dok se ne potvrdi bezbedno gašenje. **Shared-server pilot — CHANGES REQUIRED** i posle lokalnog zatvaranja R04 zbog posebnih serverskih uslova.

| Nalaz | Odluka | Glavni dokaz |
|---|---|---|
| R01 | APPROVED | Monotoni rok i zajednički budžet potvrđeni kontrolisanim buđenjem i blokadom oba writer-a. |
| R02 | APPROVED | Bilans po sink-u tačan tokom rada, pri limitu, smrti i posle gašenja. |
| R03 | APPROVED | Na 12 MiB ostaje 10 MiB. Potvrđeni preflight po filesystem-u i dva konkurentna writer-a u granicama aplikativne provere. |
| R04 | CHANGES REQUIRED | Brisanje nedokazano sopstvene mreže i neuspešan down sa automatskim uklanjanjem sender-a. |
| R05 | APPROVED | CI izuzetak važi samo za marker. Provere endpoint-a i serverskih resursa ostaju aktivne. |

## R04 · Dve reprodukcije van standardnog paketa

[dev/local_docker.py, linije 121–170](https://github.com/Hitman2002/kliper-media-engine/blob/69adb9676e873972c947c114c5e10a801d608ea2/dev/local_docker.py#L121-L170) i [dev/kliper-dev.sh, linija 56](https://github.com/Hitman2002/kliper-media-engine/blob/69adb9676e873972c947c114c5e10a801d608ea2/dev/kliper-dev.sh#L56). Dokazi su u ownership.py i ownership.log. Po opozivu stvarnog markera pozvan je safe_stop iz neizmenjenog modula. U procesu testa zamenjeno je samo ime projekta nasumičnim imenom za svaki slučaj. Svi resursi, uključujući simulirani drugi checkout, napravljeni su za reviziju.

1. **Mreža drugog checkout-a.** Compose 2.40.3 u zasebnom privremenom direktorijumu napravio je projekat sa internom mrežom dev. Proverena je oznaka working_dir kontejnera. Posle uklanjanja tog kontejnera ostala je prazna mreža. Poziv safe_stop(True) iz revizijskog checkout-a uklonio ju je po ID-u. Isti rezultat dala je mreža sa eksplicitno drugačijim working_dir i config_files. Ime projekta, ime mreže i odsustvo stranih priključaka ne dokazuju poreklo prazne mreže. U stvarnom okruženju oba checkout-a mogu koristiti fiksno ime kliper-engine-dev.
2. **Aktivan sender sa --rm.** Testni sender sa odgovarajućim oznakama i automatskim brisanjem zaustavljen je uspešno. Ponovno rm istog ID-a vratilo je grešku o započetom brisanju ili nepostojećem kontejneru. down se završio greškom pre uklanjanja mreže koja je po ID-u ostala prisutna. Ovo je simulacija načina rada compose run --rm sa sleep umesto prenosa.

**Pozitivne kontrole.** Bez markera stop je zaustavio sopstveni kontejner, down ga je uklonio sa mrežom. Kontejner drugog checkout-a ostao je aktivan. Standardni testovi potvrđuju odbijanje cele mešovite grupe, očuvanje volumena i odbijanje pogrešnih oznaka, servisa, imena, priključaka i zabranjenih okruženja. Oštećen marker i pogrešan identitet za pokretanje pokriveni su simulacijom. Samo zaustavljanje ne koristi marker kao dokaz vlasništva.

**Uslov za zatvaranje.** Pre bilo koje izmene proveriti nezavisan dokaz porekla mreže vezan za checkout, na primer namensku oznaku pri kreiranju ili evidentirani ID. Odbiti kontradiktorne oznake i očuvati praznu mrežu nepoznatog porekla. Posle stop proveriti stanje prethodno potvrđenih ID-jeva, ograničeno sačekati AutoRemove, ukloniti samo preostale sopstvene resurse i prijaviti stvarne greške. Dodati regresije za oba slučaja, ponovljeni down i mešovitu grupu sa sender-om. Ponoviti R04 bez markera, razvojne zaštite i CI na novom SHA. Nema razloga ponavljati arhitektonsku reviziju.

## Merenja

- **R01.** Deterministički test sa zamenjenim satom i nanosleep je prošao. Prethodni deadline.c zasebno meri dve brave bez zajedničkog budžeta. U shared.c sa zajedničkim budžetom izmereno je 20,034 + 2,048 ms. Sa prinudnim kašnjenjem buđenja od 30 ms po bravi bio je tačno jedan sleep po bravi, ukupno 60,180 ms. Posle detektovanog isteka sledi neblokirajući pokušaj bez novog čekanja. Druga brava ima minimum 2 ms po ADR-018. Nominalnih 20 + 2 ms ne garantuje Linux vreme izvršenja. U stvarnom testu oba zaključana sink-a na 0,5 CPU imala su 20,054 i 2,049 ms, prekoračenja 54 i 49 µs. Ingest je nastavio, a gubici su upisani. Prošle su i provere robust mutex stanja.
- **R02.** Za svaki aktivni sink zasebno važi received = written ili srt_accepted, uvećano za queue_occupancy, in_flight, dropped, unknown i unobserved, sve u bajtovima. Brojači lock gubitaka ne sabiraju se ponovo. Na File limitu 5.287.500 = 199.176 + 5.088.324. Posle smrti Media writer-a 6.367.936 = 789.976 + 5.577.960. Obe razlike ostale su nula posle shutdown-a. Test prisilne smrti usred bloka za oba sink-a pokazao je prelaz in_flight u unknown samo jednom. Dok su obe brave bile zauzete, šest uzoraka po sink-u imalo je 56.212 i 73.320 unobserved bajtova. Posle oporavka oba su pala na nulu. Redosled šest vrednosti u snapshot.log odgovara gornjoj formuli. Pri pauzama MediaMTX od 2 i 2,8 s transport je prijavio 1.109.876 i 1.971.416 odbačenih bajtova uprkos nultom sink drop-u. Pri smrti writer-a zabeleženo je osam nepotvrđenih paketa. SRT prihvatanje ne dokazuje isporuku primaocu.
- **R03.** Na tmpfs 12 MiB zapisano je 2.094.460 B, odbačeno 3.183.828 B i ostalo tačno 10.240 KiB. File je prijavio Error/output_reserve, a ingest je nastavio. Kontrola sa 8 KiB bez rezerve dala je output_no_space. Prošli su testovi smanjenja prostora tokom rada i dva writer-a na istom filesystem-u uz toleranciju 2 × 4 KiB. Preflight grupiše preostali rast po st_dev i proverava zbirni limit. Različiti filesystem-i provereni su simulacijom. fstatvfs i upis nisu atomski.
- **R05.** Pregledane su ulazne putanje test_gateway, broadcast_probe i test_pilot_isolation. GITHUB_ACTIONS=true preskače marker, a lokalni socket, kontekst, override-i i serverska okruženja ostaju provereni. Negativni testovi koriste zamene Docker CLI-ja i simulaciju servera. Udaljeni daemon nije kontaktiran.

## Regresija i granice dokaza

Lokalno je prošlo 34 razvojnih testova, 11 acceptance, 6 dodatnih gateway, 2 safe_stop, 1 partial write i 1 broadcast. Release remediation prolazi 7 od 8 uz jedan očekivani preskok koji zahteva hook. Sa hook-ovima su prošli writer_lock i remediation, ukupno 16/16 i zasebno 16/16 uz ASan/UBSan. GitHub CI je prošao za isti SHA uključujući sanitizer korake. Ovi brojevi ne uključuju dodatne negativne reprodukcije R04. B1–B5 obuhvataju smrt procesa, odliv podataka pri gašenju, transportne gubitke, limite i blokirane brave. Provera prelaska 2 GiB koristi prethodno proširen fajl. Raniji puni upis od nule preko 2 GiB nije ponavljan.

| Normalan profil, 60 s | Prijem = File = SRT prihvaćeno | Ulazni, sink i sender gubici | Kontinuitet |
|---|---:|---:|---|
| 8 Mb/s | 67.117.128 B | 0 | da |
| 15 Mb/s | 119.324.164 B | 0 | da |

Odvojeni 720p50 broadcast test uključio je dekodiranje snimka. Ovo su jednokanalna merenja. Nisu dokaz kapaciteta deset kanala.

## Rizici i sledeći korak

- **Blokira lokalni test** otvoren R04. Pre pokretanja potvrditi izolovan projekat i čišćenje, budžet svih izlaza po filesystem-u i dodatni prostor za HLS, health i druge upise. Deset novih fajlova po 8 GiB traži 80 GiB ukupnog limita i još 2 GiB rezerve na zajedničkom filesystem-u uz te postavke. Podrazumevani budžet od 20 GiB je premali. Prekinuti test pri gubitku, trajno neusaglašenom bilansu, zastareloj telemetriji, OOM, nestanku writer-a ili dostizanju rezerve.
- **Ne blokira samo po sebi kontrolisani Zorin test** kašnjenje raspoređivača, simuliran WSL, otvorena TSan upozorenja iz prethodne faze (67/97 bez/sa hook-ovima, ovde nisu ponavljana), nepotpuni završni SRT brojači i neatomska aplikativna rezerva na izolovanom disku sa dovoljno prostora. Pratiti memoriju MediaMTX, transport, kontinuitet i sve kategorije bajtova. WSL runtime potvrditi na Windows-u pre tvrdnje o podršci.
- **Pre produkcije ili deljenog servera** uvesti stvarnu filesystem kvotu, razrešiti TSan nalaze i proveriti oporavak mutex-a, pouzdanost health zapisa i završne transportne statistike. Zatvoriti ranije serverske nalaze R1–R3, N12, M1 i R8, identitet za deploy i konflikt ADR-011 sa pravilima izolacije projekta. Server nije testiran.

Integracija nije odobrena. Posle zatvaranja R04 i zelenog CI-ja predloženi redosled je zbirni PR iz fix/media-pipeline-acceptance u feature/local-media-pipeline uz očuvanje istorije, zatim zatvaranje zamenjenog [draft PR #1](https://github.com/Hitman2002/kliper-media-engine/pull/1) jer je dev/zorin-linux-setup već predak fix grane. Potom zasebni PR iz docs/project-scope-clarification na feature uz novi diff i CI. Pre soak testa evidentirati tačan integrisani SHA. [Odobreni obim](https://github.com/Hitman2002/kliper-media-engine/tree/b0df942764e1d97639aa12d79df0eb6928b1bbef) ostaje streaming, DVR i Live/DVR HLS. Obrada i eksport klipova pripadaju glavnoj aplikaciji.

Pregledani su phase1a2.2-results, evidence/phase1a2.2, nezavisna revizija 1A.2.1, local-media-pipeline, ADR-018 i relevantni diff. Testovi su rađeni van radnog stabla na arhivi tačnog SHA. Opozvan je privremeni opt-in i potvrđeno odbijanje standardnog pristupa. Testni resursi i tri revizijska taga su uklonjeni bez globalnog prune-a. Oba originalna kontejnera ostala su zdrava sa istim ID-jevima. Git je čist. Nije bilo izmene koda, commita, integracije, jednosatnog testa, pristupa radnom serveru, staging promena ili deployment-a.
