# Phase 1B.2 · Matrica životnog ciklusa

| Polje | Izvor i značenje |
|---|---|
| `enabled` | Konfiguracija. Dozvoljava eksplicitan Start. Pending Disable se vodi odvojeno dok gašenje nije potvrđeno. |
| `desired_state` | Trajna namera iz autorizovane operacije, `stopped` ili `running`. |
| `observed_state` | Opažanje supervisor-a, `stopped`, `starting`, `listening`, `connecting`, `streaming`, `reconnecting`, `stopping`, `failed`, `unknown` ili `orphaned`. |
| `process_health` | `inactive`, `starting`, `healthy`, `degraded`, `exited` ili `unknown`. Ne izvodi se samo iz sink health-a. |
| `signal_state` | `absent`, `present` ili `unknown`, uz vreme i generaciju. |
| `configuration_revision` | Trenutna potvrđena konfiguracija, uslov za izmene i pokretanje. |
| `applied_revision` | Revizija koju koristi potvrđeni proces. Null kada je proces potvrđeno ugašen ili još nije učitao konfiguraciju. Pri stale telemetriji prikazati poslednju potvrđenu reviziju kao zastarelu. |
| `generation` | Monotoni identitet pokušaja i procesnog vlasništva. Sprečava primenu zastarele komande na novu instancu. |

## Operaterske komande i izmene

| Događaj | Namera / opažanje posle zahteva | Potvrda, port i signal |
|---|---|---|
| Enable ugašenog kanala | enabled=true, stopped/stopped, inactive | Rezerviši željeni UDP port. Signal absent. Start je zaseban zahtev. Konflikt daje 409 bez audit mutacije. |
| Disable ugašenog kanala | enabled=false, stopped/stopped, inactive | Oslobodi konfiguracionu rezervaciju po potvrdi da nema aktivne generacije. |
| Start omogućenog kanala | running/starting, starting | Zahteva trenutnu reviziju, konfiguracionu i runtime rezervaciju, ACL/DNS i potvrdu stvarnog bind-a. Applied revision se potvrđuje nakon učitavanja. Signal unknown do opažanja. |
| Start već aktivnog kanala | Zadržava postojeću generaciju | Isti idempotency ključ vraća isti odgovor. Novi Start potvrđeno aktivnog kanala daje konflikt i upućuje na Restart. Pending Disable ili orphan takođe daju konflikt. |
| Stop | stopped/stopping | Cilja trenutnu potvrđenu generaciju, bez poređenja applied i najnovije config revizije. Za već ugašen kanal idempotentan uspeh. Signal unknown dok gašenje ne bude potvrđeno. |
| Stop posle izmene | stopped/stopping | Oslanja se na UUID, generaciju i unit identitet. Zadržava stari runtime port do potvrđenog izlaza. Aktivna konfiguraciona rezervacija novog porta ostaje. |
| Restart | running/stopping, zatim starting | Proveri novu reviziju i policy pre gašenja. Potvrdi Stop stare generacije, ponovo proveri konačnu reviziju i tek onda pokreni novu. Ako je Start odbijen, proces ostaje ugašen sa razlogom. Noviji Stop ima prioritet nad pending Start-em. Ako je poziv već predat systemd-u, Stop se primenjuje odmah posle utvrđivanja identiteta te generacije. |
| Disable aktivnog kanala | stopped/stopping, disable_pending | U istoj transakciji upiši nameru i Stop. Zabrani Start i Enable dok se ishod ne razjasni. Tek posle potvrđenog izlaza postavi enabled=false i oslobodi rezervacije. Pri grešci ostavi pending sa razlogom i zadrži port. |
| PATCH/PUT aktivnog kanala | Namera i stanje procesa ostaju | Nova konfiguraciona revizija je pending. Stari applied revision, tajna i runtime port ostaju uz aktivnu generaciju. Novi port se rezerviše pre potvrde izmene. `enabled` prelazi kroz zasebno pravilo Enable/Disable. |
| Stop nije potvrđen | stopped/stopping ili stopped/orphaned | Istek roka, neuspeh poziva i nepotvrđen identitet daju operacioni razlog. Zadrži lease i zabrani nove startove do potvrde stanja ili operaterske intervencije. |
| Stop potvrđen | stopped/stopped, inactive | Signal absent, applied revision null. Oslobodi runtime lease tek kad unit i cgroup više ne sadrže taj proces. Istorijski sink Error ne aktivira oporavak. |

