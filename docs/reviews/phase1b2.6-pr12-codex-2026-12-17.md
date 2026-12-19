# Kliper Media Engine · nezavisna revizija PR #12 · 17.12.2026.

**GO za merge pregledanog stabla. Uslovni GO za čistu instalaciju do kontrolnih servisa i negativnih OS provera. NO-GO za prvi Start i Live.** Nema tehničke blokade instalacije. Reader sam ne dokazuje pristup HLS sadržaju.

[PR #12](https://github.com/Hitman2002/kliper-media-engine/pull/12) · fix/phase1b2.6-lab-diagnostics  
Baza `02e4bbfbbf8b814558ea08434755af3ef93ed572`  
Head `67536ff8f518830d272284f6617ec47658101650`  
Stablo `f8df7d95354ef323546decfd1725b3280a22df6f`

## R-2 · zatvoreno

Oba završna znaka u reader.nft odgovaraju C-1. Izolovano sam primenio generisani plan pravim ip i nft alatima. Prolaze TCP reader → MediaMTX 8888, UDP gw01 → MediaMTX 8890 i lokalni UDP 12020. Odbijeni su 8889, 8891 i 12021. Sva tri prostora imaju samo predviđene veze, bez podrazumevane ili spoljne rute, IPv4 prosleđivanja ili IPv6. Nema veth kraja na hostu. Pravila odbacuju ostali IP saobraćaj osim pripadajućih odgovora. Dnevnik gosta potvrđuje samo lo u glavnom prostoru i odbijanje gateway → HLS. Ovo je nalaz o IP mreži. Unix socketi imaju zasebne kontrole. Dokazi su u net-hash.log.

## R-3 · prihvaćeno u definisanom systemd profilu

U control_plane/secret_file.py redovi 15–65 provere se odnose na isti otvoreni deskriptor. Običan fajl, UID 0, jedan link, tačno 0440, ST_RDONLY i ACL v2 sa tačno pet unosa. Vlasnik i imenovani UID procesa čitaju, maska je r--, grupa i ostali nemaju pristup. GID 0 je zabeležen u gostu, kod ne proverava GID. Sam GID ne daje čitanje. Dodatni korisnik ili grupa, pogrešan UID, druga prava, hardlink, RW, neispravan ili odsutan ACL odbijaju se. Neočekivane greške prekidaju čitanje. Stari režim za sopstveni fajl bez grupnih i ostalih prava ostaje, uključujući ranije ponašanje sa hardlinkovima. O_NOFOLLOW čuva poslednju komponentu.

**Granica poverenja.** settings.py i lab_service.py veruju konfiguraciji procesa. API koristi %d, authority i supervisor koriste CREDENTIALS_DIRECTORY, sva tri imaju različite UID-ove. Poređenje roditelja pomoću Path je leksičko. Nema provere svakog roditelja, naziva aktivne jedinice ni porekla mount-a. U acl.log sintetički metapodaci pokazuju da prolaze i /run/credentials/.. i drugo ime jedinice uz potpuno odgovarajući opis fajla. Stvarni owner-only test prati symlink roditelja. Podmetnut direktorijum u /tmp sa 0440 je odbijen. Ovi primeri ne daju pristup tuđem UID-u. Potrebni su pouzdani root/systemd roditelji bez preusmeravanja, neizmenjeni unit-i i okruženje. Proveriti ih u čistom gostu. Ne davati nepouzdanom pozivaocu kontrolu okruženja. Nema dokaza o proširenju pristupa drugim servisnim UID-ovima. Isti UID nije zasebna granica.

Stvarni systemd-run sa LoadCredential je prošao u CI job-u 153920853179 i u gostu za tri servisna korisnika (dnevnik 161–174, 229–231). Prvi probe je pogrešno tretirao PermissionError kao kvar. Ispravljen je test. Lokalno su prošli testovi vlasnika i ACL-a, a no-new-privileges je zaustavio sudo pre lokalne privilegovane probe (target.log). Pozitivna potvrda se zato oslanja na originalne izvršene probe, bez novog podizanja gosta.

## R-4 · konkretan 302 zatvoren, potvrda sadržaja ostaje otvorena

Pokrenuo sam MediaMTX iz APP-a bez izvora u privatnim namespace-ovima, sa generisanim profilom i sintetičkim SHA-256 lozinkama. Stara komanda je za svaki slučaj dala 302 i rc=0. Nova prati jedno preusmerenje na isti ch01/index.m3u8?cookieCheck=1. Bez prijave i sa pogrešnom lozinkom dobija 401, sa ispravnom 404 jer nema izvora. Sva tri daju rc=22. Nema uspešnog prijema za dokaz pre Live-a.

Na HTTP dvojniku petlja staje posle tri preusmerenja sa rc=47. Druga IP adresa nije dobila Authorization. Netrc je za jednu adresu, nema --location-trusted, nft dozvoljava samo 10.63.2.1:8888. Curl sam ne zaključava odredište na istu putanju i protokol. **302 bez Location, prazan 204 i HTML 200 daju rc=0** (http.log). Test za 200 takođe koristi prazno telo. Unit odbacuje telo, a Type=exec znači da systemctl start ne čeka ishod curl-a. To ne blokira instalaciju. Za budući odobren test sačekati završetak reader-a, proveriti Result i ExecMainStatus, konačni URL za ch01, HTTP 200 i validnu #EXTM3U listu sa dostupnim medijskim segmentom. Odbiti pogrešnu i izostavljenu prijavu i uz aktivni izvor. Potom zasebno potvrditi MPV sliku, ton 880 Hz, resurse i Stop.

## Dijagnostika · prihvaćena kao dokaz

Pregledani su oba dnevnika, pet snimaka i skripte. Dijagnostički dnevnik iz ZIP-a, Git-a i lokalne sesije je identičan. Oba dijagnostička snimka odgovaraju lokalnim originalima. Korišćen je 029bfeb sa C-1 i C-2. Oba modula sa trećeg CD-a su bajtno identična završnom Git-u. application.sh ih kopira u venv i /opt. R-4 je u renderovanom unit-u. CD je tada preneo i potrebnu C-2, a novi APP sadrži obe korekcije. Dodatne sonde nisu instalaciona zavisnost.

- PostgreSQL i pet servisa aktivni posle C-2, migracije 001–006, nepromenjen identitet posle drugog poziva, bez DB TCP-a. Health ok/ready, API uzorci 9–27 ms. Slot 01 reliable stopped, exit_confirmed, MainPID=0, bez poslova, UDP 12020 slobodan. Prekid supervisora daje unknown i nepouzdano stanje, zatim oporavak.
- Prva negativna serija ima **67 PASS i 9 FAIL**. Dva FAIL su 302, sedam otpada na grupe, pogled audit, promenljivu namespace-a i brojanje redova. Izveštaj navodi osam grešaka probe i jednu R-4, što nije tačna raspodela po redovima. Ponovne provere razjašnjavaju devet rezultata. lifecycle.status u migraciji 003 koristi LEFT JOIN samo na aktivnu rezervaciju. Jedan red u lifecycle.runtime sa NULL runtime_generation i runtime_op potvrđuje odsustvo zakupa. Proveravati te kolone posle kreiranja kanala. Script exit 0 sam nije potvrda. Dnevnik podržava proverene API, socket, polkit, tajne, DB i mrežne zabrane. Nije ispitan svaki par uloge i privilegije.
- Restart servisa i baze, hladni restore sa checksum proverom i ručni povratak posle reboot-a prolaze. Dump je listan, restore je fizički. Prvobitni sandbox rc=127 i tri runtime FAILED razrešeni su ponovljenim probama uz BusyBox i ispravnu referencu. Gateway nije izvršen.
- bochs DRM i ALSA otvoreni. Snimak i log potvrđuju lokalni MPV 640×360, vrh 41,7 MiB. Čujnost nije proverena. Servisi oko 164 MiB, svaki ispod 0,3% jezgra u mirovanju. Sistem koristi 582/3915 MiB, 3333 MiB dostupno, disk 6,6/20 GiB. Nema merenja pod Live opterećenjem.

## APP i regresije · PASS

- APP SHA-256 `5a6f6ae0e047685ca604cabb98e731618664c2e3d48ce41480e2622a96d5bce0`
- Manifest `36c72b8df987e1e031cfa36af42925a479f91d237dcca6122cf5c57ef56ad2a2`
- DEPS `b28473be54b3d56acf4ff167ec9edbd4831c7e7183e271b0182e198677328262`

147/147, tačan skup putanja, SOURCE_SHA, Git archive izbor i nezavisno renderovan slot se poklapaju. Novih sedam su secret_file.py i šest testova/pomoćnih fajlova. Osam promena čine SOURCE_SHA, settings.py, vodič, po dve kopije reader.nft i reader unit-a i slot/inventory.json. Nema uklanjanja. OCI, MediaMTX, runtime.sqfs, migracije i ostali payload su nepromenjeni. Svih 18 wheel hash vrednosti odgovara lock fajlu.

[Control Plane](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49938721335) i [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49938721427) prošli su iz prvog pokušaja. GitHub log potvrđuje 153/153 i 79/79 na probnom spajanju. Priloženi lokalni control.log ima dva preskočena testa. Za pun rezultat merodavan je CI. Široke kampanje nisu ponavljane.

## Vodič i uslovi prelaska

1. Posle merge-a proveriti identično stablo. Baza ba9fbd80… i prazan lab01 potvrđeni su čitanjem lanca, proverom slike i mapom sa 0 prisutnih bajtova gornjeg sloja. Privatni stari overlay ostaje izdvojen.
2. Vodič prihvatam uz prilagođavanje putanja. Direktorijum 67536ff sadrži samo APP isporuku. Pre boot-a sačuvati prethodni offline APP 500c957f… zasebno bez prepisivanja, koristiti novi APP i ponovo potvrđeni postojeći DEPS. Ne ponavljati slepo petlju za dva nepostojeća ciljna fajla. Samo dva read-only CD-a, bez mrežne kartice i deljenja.
3. Zaustaviti se na prvom neuspehu. Bez ručnih zakrpa ponoviti instalaciju, proveriti root/systemd putanje i ACL, DB, svih pet servisa, negativne OS provere i prazan slot. Proveriti D-Bus/polkit posle nadogradnji i stanje posle reboot-a. Čuvati izlaze bez tajni. Bez markera i Start-a.
4. PR11-GW-1 ostaje otvoren do tehničkog zatvaranja ili posebnog pisanog prihvatanja. Gateway provenance i GW-SRT-1 važe samo za jednokanalni izolovani lab. Za stvarni Start potrebna je zasebna odluka vlasnika posle prihvatanja čiste instalacije i negativnih provera. Provera stvarnog sadržaja je uslov uspeha budućeg Live testa.

Nisam menjao repozitorijum, diskove, medije, host mrežu ni staging. Nisam pokretao postojeći VM, gateway, markere ili REST Start. Originalni ZIP i dijagnostički CD sačuvani su uz dokaze.
