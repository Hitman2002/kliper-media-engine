# PR #13 · nezavisna revizija · 17.12.2026.

**CHANGES REQUIRED. NO-GO za merge, nadogradnju kliper-lab-01 i novi FIRST LIVE.** Nalazi se mogu rešiti ciljano. Nema razloga za ponovnu instalaciju ili izmenu gateway binara.

[PR #13](https://github.com/Hitman2002/kliper-media-engine/pull/13) · fix/phase1b2.7.1-lifecycle · draft  
Baza `ab09fc3a6e9c2ae08ab6112091992a49f382217c`  
Pregledano `a00fb70ef21d0fe44e67d467a174e8193e362a5a`

| Oblast | Odluka |
|---|---|
| L-1 | Razdvojena čitanja popravljena. Nedovršen Start traži dopunu. |
| L-2 | Prihvatam mixed za pregledani profil. Puna provera računovodstva bajtova ostaje ograničena. |
| Lifecycle garancije | Postojeće provere ostaju. Nije potvrđeno zasebno vezivanje za kernel start time. |
| Ciljana nadogradnja | Blokirana režimima fajlova i lažno pozitivnim proverama. |
| Rollback | Delimično potvrđen. Potrebne izmene pre primene. |
| Git integracija i postojeći VM | NO-GO za oba. |
| FIRST LIVE | NO-GO do nove revizije, odobrene nadogradnje, praktičnog preflight-a i nove odluke vlasnika. |

## Blokade za nadogradnju

1. **Pogrešan režim na pet od šest putanja.** APP Rock Ridge prikazuje 0444 za oba modula i renderovanu jedinicu. application.sh redovi 62, 68–69 i 75 koriste cp -r za pet kopija i install -m644 za /etc/systemd/system. Reprodukovao sam isti postupak sa stvarnim sadržajem iz APP-a u jednokratnom Ubuntu 24.04 kontejneru. upgrade.sh:41 zahteva root 0644 za svih šest. Prvi modul odmah blokira apply. Postojeći disk nisam otvarao. Proveriti očekivano stanje po putanji, uključujući režim pri povratku. Test trenutno unapred postavlja svih šest na 0644. Ne popravljati ručno u gostu.
2. **Lažni ready i neuspešne OS provere.** U upgrade.sh:72 status funkcije state gubi se u echo. I za pogrešan režim i za izmenjen odredišni fajl dobijeni su dijagnostika greške, prazno installed, ready i rc=0. Apply odbija oba. Redovi 55–56 prihvataju prazan stdout čak i kada list-jobs i ip netns exec vrate grešku. Posle simulacije oba kvara apply je uspeo, uključujući reload. Zahtevati uspešan status svake naredbe pre tumačenja izlaza. Dokumentovana procedura posle boot-a ne priprema kl-gw01, pa se stvarni nedostatak namespace-a može prevideti. Pripremiti ga dokumentovanim korakom ili eksplicitno proveriti bezbedno hladno stanje. Obezbediti mountpoint /mnt/update, proveru identiteta gosta, prazne cgroup i pokretanje kontrolnih servisa pre traženja readiness.
3. **Odbijanje menja stanje servisa.** Redovi 83–104 zaustavljaju servise pre provere old/new/mixed i pre validacije rollback kopija. Drugi apply je ispravno vratio 1, ali ostavio authority, broker, supervisor i API ugašene. Pre prve mutacije proveriti dozvoljenost operacije, verifikovati kopije i trajno sačuvati prethodno stanje servisa. Obraditi greške pre kompletiranja backup-a i neuspešno očitavanje is-active. Posle rollback-a APPLIED još sadrži novi SHA. Uskladiti evidenciju, režime i proveru ponovnog starta.
4. **Granica poverenja paketa.** Stvarni paket je tačan. Broj jedinstvenih redova, iscrpan skup izvora i mapiranje nisu obavezni u proveri samog manifesta. Skripta ne vezuje SOURCE_SHA za spolja očekivani commit. Sa novom lokalnom sumom prihvatila je 40 nula. Ovo ne prolazi nezavisno provereni hash medija. Obična izmena paketa bez novih suma odbijena je. Stara verzija se utvrđuje preko šest hash vrednosti, nema potvrde celog početnog SHA. Build iz 029bfeb odbijen je zbog dodatnih promena. Uskladiti dokumentaciju i testove sa spoljnim proverama obe verzije i tačnim skupom putanja.

**Rollback proba.** U nastavku sam samo na dvojniku postavio 0644 da bih dosegao ostale grane. Posle SIGKILL nad testnom skriptom neposredno pre druge zamene (rc=137), ručni rollback vratio je šest starih hash vrednosti, pozvao daemon-reload i vratio četiri servisa. Ugrađeni test pokriva i neuspešan start servisa. Ovo ne dokazuje oporavak pre završetka backup-a niti stvaran reload u gostu. Privatna kopija ugašenog overlay-a ostaje krajnja mera. Baza, zavisnosti, mrežna pravila, ELF i SquashFS nisu ciljevi zamene. SQL provera samo čita. U stvarnom gostu nisu izvršene promene.

## L-1 · šta je dokazano

U mom ponavljanju priložene sonde sa korisničkim systemd-om i sleep jedinicom, stari adapter je pao 10/50 puta na Start-u i 1/50 na Stop-u upravo na poređenju Job i ListJobs. Novi je prošao 50/50 i 50/50. Priloženi l1-before-after.txt dokumentuje 174/600 (29%) i 0/600. Za 63/200 i 204/600 (34%) postoji navod u izveštaju, bez zasebnih sirovih zapisa u tom fajlu. Sonda zamenjuje User i koristi korisnički manager. Dokazan je mehanizam koji objašnjava fence bez zapisa i kasniji oporavak. Tačna provera koja je pala u VM-u ostaje nepoznata.

**Preostala ivica.** systemd_slot.py:210 mapira activating na active. unit_broker.py:214 i 258 ne odlažu svaki nedovršen posao. Kada postoji InvocationID uz pending i MainPID=0, broker može preći na bind i dobiti trajno odbijanje. Stvarni privremeni Type=exec sa ExecStartPre pokazao je upravo ovo stanje i kasniji stabilan PID pod istim InvocationID. Sa PostgreSQL 18.7 i dvojnikom, i sa praznom i sa popunjenom cgroup, dobio sam orphaned i backend karantin koji ostaje posle stabilizacije. Zakup ostaje i nema drugog pokretanja. Lab unit nema ExecStartPre, pa ovo nije dokaz da se isti scenario desio u VM-u. Dodati regresiju za nedovršenu invokaciju, proveriti identitet tekućeg posla i razlikovati privremeno odsustvo dokaza od trajnog neslaganja bez prihvatanja nepotvrđenog procesa.

**Vreme.** Pet uzoraka ima do četiri pauze po 10 ms, uz dodatna D-Bus i kernel čitanja. Ubrizgavanje 7 ms po čitanju para svojstava dalo je oko 115 ms do petog stabilnog uzorka i 116 ms pri stalnoj promeni. Stalna promena daje Unavailable, poslednji stabilan pogrešan PID BackendError. Nema tvrdog 100 ms plafona za inspect. Broker proverava 100 ms za start/stop/certify/refresh, 500 ms za ostalo, dok authority socket ima 100 ms. Settle ima prozor 250 ms i završni inspect. Priloženi maksimum 34,53 ms je za inspect, bez ukupne cene verifikacije artefakta, baze i IPC-a. Izmeriti ceo poziv u gostu pre novog Start-a. Ne povećavati timeout bez dokaza.

**Identitet.** Dvostruko čitanje čuva kontrole jedinice, korisnika, fragmenta, drop-in fajlova, InvocationID, MainPID i članstva u cgroup. Ne vidim novu mogućnost oslobađanja zakupa bez authority dokaza. SQL, authority, trajni zapisi i fencing nisu oslabljeni pregledanim diff-om. Testovi odbijaju pogrešne identitete, stare zahteve i nevažeće dokaze. ADR pominje vreme početka procesa, ali Observation i adapter ne čitaju posebno kernel start time iz /proc/PID/stat. To je postojeći raskorak sa opisom, bez dokaza da je PR uklonio proveru.

## L-2 · zaustavljanje

Izvorni incident beleži Listening, zatim Stopping, writer_failed, errors=1, incomplete_closes=1 i izlaz 3. Media writer vraća SIGTERM na SIG_DFL (media_sink.c:230). Funkcije writer_lost i media_sink_stop objašnjavaju posledice. Priloženi A/B sa prihvaćenim ELF-om potvrđuje izlaz 3 za control-group bez signala i pod prenosom, sa 1316 B odbačenih pod prenosom. Mixed daje 0 u oba slučaja, bez grešaka, nepotpunih zatvaranja i odbacivanja. To snažno potvrđuje mehanizam. Originalni VM nije beležio signal pojedinačnog potomka.

GitHub job 154224434492 zasebno je izvršio četiri stvarna systemd/gateway testa, sva četiri uspešna. Kod gašenja writer-a i njegovog zastoja čekaju se greška 3 i odsustvo oba PID-a. Na sopstvenoj korisničkoj jedinici sa dva testna procesa koji ignorišu TERM nezavisno sam potvrdio mixed, SendSIGKILL=yes, timeout 10 s, status 9, oba PID-a nestala i praznu cgroup putanju. Nisam pokretao gateway po ograničenju iz REVIEW-REQUEST.md. Proba čišćenja pokriva procese u istoj cgroup.

Ograničenje testa je što odsustvo status= u journal-u postavlja rezultat na 0. Potvrditi stvarni status kao u A/B sondi. Test sa prenosom čeka više od 100000 poslatih bajtova, ali ne zahteva prethodno popunjen red niti poredi konačne offered, sent, dropped, in-flight i unknown vrednosti. Potpun byte accounting i drain pod zaostatkom ostaju nedokazani.

## Integritet, regresije i odluke

Provereno je 396 suma paketa i 388 priloženih Git fajlova. Originalni FIRST LIVE ZIP je bajtno identičan lokalnom, kao i 14 fajlova u evidenciji. Commit 0593557 menja samo dokumentaciju i dokaze. Paket nezavisno izgrađen iz 67536ff i a00fb70 odgovara dostavljenom paketu. Razlikuje se redosled u SHA256SUMS. disc.sh ponovo piše manifest sa ./ putanjama, pa koristiti konačni spoljni hash manifesta medija. Novi unit SHA-256 je `4a3a65a0d828e6a743f141472bf6bef46cac44cf31d4ad080ad1dded34751491`. Stari marker pada na poređenju sa fragmentom. U first-live-procedure.md uvod navodi novu vrednost, ali blok komandi i dalje ima staru. Ispraviti pre primene. ELF `fe7287f8…` je potvrđen direktno iz prihvaćenog SquashFS-a, gateway kod je nepromenjen.

[Control Plane](https://github.com/Hitman2002/kliper-media-engine/actions/runs/50029836334) 165/165 i Development 79/79. [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/50029836497) 68 uključujući 14 preskočenih, zatim zasebno 4/4 systemd. Oba prva pokušaja. Lokalno 53/53 ciljanih testova. Zakašnjeli posao na starom kodu pada zbog karantina. Pet novih SampleTests na starom kodu staje već na odsutnom CGROUPFS, što nije pet nezavisnih reprodukcija. Početnu grešku radnog direktorijuma SQL probe ispravio sam i ponovio je u old-delayed.log.

PR11-GW-1 ostaje otvoren i neispitan u prethodnom pokušaju. N-1 ostaje odvojen. Ranije odluke o provenance i GW-SRT-1 ograničene su na izolovani jednokanalni lab. Nema novog odobrenja za Start. Nisam menjao projektni kod, pokretao postojeći VM, dirao diskove, pravio ISO ili markere, primenjivao nadogradnju u gostu, slao REST Start, pristupao radnom serveru ili menjao staging i host mrežu.
