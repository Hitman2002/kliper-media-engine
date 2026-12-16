# PR #10 · Ciljana nezavisna potvrda B1/B2

16.12.2026. · [PR #10](https://github.com/Hitman2002/kliper-media-engine/pull/10) · `2b7d6fc28ff0f64892504c1431241330e6084299` → `c12b606fa41828545d9f6a4ad5865ae01ce10984`

**NO-GO za merge i instalaciju.** B1 je zatvoren. Originalni kvar B2 je otklonjen, ali dodatni test je pokazao da sva četiri ulaza još mogu prihvatiti pogrešan identitet gosta.

| Predmet | Odluka | Razlog |
|---|---|---|
| B1 | APPROVED | 5/5 direktorijuma, tačni identiteti i dry-run pre upisa |
| B2 | CHANGES REQUIRED | Interni argument može preskočiti čišćenje okruženja |
| Novi APP ISO | CHANGES REQUIRED | Sadržaj odgovara Git-u, uključuje preostalu grešku B2 |
| DEPS ISO | APPROVED | Isti prihvaćeni SHA-256 |
| Instalaciona dokumentacija | APPROVED WITH CONDITIONS | Putanja i rollback su jasni. Tvrdnju o obaveznom čišćenju okruženja uskladiti sa ispravkom, a broj scenarija sa testom |
| Git integracija | CHANGES REQUIRED | Zadržati draft do zatvaranja B2 |
| Instalacija u postojećem VM-u | CHANGES REQUIRED | Posle ispravke zahtevati nov APP i ciljanu proveru |

## Jedina preostala blokada

[Red 6 zajedničke zaštite](https://github.com/Hitman2002/kliper-media-engine/blob/c12b606fa41828545d9f6a4ad5865ae01ce10984/lab/install/application.sh#L6) veruje prvom argumentu `--clean-env` kao potvrdi da je već obavljen restart sa praznim okruženjem i Bash -p. Argument može doći spolja. U tom slučaju ostaju nasleđene funkcije, a guest.sh koristi nekvalifikovani cat za čitanje DMI podataka.

U mrežno izolovanom dvojniku postavio sam pogrešnog DMI proizvođača, uz ostale ispravne uslove. Nasleđena test funkcija simulirala je očekivanog proizvođača samo za taj jedan podatak. Rezultati za sva četiri ulaza su u controlpair.log.

| Uslov sa pogrešnim proizvođačem | Ishod |
|---|---|
| Samo nasleđena funkcija, dokumentovani poziv | 4/4 odbijena, rc=70, bez mutacija i upisa |
| Samo interni argument | 4/4 odbijena, rc=70, bez mutacija i upisa |
| Oba istovremeno | **4/4 prihvaćena, rc=0** |

U trećoj grupi dvojnik je zabeležio 20 poziva označenih kao write za application, 24 za database, 6 za runtime i 8 za packages. Detektovano je redom 9, 14, 0 i 7 promenjenih putanja unutar test kontejnera. Brojač poziva obuhvata i pojedine provere. Log potvrđuje i stvarne zahteve za mutirajuće radnje poput install, mount, initdb i apt-get install, koje su presreli dvojnici. Nema dokaza o zaobilaženju samo promenljivom u redovnom pozivu ili sticanju root privilegija. Nalaz se odnosi na eksplicitno traženo odbijanje nepotvrđenog identiteta pre upisa.

**Minimalna ispravka** je ukloniti poverenje u argument kao dokaz čistog okruženja. Zahtevati stvarni privilegovani režim Bash-a bez uvezenih funkcija pre nastavka, koristiti apsolutne putanje za provere identiteta i odbiti spoljašnji interni argument u običnom pozivu. Dodati tri kontrolne kombinacije za sva četiri ulaza. Pri pogrešnom identitetu zahtevati non-zero, nula mutirajućih poziva i nula upisa. Ponoviti ciljane probe i CI, zatim ponovo izgraditi i proveriti APP. DEPS ostaje prihvaćen.

## Šta je prošlo

- **B1.** Upotrebljeni su sačuvani binar i biblioteka iz prethodno proverene baze gosta, systemd 255.4-1ubuntu8.17. Relativna putanja ponovo daje 1. Apsolutna /mnt/app/slot/kliper.conf daje 0 iz /mnt/app, /mnt/app/slot, /, /tmp i /elsewhere. U jednokratnom kontejneru potvrđeno je osam korisnika sa jednakim UID/GID za kl-api, supervisor, broker, mtx, authority, reader i source redom 24101–24107 i kl-gw01 24201. Uz njihove grupe potvrđeni su kl-ipc 24110, kl-proof 24111 i kl-db 24112. ISO fajl je root:root 0444. Pogrešan vlasnik, dozvoljen upis drugima, link, posredan roditelj, direktorijum i pad dry-run-a zaustavili su aplikacionu skriptu bez mutacija ili upisa. Videti sysusers.log, permissions i extra.log.
- **B2.** Ponovljen originalni bezopasni test starog uvoda, svih osam je nastavilo rad. Na novom APP svih osam je odbijeno. Test u commitu ima **19 × 4 = 76** negativnih proba, dokumentacija navodi 72. Svih 76 vraća 70 uz reached=0, mutations=0, files=0. Dodatne četiri provere nečitljivog helper-a sa uklonjenim DAC_OVERRIDE takođe prolaze. Osam pozitivnih kontrola radi samo sa dvojnicima. Originalni izlazi su original.log, campaign.log i extra.log. U prvoj dodatnoj probi database je stao posle simuliranih upisa zbog test funkcije bez argumenta. Ponovljeni izolovani kontrolni test u controlpair.log uklanja tu grešku testnog okruženja.
- **Mediji.** APP `eda920a5b475af31d6b3c40f360d8cc32a9940a54b468ccfbd45ef0f3b7d69d1`, manifest `10c0127507764973373feb262ede9a0f1c048469f58d7e7271be73402b5bae2c`. Svih 140 fajlova potvrđeno bez viška. SOURCE_SHA, PR i grana pokazuju završni commit. Git arhiva odabranih izvora i novi render se poklapaju. OCI, MediaMTX, SquashFS, runtime inventar i migracije 001–006 identični su ranijem APP-u. DEPS `b28473be54b3d56acf4ff167ec9edbd4831c7e7183e271b0182e198677328262`. Zavisnosti nisu ponovo revidirane.
- **Regresije.** Nezavisno 140/140 Control Plane sa izolovanim PostgreSQL 18.7 i postojećom razvojnom zaštitom, 79/79 dev, Ruff check i format PASS, Bash sintaksa 10/10. GitHub potvrđuje [Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49827286898) i [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49827286906) na završnom SHA-u, oba success, run_attempt=1. Svi kontrolni zbirovi dostavljenog ZIP-a i njegov diff se poklapaju.

Gateway provenance i GW-SRT-1 ostaju odluke vlasnika. Prvi stvarni Start zahteva odvojeno odobrenje posle instalacije i negativnih OS provera. Bez izmene koda, diskova, dev stack-a ili staging-a. VM i gateway nisu pokrenuti, stvarni REST Start nije pozvan i paketi nisu instalirani.
