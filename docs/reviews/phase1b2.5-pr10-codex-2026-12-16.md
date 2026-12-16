# Kliper Media Engine · Nezavisna završna revizija PR #10

16. decembar 2026. · [PR #10](https://github.com/Hitman2002/kliper-media-engine/pull/10) · feature/phase1b2-lab-readiness

**CHANGES REQUIRED za Git integraciju i instalaciju u postojećem VM-u.** Zadržati draft i zamrznutu bazu. Dve greške u instalaterima dovoljne su za NO-GO. Obe su ponovljene bez instaliranja paketa ili pokretanja gosta. KLIPER_DEPS može da ostane isti za ovu bazu. KLIPER_APP mora ponovo da se izgradi nakon ispravki.

## 1. Blokade i najkraći put do ponovne odluke

### B1 · Kreiranje identiteta prekida redovnu instalaciju

U [application.sh, red 29](https://github.com/Hitman2002/kliper-media-engine/blob/2b7d6fc28ff0f64892504c1431241330e6084299/lab/install/application.sh#L29) poziv je `systemd-sysusers ./slot/kliper.conf`. Iz korena izdvojenog APP medijuma fajl postoji. Pokrenuo sam samo dry-run, prvo lokalnim alatom, zatim binarnim fajlom i libsystemd-shared-255.so iz potvrđene baze gosta, u korisničkom procesu na hostu. Verzija gosta je 255.4-1ubuntu8.17, APT plan je ne menja.

| Ulaz | Rezultat u obe verzije |
|---|---|
| `--dry-run ./slot/kliper.conf` | rc=1, Failed to open './slot/kliper.conf', ignoring: No such file or directory |
| `--dry-run "$PWD/slot/kliper.conf"` | rc=0, plan za osam korisnika i jedanaest grupa |

Uz ispravan guest.sh važi errexit. Do tog mesta su već pripremljeni direktorijumi, kopije i venv. Instalacija se prekida pre tmpfiles, jedinica i tajni. Sledeći pokušaj odbija postojeće putanje u redu 7. Vratiti čist overlay nakon gašenja. Ručno preskakanje koraka, brisanje i ponovno pokretanje preko polovične instalacije nisu prihvatljivi.

**Minimum za zatvaranje** je apsolutna putanja do proverenog fajla u /mnt/app, dry-run sa istom putanjom i regresija koja potvrđuje očekivane UID/GID. Dokazi su sysusers-guest.log, sysusers.log i guest.log.

### B2 · Izostanak zajedničke zaštite ostavlja otvoren put do upisa

U [packages.sh](https://github.com/Hitman2002/kliper-media-engine/blob/2b7d6fc28ff0f64892504c1431241330e6084299/lab/install/packages.sh#L2), application.sh, runtime.sh i database.sh strogi Bash režim postavlja tek učitani guest.sh. Bez njega običan bash nastavlja rad. Prazan fajl čak prijavljuje uspešno učitavanje. U izolovanoj probi izvršio sam samo originalnu liniju source i proveru argumenta gde postoji. Sledeća naredba bila je bezopasna poruka. Sa punom zaštitom sva četiri slučaja su odbijena, a sa odsutnom ili praznom zaštitom svih osam je došlo do poruke, bez e i u u zastavicama ljuske. Videti guards.sh i guards.log.

Ovo je rizik samostalno prenete ili delimično kopirane skripte. Potpuni ISO ima ispravan guest.sh. U oštećenoj kopiji neuspešan cd, provera statusa ili pogrešan argument mogu biti zanemareni. packages.sh uz eksplicitni instalacioni argument ima apsolutne sistemske putanje i apt-get. database.sh ima systemctl i administratorski SQL. Nijedna od tih radnji nije izvršena u probi.

**Minimum za zatvaranje** je strogi režim u svakoj ulaznoj skripti pre source, obavezno uspešan poziv funkcije za proveru gosta ili obavezna potvrda na kraju kompletne provere, bez nasleđene potvrde iz okruženja. Samo provera statusa source ne rešava prazan fajl. Pokriti odsutan, prazan i prekinut helper, pogrešan UUID, host i neispravan argument. Prekinuti pre prvog upisa. Ne koristiti konstrukciju koja isključuje errexit unutar provere bez eksplicitne obrade svake greške.

### Ponovna provera

1. Izmeniti samo instalacioni put i odgovarajuće testove i vodič. Proveriti B1 i B2, diff i CI na novom SHA-u.
2. Iz čistog odobrenog commita napraviti novi APP, izdati novi spoljni digest i manifest. Ponoviti poređenje sa Git arhivom, renderom i pinovanim payload-om. Sa istim DEPS, inventarom gosta i zaključanim zavisnostima dovoljna je ponovna provera identiteta tih ulaza.
3. Doneti novu odluku o integraciji i odvojeno o praktičnoj instalaciji. Nema potrebe ponavljati soak ili prihvaćene faze. Ova revizija ne odobrava Start.

## 2. Odluke

| Predmet | Odluka | Granica odluke |
|---|---|---|
| D-1 / D-1b | APPROVED | PostgreSQL 18.7 i dvojnik systemd-a, uključujući nezavisno neslaganje observera |
| D-2 / D-3 | APPROVED WITH CONDITIONS | Oporavak i odbijanje provereni, stvarni D-Bus i rokovi ostaju za gosta |
| Offline dependency closure | APPROVED | Tačan dpkg status baze, file izvor, svih 243 paketa |
| KLIPER_DEPS.iso | APPROVED | Samo za verifikovani inventar |
| KLIPER_APP.iso | CHANGES REQUIRED | Integritet potvrđen, sadrži B1 i B2 |
| Instalacione skripte | CHANGES REQUIRED | B1 i B2 |
| PostgreSQL priprema | APPROVED WITH CONDITIONS | SQL, ACL i logički restore prolaze. Ulazna skripta deli B2. Dva stvarna prolaza i fizički restore ostaju otvoreni |
| Runtime integritet | APPROVED WITH CONDITIONS | 531/531 na medijumu, stvarni mount i vidljivost iz servisa u gostu |
| LabGate | APPROVED WITH CONDITIONS | Negativne provere prolaze, pozitivna provera isključivo u gostu uz odluku vlasnika |
| API i systemd definicije | APPROVED WITH CONDITIONS | 501 i 403 provereni, deset definicija pregledano, efektivna prava i izolacija tek na OS-u |
| Gateway provenance | CHANGES REQUIRED | Nema pouzdane potpisane veze izvora i OCI digest-a. Moguć uski izuzetak samo za lab |
| MediaMTX provenance | APPROVED | Potpisani release, izdavač, arhiva i identičan ELF |
| VM i rollback | APPROVED WITH CONDITIONS | Čista baza i overlay, komande pregledane bez boot-a ili zamene diska |
| MPV plan | APPROVED WITH CONDITIONS | Sačekati uspeh reader-a, proveriti VT, DRM, ALSA i izmeriti resurse |
| Clean Code | CHANGES REQUIRED | Popraviti granicu odgovornosti između ulaznih skripti i guest.sh i regresiju stvarne putanje |
| Technical Documentation | CHANGES REQUIRED | Uskladiti korake sa ispravkom, razdvojiti pokušaje sa različitim ključevima i ukloniti protivrečan export disk |
| Git integracija PR #10 | CHANGES REQUIRED | B1 i B2 su deo ovog PR-a |
| Instalacija u postojećem VM-u | CHANGES REQUIRED | Ne koristiti sadašnji APP |
| Negativni OS testovi | APPROVED WITH CONDITIONS | Plan prihvatljiv posle popravke, odobrene instalacije i posebnog odobrenja za probe. Nisu izvršeni |
| Prvi stvarni Start | CHANGES REQUIRED | Posebna odluka vlasnika tek posle svih preduslova |
| Shared-server pilot | CHANGES REQUIRED | Van izolovanog profila, ostaje blokiran |

## 3. Izvor, diff i mediji

Proverio sam GitHub refs/pull/10/head i preuzeo zasebnu kopiju završnog commita. Pregled obuhvata pravila AGENTS i CLAUDE, status, sledeći zadatak, rezultate i vodič, originalnu autorsku reviziju, paket ZIP, remediation dokaze, sve izmene od prethodne revizije, lab/install i lab/media. Autorski izveštaj izvan repozitorijuma identičan je verzionisanom. CI zaključci potiču iz isporučenih GitHub zapisa za [Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49813381501) i [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49813381504), oba success u prvom pokušaju, uključujući sanitizere. Status draft i mergeable preuzet je iz primopredaje. Nisam ponavljao CI gateway izvršavanje.

| Identifikator | Vrednost |
|---|---|
| Integrisana osnova | `c3f421661ea303335aee9c9b04331e8dff994dab` |
| Direktni roditelj | `78debd5d6e8d5d2675796e950b0862cacf5c259f` |
| GitHub HEAD, APP /SOURCE_SHA i ZIP | `2b7d6fc28ff0f64892504c1431241330e6084299` |
| DEPS | `b28473be54b3d56acf4ff167ec9edbd4831c7e7183e271b0182e198677328262` |
| APP | `348895ef23c5041d1d8b77ba713b817a720c54bf67e6a29b420c87cb13030e92` |
| VM baza | `ba9fbd800b49c53291fe488d40f8e26e4901b79a798be55d0e9545104a2c7043` |

**Nema razlike između SOURCE_SHA na ovom medijumu i završnog SHA-a.** Završni commit sadrži kod i dokumentaciju, 59 promenjenih fajlova. lab/media/application.sh zapisuje HEAD i koristi git archive. Poređenje control_plane, lab i oba odabrana dokumenta je čisto. Svež render slota odgovara APP-u. Odvojen je izvor gateway slike `059a4a786c7f69fedcf618e43d6daf0751c7e455`. Git stablo gateway je isto na sva tri proverena SHA-a, f5f70404b814db5a7e4385c590cee2b2e716b64c. Stablo migracija 5323c3cdf62340926d6f8f46b6770e5b2fdfbfee isto je pre i posle sanacije. U odnosu na integrisanu bazu dodata je 006, a 001–005 su neizmenjene.

Obe etikete, spoljni i unutrašnji manifesti se poklapaju. Ponovo izračunati SHA-256 za 280 DEPS i 138 APP fajlova, bez viška ili manjka u izdvojenim stablima. Pet pinovanih payload fajlova se poklapa. Dokazi su disks, tree, base.diff, remediation.diff, comparison.log, APP.verify i DEPS.verify.

## 4. Rezultati kontrolne ravni

Koristio sam postojeći opt-in, require_local, označene privremene kontejnere pinovane na PostgreSQL 18.7, nasumični loopback port i provere identiteta kontejnera. Testovi koriste simulirane procese i interni TestClient. Nema stvarnog REST Start-a, gateway procesa ili poziva upravljaču gosta.

| Proba | Pozivi dvojnika | Ishod |
|---|---|---|
| a · bind nije stigao, izlaz | start | succeeded |
| b · upis postoji, odgovor izgubljen, izlaz | start | succeeded |
| c · proces živ | start, stop | succeeded |
| d · samo authority ima zapis | start | succeeded |
| e · nema zapisa | start | succeeded |
| f · novi boot pre potvrde | start | succeeded |

Svih šest posle Stop-a ima stopped/stopped, reliable=true, vacant=true, quarantined=false, runtime_generation=null i superseded za prethodni Start. Proverena su polja, ne samo ishod unittest-a. U četiri ranije blokirana slučaja regresije proveravaju audit i novi odobreni Start. Nema automatskog drugog dispatch-a ili force-clear putanje. Broker obnavlja potvrdu živog identiteta. Authority nezavisno proverava cilj, komandu, token, boot i stanje slota. Posle promene boot-a traži eksplicitni Stop.

U dodatnoj probi broker vidi prazan slot posle izgubljenog bind-a. Samo authority vidi redom pending job, PID, active, neprazan cgroup ili bind. Svaki put generacija ostaje 1 uz nula dokaza. Tek nakon uklanjanja svih prepreka audit beleži vacant_exit_certified, quarantine_resolved i succeeded uz ukupno jedan start. Stari dokaz preko dve sekunde i ponovljen nonce odbijeni su. Svež dokaz je potrošen jednom. Pogrešna invokacija zadržava lease.

Prošli su gubitak i obnova sesije, greške servera, oporavak petlje i zastarela telemetrija. Čitanje od 120 ms ostalo je reliable bez karantina. Pravi tip GLib.Error dodatno je ubrizgan u answer, vraća unavailable i sledeći odgovor uspeva. Stvarna magistrala nije korišćena. Ostaviti za gosta granicu 100 ms za start/stop/certify/refresh, 500 ms za čitanja, SQL 80 ms i proveru pouzdanosti posle 15 s. Izmeriti ceo put sa ponovnim hashiranjem artefakta.

**Čist prolaz** je 138/138 kontrolnih, 79/79 dev, Ruff check i format za 37 fajlova control_plane i lab. Dodatnih šest testova prošlo je u zasebnom okruženju. Originalni izlazi su control-clean.log, dev-repeat.log, ruff.log, extra.log i glib.log. U extra.log ranija istraživačka proba prijavila je ResourceWarning za nezatvorenu test konekciju.

Sačuvani su i prvi pokušaji. U control.log je šest originalnih proba, zatim tri greške readiness-a jer je drugi Python proces nad istom bazom generisao drugi FIXTURE_KEY. Postojeći key_probe odbijen je u database.py:83. Nova baza sa istim test kodom prolazi. Uputstvo za ponavljanje treba da razdvoji baze ili koristi isti proces i ključ. U dev.log sandbox je zabranio dva loopback socketa. Pun dev prolaz sa dozvoljenim lokalnim socketima je zelen.

## 5. Offline zavisnosti i PostgreSQL

Iz read-only QCOW2 mape rekonstruisao sam privremeni prikaz ext4 particije i pročitao /var/lib/dpkg/status pomoću debugfs bez montiranja. Ubuntu 24.04.5 LTS, 475 instaliranih paketa, identičan status iz originalnih dokaza, SHA-256 `bd3876a7d9fdd7239a62853a867159ff7ae0eaa826ef29ac2e753c660aed1632`. Privremeni prikaz nije sačuvan.

- gpgv potvrđuje tri Ubuntu InRelease potpisa ključem F6ECB3762474EDA9D21B7022871920D1991BC93C i PGDG ključem B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8. Potvrđeni su veličina i SHA-256 korišćenih indeksa. Od 243 DEB datoteke 129 dolazi iz noble, 91 iz updates, 18 iz security i 5 iz PGDG. Dodatno provereni lokalni Packages, veličine, hash, ime, verzija i arhitektura naspram dpkg-deb.
- Sveža izolovana konfiguracija resolve.sh offline koristi jedino file izvor. APT rc=0, 200 novih, 43 nadogradnje, 0 uklanjanja, 0 nerešenih. Svih 243 Inst i 243 Conf odgovara isporučenom planu. Pokušaji čitanja kompresovanih varijanti u apt.log prethode uspešnom čitanju lokalnog Packages. PostgreSQL server i klijent su 18.7-1.pgdg24.04+5. libpq5 je zaseban klijentski paket 19.0-2.pgdg24.04+1.
- Oba seta od 18 wheel-ova identična su i vezana za isti Git lock. Pip dry-run bez indeksa prolazi. Stvarna instalacija venv-a i Gio import iz sistemskog gi ostaju za gosta. Dokazi su guest.log, signatures, manifest.tsv, index.log, apt.log, offline.sim, apt.diff i wheels.log.

Uz celovit guest.sh proveravaju se root, QEMU, tačan UUID, samo lo, amd64 i noble. packages.sh traži ISO, hash sadržaja, poreklo, tačan dpkg status i odsustvo standardnih PostgreSQL putanja. Plan se poredi po imenima, zato zadržati spoljni pin ISO-a. create_main_cluster=false se zapisuje pre apt-a. Postinst paketa postgresql-common koristi ucf. Simulacija ne izvršava maintainer skripte. Zahtevati da konfiguracija opstane i pg_lsclusters ostane prazan. Ne nastavljati nakon greške.

Privatni klaster koristi /var/lib/kl-pg, Unix /run/kl-pg port 55432, listen_addresses prazan, peer za postgres, pet SCRAM prijava i odvojene DSN fajlove uz umask 077. Bootstrap odvaja NOLOGIN vlasnika, config i worker, migrator koristi SET ROLE. API i supervisor dele predviđeni Fernet ključ. Tajne nastaju ekskluzivnim upisom, a markeri se ne kreiraju automatski.

**Granica provere identiteta baze.** database.sh:45–62 odbija nedostajući par data/cluster.id, drugi sistemski identifikator, pogrešan OID i dodatne obične baze. Pre migracije ponovo proverava aktivni klaster. Brojanje osam neprivilegovanih kl_* rola nije potpuna provera imena, članstva, LOGIN i grantova. Na svežem putu prvi administratorski upis u redu 33 prethodi poređenju aktivnog identifikatora u redu 48. Zato pre pripreme proveriti odsustvo konkurentskog servisa, efektnu jedinicu, drop-in fajlove i socket. Preporuka je poređenje identifikatora odmah nakon pokretanja, pre CREATE DATABASE. Kod ponovne pripreme proveriti stvarni ACL. Ne tvrditi da je skripta isprobana protiv stranog klastera. Nepoznat ili delimičan klaster znači prekid i povratak na čist overlay.

SQL testovi rade dve migracije, provere privilegija, ključa i checksum-a. Dodatno pg_dump i pg_restore u zasebnu test bazu pokazuju da su prava pet prijava jednaka tek posle database_acl.sql. Sačuvani su trigger i runtime pogled sa 30 kolona. Kl_authority ima pet dozvoljenih lifecycle funkcija. U gostu zahtevati dva uspešna prolaza kompletne skripte, isti system identifier, OID, ključ i ACL, bez TCP-a. Za hladnu kopiju zaustaviti pisce i DB, proveriti checksum arhive i vratiti podatke i tajne kao par. Skloniti markere, proveriti odsustvo pending operacija i uskladiti stanje sa broker/authority zapisima van arhive. U sumnji vratiti ceo overlay. Fizički restore nije izvršen.

## 6. Runtime, LabGate i poreklo

Ponovo sam obradio tri OCI sloja, config, manifest i izdvojio runtime model. Iz nezavisnog čitanja unsquashfs pseudo izlaza svi zapisi se poklapaju sa runtime.json i ponovo izvedenim OCI inventarom. Ima 95 običnih fajlova, 337 linkova i 99 direktorijuma. Provereni su tipovi, UID/GID, modovi, ciljevi linkova, bajtovi, prazan /config i /output, odsustvo privilegovanih regularnih fajlova i normalizacija etc/network/if-up.d/dad na 0755. Digest je `7aff1ed1fb11a1802b41e4ea153d5405de92e805ff3340e8d05db0b32e5fa956`. ELF je `fe7287f8e27ce9397f692afc011268b8f9e0aac22422b04767c9a9129e016d8b`, interpreter /lib/ld-musl-x86_64.so.1. Zatvorene su zavisnosti libsrt, jansson i musl. Gateway nije izvršavan.

Na modelu zasnovanom na pravim bajtovima slike pojedinačna izmena loader-a, libsrt.so.1.5.3 ili ELF-a obara LabGate. Model mountinfo odbija rw, dodatni podmount, drugi backing file, nenulti offset i drugi tip sistema fajlova. Instalacioni inventory obilazi celo stablo. Pri svakom pozivu gate proverava celu sliku, digest manifesta i odabrane izvršne putanje i biblioteke. Ne radi potpun novi obilazak svih 531 putanje. U gostu potvrditi ro,nosuid,nodev, stvarni loop i dostupnost sysfs iz servisnih prostora, bez dodatnih mount-ova. Nije izveden privilegovani mount.

Promenljiva KLIPER_LAB_LIFECYCLE=1 sama ne otvara gate. Lokalni profil zahteva i guest.json vezan za machine-id, hipervizor i QEMU, root kontrolu putanja i verified-artifact vezan za unit, ELF, inventar i SquashFS. Podrazumevani i production profil ostaju 501. U internom TestClient-u svi slotovi 02–10 pojedinačno vraćaju 403 za obe operacije čak i uz pozitivne simulirane uslove. Restart ostaje 501.

**MediaMTX 1.21.2.** Nezavisna offline provera koristila je već keširani Sigstore trusted_root.json. Provereni su Fulcio lanac u vreme upisa, GitHub OIDC issuer, SAN `https://github.com/bluenviron/mediamtx/.github/workflows/release.yml@refs/tags/v1.21.2`, DSSE potpis, Rekor SET, Merkle dokaz uključenja i potpis checkpoint-a. SLSA v1 vezuje commit `914e39535ece709919ac325aaeed98d394ed9093`, checksums i linux_amd64 arhivu. Binar iz arhive je identičan APP binaru, SHA-256 `0ffb7f18210d08ee38cb16668c4f3a2c96622e69d401119c0026d078a2b89523`. Nije osvežavan TUF niti pokretan MediaMTX. Detalji su u sig.py, sigstore.log i runtime.log.

**Gateway.** Tri podudarne lokalne gradnje, oznaka source i isto Git stablo ne potvrđuju izdavača. Za redovno prihvatanje potreban je dokaz pouzdanog graditelja koji vezuje izvor i OCI manifest. Za ovaj lab preporučujem da vlasnik, tek nakon zatvaranja B1/B2, pisano prihvati preostali rizik isključivo za jedan ručni pokušaj slota 01 u ovom UUID-u na čistom overlay-u, bez NIC-a, deljenja, stvarnih podataka i DVR-a. Evidentirati novi APP digest, tačan OCI manifest iz runtime.log, ELF, rootfs i SquashFS. Izuzetak prestaje posle Stop-a, greške, promene artefakta ili rollback-a. Izričito isključiti server, druge slotove i ponovljene pokušaje. Zasebno evidentirati odluku GW-SRT-1. Nijedan izuzetak ne predstavlja odobrenje Start-a.

## 7. Servisi, VM i praktične provere

Pregledao sam svih deset renderovanih jedinica, tmpfiles, polkit, mrežni plan i tri nft skupa. Nema automatske veze kontrolnih jedinica ka pokretanju gateway-a. Nema enable koraka, Restart=no. Prvi systemd-analyze u nepotpunom test korenu prijavio je odsutan sysinit.target. Ograničena provera i zatim provera sa privremenim targetima i zamenskim izvršnim putanjama prošle su. Videti unit.log i units2/3.log. Ovo ne dokazuje efektivnu konfiguraciju u gostu.

| Servis | Identitet | MiB | Bitna granica |
|---|---|---:|---|
| api | kl-api 24101 | 256 | 127.0.0.1:18081, IPAddressDeny/Allow, tri LoadCredential, broker i D-Bus nedostupni |
| db | postgres, grupa kl-db | 512 | Privatna mreža, RuntimeDirectory, jedini početni servis baze |
| supervisor | kl-supervisor 24102 | 256 | DSN i Fernet, kl-ipc, konfiguracija slota |
| broker | kl-broker 24103 | 128 | Privatna mreža, AF_UNIX, polkit samo start/stop gw@01, bez DSN-a |
| authority | kl-authority 24105 | 128 | Authority DSN, kl-proof, kl-gw01 netns za UDP posmatranje |
| gw@01 | kl-gw01 24201 | 320 | RootDirectory, /config ro, /output rw, bez capabilities |
| mtx | kl-mtx 24104 | 640 | kl-mtx, privatni SRT i HLS, hash lozinki |
| source | kl-source 24107 | 192 | Sintetički TS, loopback UDP 12020 u kl-gw01 |
| reader | kl-reader 24106 | 64 | Privatni netrc preko LoadCredential |
| live | kl-reader 24106 | 320 | Isti UID kao reader, dodatne video/render/audio grupe i DRM/ALSA/tty7 |

Identiteti reader i live se dele. Njihov redosled je važan. Svi servisi imaju MemoryMax, ograničenja CPU i TasksMax nisu jednaka niti su svuda eksplicitna. Potvrditi efektivne UID/GID, supplementary groups, zabranu pristupa tuđim tajnama, SO_PEERCRED, prava socketa, NoNewPrivileges, capability skup, IP filtre i limite. Proveriti polkit za 02 bez StartUnit. Mrežni plan razdvaja kl-gw01, kl-mtx i kl-reader bez default rute. Proveriti nft, egress, zabranu prosleđivanja, odsustvo 8888/8890 u glavnom prostoru i nepristupačnost bez autentikacije. Sam 404 bez izvora ne dokazuje ACL.

**VM.** Oba qemu-img check su čista. Jedini backing je read-only baza sa tačnim hash-om, nema prisutnih sektora na dubini 0. Pravi host preflight vidi KVM, osam niti, 14505 MiB dostupno i 830 GiB slobodno. Sandbox je sakrio KVM, oba izlaza su sačuvana. Skripte predviđaju Q35/KVM, 2 vCPU, 4096 MiB, 20 GiB, fiksni UUID, -nodefaults, -nic none, bez monitora, portova i deljenja, GTK, VGA std i Intel HDA output. Dva IDE CD-a imaju indekse 2 i 3, raw i readonly=on. Novi mediji još nisu u VM offline direktorijumu. Tamo je raniji odbijeni ISO. Priključenje je provereno iz definicije, bez boot-a.

Rollback proverava proces i hash, preimenuje overlay i pravi nov nad bazom. Pre toga potvrditi potpuno gašenje i slobodno odredišno ime, jer oznaka vremena ima rezoluciju sekunde. Posle toga proveriti lanac i qemu-img check. Sačuvati stari privatni overlay. Nije izvršena zamena diska.

**MPV.** ffprobe potvrđuje H.264 640×360 i AAC 48 kHz, oko 10 s. Posle posebne odluke o Start-u proveriti aktivni slot, zatim izvor i autentikovani HLS na 10.63.2.1:8888/ch01/index.m3u8. Reader je Type=exec. Povratak systemctl start nije potvrda uspeha curl-a. Sačekati inactive, Result=success i ExecMainStatus=0 pre Live. Proveriti privatni include preko LoadCredential, nasleđivanje autentikacije na segmente, slobodan tty7, DRM master, bochs, snd-hda-intel, ALSA default, prikaz i ton 880 Hz. Bez root plejera i dodatnog export diska. Uskladiti stariji pasus o export.img u rezultatima sa aktuelnim vodičem.

Procena je 3520 − 64 + 320 = 3776 MiB, uključujući 1024 za OS. Preostaje 320 MiB ili 7,8%. To je tesna planska margina. Za sada zadržati 4096 uz sekvencijalni reader i Live. Pre i tokom testa pratiti MemAvailable, memory.current/peak/events, PSI, swap, CPU throttling i ispuštene frejmove. Prekinuti pri OOM-u, rastu pritiska uz zastoj ili gubitku kontinuiteta. Ako merenje pokaže nedovoljnu rezervu, najmanja korekcija za povratak na prethodnih 576 MiB je +256 MiB na 4352 uz odobrenje promene profila. Performanse nisu dokazane.

**Pre ikakvog stvarnog Start-a** proveriti stvarne jedinice i drop-in fajlove, readiness, odsustvo job-a, procesa, popunjenog cgroup-a, UDP binda, lease-a i aktivnih namera. Proveriti 401/403/501, pogrešan marker i artefakt, gubitak brokera i authority-ja, D-Bus i vremena na bezbednim probama. Scenarije koji zahtevaju stvarni proces odložiti do posebne autorizacije. Jedino vlasnik može odobriti jedan Start. Nakon njega potvrditi identitet, Live i autorizovani Stop uz prazan slot i audit. Nema automatskog ponavljanja.

## 8. Dokazi i granice

Arhiva PR10-evidence.zip sadrži neizmenjene izlaze, kompletan remediation diff i pomoćne provere izvan aktivnog repozitorijuma. SHA256SUMS pokriva fajlove u evidence. Pomoćne skripte dokumentuju lokalne ulaze i zavise od originalnih putanja, postojećeg okruženja i zaštita. Nisu instalacioni paket. Nisu menjani izvorni kod, aktivni Git checkout, gost, diskovi, mrežna konfiguracija, postojeći dev stack, staging ili server. Nema instalacije paketa, merge-a, commit-a, pokretanja VM-a, gateway-a ili pravog lifecycle poziva.
