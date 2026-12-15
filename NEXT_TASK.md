# Nezavisna provera 1B.2.1 i 1B.2.2

Pre integracije proveriti [ispravke](docs/phase1b2.1-remediation-results.md) i [devet uslova](docs/phase1b2.2-results.md). Ponoviti preuzimanje posle PATCH-a, odbijanje Restart-a, gubitak sesije i identiteta, Stop tokom prelaza, ACL posle restore-a i izolaciju deset slotova. Zadržati javne odgovore 501. Merge i laboratorija čekaju zasebna odobrenja.

## Plan izolovane laboratorije i prvog paljenja

1. Pripremiti za pregled inventar, uninstall i rollback, verifikaciju OCI digest-a i Alpine RootDirectory, tačne UID-ove, unit-e, polkit, broker i privatnu MediaMTX topologiju prema [ADR-022](docs/adr-phase1b2-supervisor.md). Rešiti trajni manifest i prikaz karantina posle pada. Pregledati P-1 do P-4.
2. Isključivo uz odobrenje vlasnika koristiti izdvojen VM sa početnim snapshot-om i bez pristupa postojećem dev stack-u. Proveriti negativne testove UID, mount, tajni, D-Bus, netns, egress, broker generacije i resursne granice. Pri odstupanju prekinuti i vratiti snapshot.
3. Zasebno potvrditi S-1 do S-6 i odobrenje za prvo paljenje. Prvo jedan sintetički Listener bez File Sink-a, privatni SRT ingest i autentikovani HLS. Dokazati bind, identitet, kontinuitet, Stop, prazan cgroup i oslobađanje porta. Ponoviti sa Caller-om, konfliktom porta i restartom supervisora. Tek uz prihvatanje proširiti na deset izolovanih kanala.
4. Arhivirati rezultate, sprovesti nezavisnu proveru i kontrolisano uklanjanje samo sopstvenih resursa. Shared-server pilot ostaje blokiran. Završna revizija, refactoring i optimizacija ostaju obavezni prema [roadmap-u](docs/roadmap.md).

## Redosled i kriterijumi prihvatanja

1. Uskladiti [API ugovor](docs/api-contract.md) i OpenAPI sa modelom deset nezavisnih kanala. Definisati autentikaciju, prava čitanja i upravljanja, validaciju zahteva i greške. Testirati odbijanje neovlašćenog pristupa i neispravnog unosa pre promene stanja.
2. Uvesti perzistenciju konfiguracije i željenog stanja. Za SRT Listener proveriti lokalnu adresu, dodelu i jedinstvenost portova, uključujući konkurentne zahteve. Za Caller proveriti remote host i remote port. Validirati opseg portova, režim, Stream ID politiku, passphrase i SRT latency sa eksplicitnom jedinicom. Tajne čuvati zaštićeno, izostaviti ih iz odgovora i logova. Proveriti oporavak posle restarta i odbijanje nevažeće izmene bez gubitka prethodne konfiguracije.
3. Uvesti Start, Stop i Restart za pojedinačni kanal. Serijalizovati operacije po kanalu, obezbediti idempotentnost ponovljenog zahteva i sprečiti duple procese. Supervisor prati identitet procesa, izlazni kod i vreme promene, uz ograničene pokušaje oporavka. Proveriti izolaciju ostalih devet kanala.
4. Prikazati tri odvojena stanja prema matrici ispod. Centralni monitoring prikazuje sve kanale, starost telemetrije, signal, bitrate, transport, oba sink-a i Live HLS URL kada je putanja spremna. Očekivani reconnect na granici izvora voditi zasebno od neočekivanog prekida. Razlikovati retransmisije od nepovratnog gubitka.
5. Pokriti testovima konfiguraciju deset kanala, oba SRT režima, konflikte portova, restart kontrolera, pad procesa, zastareli health i namerni Stop. Ažurirati OpenAPI, operativni vodič, troubleshooting i dijagrame zajedno sa implementacijom prema [planu dokumentacije](docs/documentation-plan.md).

## Obavezna semantika stanja

| Događaj | desired_state | observed_state | process_health | Akcija |
|---|---|---|---|---|
| Uredan Stop završen | stopped | stopped | inactive | Ne restartovati |
| Proces neočekivano izašao | running | failed | exited | Zabeležiti uzrok i primeniti ograničeni oporavak |
| Listener čeka signal | running | listening | healthy | Prikazati odsustvo signala |
| Zastarela telemetrija | running | unknown | unknown | Proveriti proces i vreme poslednjeg zapisa |

Ovo su predložene vrednosti za API. Posle urednog gašenja writer-i mogu ostaviti sink health `Error` i raniju vrednost `signal_present=true`. Pre ocene kvara uporediti poslednju komandu, identitet i životni ciklus procesa sa svežinom telemetrije. Namerno zaustavljanje mora biti vidljivo bez lažnog alarma.

File Sink ostaje testni izlaz. DVR sesije i retencija zahtevaju zaseban plan. Sečenje, montaža i eksport klipova pripadaju glavnoj aplikaciji. Shared-server pilot je blokiran prema [otvorenim rizicima](PROJECT_STATUS.md).

## Arhivirani kriterijumi Phase 1A.3 za završeni pokušaj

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