## Transportni događaji i oporavak

| Događaj | Desired / observed / health / signal | Postupak |
|---|---|---|
| Bind neuspešan | running / failed / exited ili degraded / absent | Odbij potvrdu Start-a, zabeleži port i bezbedan razlog, potvrdi izlazak pokušaja. Konfiguraciona rezervacija ostaje. Nema blind retry na zauzeti port. |
| Caller bez konekcije | running / connecting / degraded / absent | Ako je proces zdrav, čekaj ograničene native transport pokušaje. Po isteku roka prijavi failed i razlog. Ako proces izađe, primeni budžet oporavka samo za važeću generaciju. |
| Listener bez izvora | running / listening / healthy / absent | Uspešan bind potvrđuje Start. Odsustvo izvora nije kvar. |
| Prijem signala | running / streaming / healthy / present | Verifikuj kontinuitet i vezu opažanja sa revizijom i generacijom. |
| Reconnect | running / reconnecting / degraded / absent ili unknown | Razdvoji očekivanu granicu izvora od prekida; ista procesna generacija i applied revizija. Posle validnog signala povratak u streaming. |
| Pad procesa | running / failed / exited / absent | Potvrdi identitet i izlaz, prikaži poznat ili unknown exit status. Oporavak samo za poslednju autorizovanu konfiguraciju i uz novi validni runtime pokušaj. |
| Zastarela telemetrija | namera ostaje / unknown / unknown / unknown | Prikaži timestamp i stale. Nikada ne restartuj samo zbog zastarele telemetrije bez potvrde procesa. |
| Restart API-ja | namera i aktivni proces ostaju | Čitaj trajni red i opažanja nakon ponovne konekcije. IPC obaveštenje nije potrebno za ponavljanje commitovane komande. |
| Restart supervisora | namera ostaje / unknown dok traje reconciliation | Aktivni unit-i ostaju. Usvoji tačno potvrđenu generaciju, oporavi pending operaciju ili prijavi orphan. Ne oslobađaj port na osnovu nedostupnog supervisora. |
| Potrošen budžet | running / failed / exited ili degraded / absent | Najviše tri automatska pokušaja po kanalu u pet minuta uz eksponencijalni backoff. Brojač preživljava restart supervisora. Traži novu autorizovanu operaciju. |

[State machine](diagrams/phase1b2-state-machine.mmd) · [Start sekvenca](diagrams/phase1b2-start.mmd) · [Stop sekvenca](diagrams/phase1b2-stop.mmd) · [Restart sekvenca](diagrams/phase1b2-restart.mmd) · [ADR-022](adr-phase1b2-supervisor.md)

## Ugovor 003

[DB matrica](phase1b2-db-permissions.md) definiše claim, adoption i granice poverenja. Novi boot vraća nameru na stopped, ostavlja staru rezervaciju do potvrde i zahteva novi Start. PATCH/PUT sa enabled=false dok postoji runtime ili running namera vraća 409. Disable je interna operacija do povezivanja supervisora. Caller posle 30 s bez veze ostaje živ i prijavljuje failed/degraded. Posle ručne intervencije obavezno usklađivanje statičkog slota. Dijagrami prikazuju buduće HTTP 202 i sistemske akcije. Javni lifecycle i dalje vraća 501.

### Odbijanje i preuzimanje

Prilikom provere Restart-a stari vlasnik lease-a i dalje prijavljuje opažanja. Ako je plan odbijen pre gašenja, finish(false,false) vraća prethodni uspešan current_op i njegovu generaciju. Novi brojevi se dodeljuju iz istorije bez recikliranja. Pri Stop/Disable status odmah gubi healthy. Trenutni Stop može prijaviti unknown ili orphaned i posle neuspeha. Nepotvrđen izlazak zadržava port. Ponovni prepare sopstvenog lease-a koristi zamrznuti snapshot i posle PATCH-a. Potvrda zahteva opažanje iz novog epoch-a.

### Simulacija 1B.2.2

