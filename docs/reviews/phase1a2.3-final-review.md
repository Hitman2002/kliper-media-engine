# Kliper Media Engine · Ciljana revizija 1A.2.3
14. decembar 2026. · Zorin Linux · [fix/media-pipeline-acceptance](https://github.com/Hitman2002/kliper-media-engine/tree/fix/media-pipeline-acceptance)

[467e4029040c68a7bbed2f7f062a0a20c434df41](https://github.com/Hitman2002/kliper-media-engine/commit/467e4029040c68a7bbed2f7f062a0a20c434df41) · [diff od 69adb9676e873972c947c114c5e10a801d608ea2](https://github.com/Hitman2002/kliper-media-engine/compare/69adb9676e873972c947c114c5e10a801d608ea2...467e4029040c68a7bbed2f7f062a0a20c434df41) · [GitHub CI SUCCESS](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49280974086)

| Predmet | Odluka | Osnov |
|---|---|---|
| R04-A | APPROVED | Uklanja se samo dokazana sopstvena mreža. |
| R04-B | APPROVED | Gašenje podnosi nestanak sender-a i prijavljuje greške. |
| Phase 1A.2.3 | APPROVED | Oba preostala nalaza zatvorena na traženom SHA. |
| Phase 1A.3 lokalno | APPROVED WITH CONDITIONS | Pre starta potvrditi kriterijume ispod. Kapacitet tek treba izmeriti. |
| Shared-server pilot | CHANGES REQUIRED | Ostaju raniji serverski nalazi, kvota, izolacija, identitet za deploy i TSan. |

## Dokazi

Pregledani su rezultati i evidencija 1A.2.3, prethodna nezavisna revizija i relevantni diff. Lokalno su prošla 42/42 razvojna testa i 9/9 safe-stop testova. Ponovljena je reprodukcija iz 1A.2.2 bez markera sa lokalnom Alpine slikom, zatim varijanta sa oznakom vlasnika na dve sopstvene mreže.

- **R04-A.** Prazna Compose mreža iz drugog direktorijuma i mreže bez oznake ostale su prisutne. Sopstvena označena mreža je uklonjena. Tuđi priključeni kontejner blokirao je gašenje. Dodatna simulacija promene vlasnika između provera sprečila je uklanjanje. Pravi shell wrapper uz simulirani Docker CLI odbio je up i send pre Compose-a. Ne pokretati konkurentne izmene projekta tokom provere i uklanjanja.
- **R04-B.** Prošli su aktivni Compose sender sa --rm, nestanak posle inspect, ponovljeni down i stop koji čuva standardne kontejnere. Naknadno priključenje kontejnera izazvalo je stvarnu Docker grešku active endpoints. Greška je prijavljena, mreža sačuvana.

## Predlog uslova za Phase 1A.3

1. Koristiti nezavisan projekat, označene mreže, jedinstvene portove, putanje, ID-jeve sesija i izlaze. Pre starta proveriti kontrolisano gašenje samo tog projekta. Aktivni dev stack i njegovu staru mrežu ostaviti netaknute.
2. Pripremiti 10 različitih unapred enkodiranih izvora sa proverljivim oznakama slike i zvuka. Slati stream copy kroz 10 nezavisnih SRT kanala. Meriti najmanje 60 minuta istovremenog rada od spremnosti poslednjeg kanala. Proveriti da planirani mux bitrate staje u limit sa rezervom.
3. Zahtevati najmanje 150 GiB slobodno pre starta, 8 GiB po File Sink-u i najmanje 80 GiB zbirno za snimke. Po filesystem-u posebno sabrati rast snimaka, HLS, health, izvore i rezervu. Ako zbir zahteva više od 150 GiB, primeniti viši prag.
4. Početni zbirni RAM limit testnih procesa je 7,75 GiB. Ostaviti prostor za OS i postojeće servise. Na svakih 5 s beležiti CPU, throttling, RAM, swap, OOM, slobodan prostor, I/O, PID, restarte, health i SRT statistiku. Pri svakom osvežavanju proveriti HLS sekvence, dostupnost segmenata, vremenske oznake i identitet sadržaja po kanalu.
5. Za svaki sink proveravati da prijem odgovara zbiru upisanih ili SRT-prihvaćenih bajtova, reda, in-flight, dropped, unknown i unobserved. Posle pražnjenja svi dodaci moraju biti nula. Posebno proveriti transportne gubitke i sadržaj snimka i HLS-a.
6. **Neuspeh i prekid** pri mešanju kanala, prekidu HLS kontinuiteta, potvrđenom gubitku, nejednakom bilansu, unknown bajtovima, trajnom unobserved stanju, OOM, restartu, gubitku procesa ili telemetrije, ugroženoj rezervi ili dostizanju limita. Predloženi prag za trajno stanje je tri uzastopna uzorka. Zaustaviti testne izvore, ograničeno sačekati pražnjenje, sačuvati završne brojače i logove, zatim ugasiti samo proverene testne ID-jeve. Pri nejasnom vlasništvu prekinuti automatsko čišćenje.

## Predlog integracije

1. Spojiti [Zorin PR #1](https://github.com/Hitman2002/kliper-media-engine/pull/1) u feature/local-media-pipeline običnim merge commitom posle pregleda i zelenog CI-ja. Zorin dfe90dd je zajednički predak obe naredne grane.
2. Potom spojiti fix/media-pipeline-acceptance na 467e402 u isti cilj. Proveriti da PR prikazuje samo izmene posle Zorin osnove.
3. Zatim spojiti docs/project-scope-clarification na b0df942 u isti cilj. Proveriti diff i CI svakog PR-a, pa na integrisanom SHA ponoviti razvojne zaštite i safe-stop pre preflight-a.

Privremena autorizacija je opozvana. Gateway i MediaMTX su zdravi sa istim ID-jevima. Git je čist. Nije pokrenut soak, izvršena migracija, integracija, promena staging-a ili deployment niti je pristupano radnom serveru.
