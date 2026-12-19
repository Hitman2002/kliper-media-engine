# PR #13 · nezavisna završna provera · 17.12.2026.

**CHANGES REQUIRED. NO-GO za merge i nadogradnju kliper-lab-01.**

[PR #13](https://github.com/Hitman2002/kliper-media-engine/pull/13) · draft · `fix/phase1b2.7.1-lifecycle`  
Pregled od `a00fb70ef21d0fe44e67d467a174e8193e362a5a` do `02f2b03d28942668be115994981a173f7f9a8a3f`.

| Stavka | Odluka i dokaz |
|---|---|
| L-1 | Originalne reprodukcije prolaze. Ostaju otvoreni rok za posao sa PID-om i identitet posla pri prekidu upisa. |
| U-1 | PASS za svih šest odredišta posle apply i rollback. Pet root:root 0444, jedinica u /etc root:root 0644. Zasebna blokada u BASELINE. |
| U-2 | PASS za ispitane kvarove. check i apply odbijaju grešku systemctl, netns, zauzet port, nepoznat sadržaj, pogrešne režime, vlasnika, nečitljiv zakup i stanje u prelazu. |
| U-3 | Zaustavljanje servisa popravljeno. Ponovni apply odbijen bez stop, reload ili izmene ciljeva. Strogi zahtev bez ikakvog upisa ostaje otvoren jer upgrade.sh:75 otvara lock sa preusmeravanjem koje kreira ili skraćuje fajl. |
| U-4 | PASS za vezivanje i manifest. Pogrešna baza 029bfeb, pogrešan cilj, izmenjen SOURCE_SHA sa novim lokalnim sumama i pogrešan digest odbijeni. Izvršna komanda first-live-procedure.md:54 ima tačan unit_sha256. |
| Rollback | PASS na dvojniku sa normalizovanim režimima. Primenljivost na prihvaćeni APP još nije potvrđena. |
| Upgrade paket | NO-GO zbog pogrešnih režima sedam dodatnih fajlova. |
| Git integracija | NO-GO do ispravki i ciljane ponovne provere. |
| Postojeći VM | NO-GO. Bez ručnog chmod u gostu. |

## Paket odbija polaznu instalaciju

U izolovanom kontejneru sam ponovio kopiranje sa prihvaćenog APP-a 67536ff, uz umask 022 i cp -r iz application.sh:58,68. Rock Ridge daje 0555 za lab/review/build_artifacts.sh i svih šest skripti lab/vm/*.sh. Kopije zadržavaju 0555. lab/upgrade/build.sh:36 traži 0444 za svaki lab/* u BASELINE. I check i apply završavaju sa rc=1 pre promene ciljeva i servisa (actual.log, rockridge.log). Ovo je rekonstrukcija iz medija, bez čitanja sadržaja overlay-a.

simulate/run.sh:32 i tests/upgrade_probe.sh postavljaju 0444 svim fajlovima APP-a. Time uklanjaju baš tu razliku. Izvesti režime po putanji iz prihvaćenog medija, očuvati ih u obe probe, obnoviti paket i spoljnu sumu i ponoviti ciklus. Ne popuštati proveru režima.

Nezavisna izgradnja iz `67536ff8f518830d272284f6617ec47658101650` do cilja daje identičan direktorijum. Prošlo je 403/403 suma arhive i svih devet stavki paketa. PACKAGE_SHA256 je `1e62356a46c1b67b745b231b2253a50994dc8b2b079e120599e6760318d3799e`. Svih šest parova hash vrednosti i unit SHA su u verification.log.

## L-1 i vreme

Originalni pending.py i activating.py sa praznom i popunjenom cgroup daju unknown uz zakup, zatim pouzdan listening bez karantina i sa jednim slanjem. Lokalno 62/62 uz PostgreSQL 18.7 i systemd dvojnika. Pokriveni su promena poznatog job-a, boot-a i invokacije, nestanak ili neuspeh posla, proces, restart kontrola, Stop i istek roka bez PID-a. Zasebna provera vremena nastanka procesa u kernelu nije utvrđena.

Dve dodatne probe na dvojniku (edge.py, edge.log) pokazuju ograničenja garancije.

1. Kad se PID pojavi dok isti posao traje, unit_broker.py:17–20 više ga ne smatra nedovršenim. Posle simuliranog isteka trajnog roka i tri provere stanje ostaje unknown bez karantina, pa prelazi u listening po završetku posla. Zakup ostaje i nema drugog Start-a. Rok od 120 s nije opšti plafon do potvrde. Proveravati ga dok god je Start nepotvrđen i posao traje, uključujući već vezanu invokaciju.
2. Simulirao sam zapis kakav ostaje između submit i upisa start_job. Bez sačuvanog ID-a redovi 92 i 290 koriste zatečeni pending kao očekivani. Posao 99 umesto 1 nije odbijen, a ista invokacija kasnije je prihvaćena. To ne dokazuje preuzimanje tuđeg procesa. Potrebno je odbiti nedokazan identitet ili ga nezavisno potvrditi.

Inspect sa 7 ms po paru čitanja daje 25,59 ms za stabilan uzorak. Tri spora slučaja daju Unavailable za 40,28–40,80 ms umesto ranijih 115–116 ms. Budžet 50 ms ograničava nove pokušaje, ne prekida započeti D-Bus poziv. Brzo trajno neslaganje ostaje greška, sporo može ostati neodređeno bez pozitivne potvrde. Authority limit ostaje 100 ms. U dostavljenom rehearsal.log inspect ima 1.000 uzoraka, p99 23,37 i maksimum 26,73 ms. Authority refresh ima 500 uzoraka, p99 38,03 i maksimum 45,22 ms. Oba bez grešaka. Brojke su iz sirovog dnevnika i razlikuju se od sažetka. Ceo Start sa proverom artefakta nije meren.

## Domet simulacije i dokazi

Dostavljeni zapis sa stvarnim systemd i PostgreSQL potvrđuje 107/107 i spisak 98 apply i 80 rollback tačaka. Nezavisno sam na dvojniku proverio 70 uspešnih provera i 16 prekida procesa (9 + 7), uključujući kopiju, stop, zamenu, start, upis stanja i čišćenje. Prošao je check → apply → provera → odbijen ponovni apply → rollback → provera → apply. Provereni su hash, vlasništvo, režimi, daemon-reload, povratak servisa, ponovljeni rollback i stanje rolled-back bez zaostalog applied (twin.log). Uslov je veštački 0444 za APP.

Dostavljena simulacija koristi podmetnut identitet, bez stvarnog SquashFS mount-a i nftables pravila. Prekid procesa ne pokriva fizički gubitak napajanja. Nadogradnja čita zakup bez migracija. Test kanala može napraviti kanal ako nedostaje, pa ne dokazuje potpunu očuvanost baze. Pre i posle naredne probe uporediti iste postojeće zapise bez inicijalizacije.

[Control Plane](https://github.com/Hitman2002/kliper-media-engine/actions/runs/50069266802) 177/177 i Development 79/79. [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/50069266845) PASS. Oba pokušaj 1 na traženom SHA. L-2 ostaje prihvaćen, gateway i ELF nepromenjeni.

Claude je prijavio nedozvoljeno pravljenje privremenih KLIPER_UPDATE ISO i njihovo brisanje. U lab stablu nisu pronađeni. Poslednji QEMU argumenti navode samo DEPS i APP. Njihove sume i suma baze odgovaraju prihvaćenim vrednostima. Overlay ima 1.206.517.760 bajtova kao ranije i mtime 09:53:00 +0100. Nema traga priključivanja ni promene VM-a. Bez prethodne sume overlay-a i potpune istorije priključivanja to nije apsolutan dokaz.

Posle ispravki i nove odluke posebno odobriti transport. U gostu proveriti stvarne režime, identitet, mount, mrežna pravila, pouzdano stopped stanje, zakup, port, bazu, učitanu jedinicu i kontrole. Meriti ceo Start samo uz novo odobrenje vlasnika. PR11-GW-1 ostaje otvoren, N-1 odvojen. Tokom revizije VM nije pokrenut, paket nije primenjen u gostu, ISO nije generisan i REST Start nije poslat.