[Tok komandi](diagrams/phase1b22-sequence.mmd) razlikuje neuspešan bind, potvrđen izlazak, stale signal i pogrešan InvocationID. Stale zastavica daje unknown bez recovery-ja. Ako nema dokaza o vlasništvu, slot ide u karantin. Pri preuzimanju bez dokazanog identiteta nema prava upisa preko starog tokena. U tom slučaju karantin je lokalni, prethodno DB opažanje može biti zastarelo do autorizovanog Stop-a. Poslednji red se uvek tumači uz vreme i generaciju.

## Trajni karantin 004

| Događaj | Odluka |
|---|---|
| PATCH tokom rada | Za identitet i recovery koristiti runtime_revision iz operacije, zadržati staru rezervaciju |
| Nepotpun manifest, nepoznat ID, neizvestan izlazak ili prethodni boot | Trajni karantin, zadržan lease, API orphaned/unknown i poslednja potvrda odvojeno |
| Restart API-ja ili worker-a | Čitati karantin iz DB pre akcije, odbiti Start/Restart/recovery |
| Status stariji od 15 s ili prethodni epoch | unknown, bez zaključka o izlasku |
| Odobren Stop ili Disable | Potvrditi kompletan identitet i izlazak. Tek tada finish oslobađa rezervaciju i uklanja karantin |

Za incident sačuvati DB i obe privatne evidencije, zaustaviti automatiku slota i proveriti poreklo. Dopuštena je obnova originalnog proverenog manifesta iz pouzdanog bekapa iste generacije, uz ponovnu proveru nezavisnog opažanja. Ne konstruisati manifest na osnovu PID-a ili samog zatečenog ID-a. Bez dokaza ostaviti kanal blokiran. Ne postoji administrativna ruta za brisanje karantina. Novi boot bez dokaza izlaska prethodne generacije zahteva buduću proceduru nezavisnog dokazivanja. [Sekvenca](diagrams/phase1b23-adoption.mmd)

## 1B.2.4 · Dopuna za slot 01

| Događaj | Namera i opažanje | Port i dokazi |
|---|---|---|
| Start | running, unknown do potvrde Listener-a | Novi lease tek posle prepare_launch. Aktivni UID, InvocationID, cgroup i bind za applied revision |
| Stop ili Disable | stopped, inactive po potvrdi | Autoritet potvrđuje odsustvo posla i procesa. Disable završava tek sa oslobađanjem |
| Restart ili recovery | Stara generacija do dokaza izlaza, zatim nova | Isti trigger zahteva dokaz i za prepare_launch. Noviji Stop ima prednost |
| Novi boot | stopped, orphaned sa karantinom | Samo novi eksplicitni Stop, identitet arhivirane invokacije, prazan novi slot i događaj previous_boot_reconciled. Sledeći Start je posebna operacija |
| Poll zaustavljenog slota | stopped/inactive uz sveže potvrde na 5 s | Posle 15 s bez opažanja unknown. Novi epoch ili gubitak brave invalidira poverenje za systemd |
| Nepoznat PID, invokacija, tuđ posao ili neizvestan ishod | Bez novog Start-a, status nepouzdan | Sačuvati lease i karantin, bez ubijanja po PID-u |

[Arhitektura](diagrams/phase1b24.mmd) · [Start](diagrams/phase1b2-start.mmd) · [Stop](diagrams/phase1b2-stop.mmd) · [Restart](diagrams/phase1b2-restart.mmd)

## 1B.2.5 · Neuspeh i nepoznat ishod

| Događaj | Namera i opažanje | Port i dokazi |
|---|---|---|
| Start job neuspešan ili odbijen | running, karantin `backend` | Lease ostaje. Stop + `certify_vacant` oslobađa |
| Pad pre evidencije invokacije, `start_job` upisan | Start ili Stop usvaja invokaciju | Bez drugog StartUnit-a |
| Pad pre upisa `start_job`, unit aktivan | karantin `backend`; samo odobren Stop usvaja, i to radi zaustavljanja | Lease do dokaza izlaza, bez `listening` |
| Pending job ili proces bez dokaza | karantin | Lease ostaje dok authority ne potvrdi prazan slot |
| Authority ili baza nedostupni | poslednje stanje, unreliable posle 15 s | Bez mutacije i bez karantina |
| Drugačiji InvocationID | orphaned, karantin `identity` | Lease ostaje |
