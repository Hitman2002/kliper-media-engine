# Phase 1A.3 · Lokalni test deset kanala

**NO-GO za jednosatni test.** Sledeći korak je nezavisna analiza postojećih uzoraka bez pokretanja prenosa. Ovaj plan ne pokreće test. [Nezavisna revizija](docs/reviews/phase1a2.3-final-review.md) definiše granice prihvatanja. Meri se postojeći File Sink i Live HLS. Produkcioni DVR i shared-server pilot ostaju van testa.

## Nastavak na grani feature/phase1a3-ten-channel-soak

[Operativni vodič](docs/phase1a3.md) opisuje komande, izolaciju, budžete, mapu kanala i oporavak. [H01–H05 su prihvaćeni](docs/reviews/phase1a3.1-acceptance-memory-2026-12-14.md). Ponovi offline proračun prema [rezultatu 1A.3.2](docs/phase1a3.2-results.md). Proveri kako GC oscilacije i izbor vremenskih granica utiču na pad od 67,27 MiB uz dozvoljenih 64 MiB. Razdvoji osetljivost metrike od stvarnog rasta memorije. Ne menjaj prethodnu ocenu, pragove ili limite. Jedina odobrena produžena kalibracija je izvršena. Svako novo merenje čeka posebno odobrenje.

Za buduće odobreno pokretanje proveri čist checkout, SHA i CI, zatim izvore i svež preflight. Kratka kalibracija od 30 s na istom SHA sa istim izvorima ostaje zaseban tehnički uslov za soak. Produžena od 600 s ne zapisuje taj marker. Jednosatni test od 3600 s ostaje blokiran do prihvatanja stabilnosti i izričite dozvole vlasnika.

## Preflight i odluka o startu

1. Zabeleži integrisani SHA, čistoću radnog stabla, uspešan GitHub CI za taj SHA, verzije OS-a, Docker Engine-a, Compose-a i digest-e slika. Proveri lokalni socket i guard. Ne podešavaj CI promenljive za zaobilaženje lokalnih provera. Privremeni opt-in opozovi na kraju samo ako ga je ovaj test napravio.
2. Napravi manifest jedinstvenog projekta sa oznakom vlasništva, identifikatorom pokretanja, zasebnim mrežama, kanalima, slobodnim portovima, procesima, putanjama i imenima plejlista. Popiši postojeće resurse radi poređenja. Ne koristi aktivni dev projekat niti njegovu staru mrežu. Pre dugog rada kratko proveri gašenje, očuvanje podataka i ponovljeni cleanup samo nad testnim ID-jevima.
3. Koristi 10 različitih unapred enkodiranih izvora sa proverljivim audio i video oznakama. Zabeleži kontrolne sume i mapiranje izvor → SRT kanal → fajl → HLS. Koristi stream copy, bez transkodovanja tokom prenosa. Proveri trajanje, vremenske oznake, eventualne granice ponavljanja i očekivani obim sa MPEG-TS overhead-om.
4. Postavi 8 GiB po File Sink-u i najmanje 80 GiB zajedničkog recording budžeta. Podrazumevanih 20 GiB nije dovoljno. Na lokalnom testnom disku zahtevaj najmanje 150 GiB slobodno pre starta. Za svaki filesystem proveri preostali rast svih fajlova, izvore, HLS, health, logove i rezervu. Ako račun zahteva više prostora, primeni viši uslov. Aplikativna provera nije kvota.
5. Početni zbirni RAM limit svih testnih procesa je 7,75 GiB. Neposredno pre starta očitaj MemAvailable, swap i cgroup limite. Obavezno ostaviti najmanje 2 GiB preko budžeta za OS i postojeće procese, više ako bazna merenja pokazuju veće oscilacije. Zabeleži dogovorenu marginu. Bez pokrića za limit i marginu odloži test. Ne oslobađaj RAM prekidanjem tuđih procesa.
6. Ako neki uslov nije potvrđen, zabeleži NO-GO i razlog. Za GO sačuvaj manifest, plan prekida i rezultate kratke provere. Ne menjaj gateway radi prolaza.

## Merenje i prolaz

- Najmanje 60 minuta neprekidnog istovremenog rada od trenutka kada poslednji od deset kanala potvrdi signal, oba sink-a i Live HLS. Zagrejavanje i završno pražnjenje ne ulaze u period.
- Na svakih 5 s prikupi vreme, CPU i throttling, RAM i swap, OOM, disk I/O i slobodan prostor, PID i restarte, starost health zapisa, bitrate, transportne gubitke, redove i brojače po kanalu i sink-u. Čuvaj originalne uzorke i maksimalne vrednosti.
- Za svaki sink zasebno važi `received_bytes = rezultat + queue_occupancy_bytes + in_flight_bytes + dropped_bytes + unknown_bytes + unobserved_bytes`. Rezultat je `written_bytes` ili `srt_accepted_bytes`. Ne sabiraj ponovo gubitke iz lock statistike. Pri završetku posle pražnjenja zahtevaj nulu za sve dodatke, bez gubitaka i nepotvrđenih zatvaranja. Proveri stvarni rast fajla. SRT prihvatanje samo po sebi ne dokazuje prijem.
- Pri svakom osvežavanju HLS-a proveri napredovanje sekvenci, dostupnost novih segmenata, vremenske oznake, odsustvo neočekivanih prekida i reprodukciju. Proveri da audio i video oznake u snimku i HLS-u odgovaraju isključivo izvoru tog kanala.
- PASS zahteva deset potpunih intervala sa zajedničkih 60 minuta, neprekinutu evidenciju, tačan bilans, izolaciju i uredno gašenje. Izveštaj treba da sadrži rezultate za svaki kanal, zbirne vršne vrednosti, događaje, uzrok odstupanja i stanje pre i posle testa.

## Kada i kako prekinuti

Odmah prekini pri mešanju sadržaja, prekidu HLS-a, gubitku, unknown bajtovima, netačnom bilansu, padu ili restartu procesa, OOM događaju, dostizanju limita ili opasnosti po rezervu, RAM marginu i postojeće servise. Za prolazno unobserved stanje ili zastarelu telemetriju predlog praga je tri uzastopna uzorka od 5 s. Zabeleži prvi događaj i ne proglašavaj nepotpun interval uspešnim.

Zaustavi testne izvore, ograničeno sačekaj pražnjenje redova, sačuvaj poslednji health, statistiku i logove. Ponovo potvrdi vlasništvo, zaustavi samo sopstvene procese i proveri da su originalni resursi očuvani. Ako je identitet nejasan, obustavi automatsko uklanjanje. Ne koristi globalni prune. Sačuvaj rezultate bez tajni i ažuriraj [status](PROJECT_STATUS.md).
