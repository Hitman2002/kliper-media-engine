# PR #10 · Završna nezavisna potvrda B2

16.12.2026. · [PR #10](https://github.com/Hitman2002/kliper-media-engine/pull/10) · c12b606 → `4d3bfe426d5aebdaf9cf7febb4acec8fdae371fd`

**GO za merge pregledanog SHA-a. Uslovni GO za praktičnu instalaciju u postojećem izolovanom VM-u.** Nema preostale tehničke blokade u pregledanom diff-u.

| Predmet | Odluka | Osnov |
|---|---|---|
| B2 | APPROVED | Oba prethodna kvara reprodukovana na starom APP-u i odbijena na novom |
| Novi APP ISO | APPROVED | 140/140, izvor i manifest odgovaraju završnom commitu i primopredaji |
| Git integracija PR #10 | APPROVED | Grana i PR imaju isti SHA, oba CI pokretanja uspešna iz prvog pokušaja |
| Instalacija u postojećem VM-u | APPROVED WITH CONDITIONS | Samo provereni mediji, čist overlay, bez aktivacije lifecycle-a |

## Nezavisni testovi

Pregledan je ceo poslednji diff i potvrđena jednakost sa dostavljenim ZIP-om. Probe su izvršene samo u jednokratnim Ubuntu kontejnerima bez mreže. Instalateri su uzeti sa dva APP medijuma, sa read-only ulazima i dvojnicima sistemskih naredbi. U dokazima newapp označava prethodni c12b606, a b2iso završni 4d3bfe4.

- Originalna kombinacija starog argumenta i nasleđene funkcije pri pogrešnom DMI proizvođaču ranije je na sve četiri skripte dala rc=0 i simulirane mutacije. Sada sve četiri vraćaju 70 bez mutacija ili upisa. Dodatna BASH_ENV proba sa deaktiviranim ugrađenim naredbama ranije je stigla do mutacija na sve četiri. Sada svaka vraća 1 pre njih.
- **180/180 negativnih** ima nenulti izlaz, reached=0, mutations=0 i files=0. **28/28 pozitivnih** završava uspešno uz očekivane pozive dvojnika. Provereni su Bash, -p, čisto okruženje, relativna putanja, izvršna kopija, pogrešan gost, oštećen helper, nasleđene funkcije i opcije. Testirani source, sh, stdin i bash -c su odbijeni.
- Zajednička zaštita je ista u sve četiri skripte. Uklonjen je --clean-env. Proverava se početno okruženje i komandna linija kroz /proc. Pri neslaganju sledi ponovno pokretanje. Posebna proba pročitala je NUL-razdvojene podatke iz /proc procesa pri DMI proveri. Za sva četiri ulaza potvrđeni su samo HOME=/root i /bin/bash --noprofile --norc -p -- sa očekivanom skriptom i argumentom. Režim 0444 radi preko Bash-a. Pogrešan vendor, nečitljiv helper i stvarni novi red u argumentu odbijeni su bez upisa.
- Posle provere tipa, vlasništva, dozvola i SHA-256 za guest.sh obavezna je provera EUID, QEMU, UUID, samo lo, amd64 i noble. Alati za identitet imaju apsolutne putanje. Bash poredi tekst iz /proc bez NUL separatora, pa formulacija o tačnom poređenju argv u dokumentaciji ima ograničenje. Nije utvrđeno da to zaobilazi proveru gosta u podržanim pozivima. Proizvoljan kod koji root već izvršava pre ulaska u skriptu ostaje van granice ove garancije.

## Mediji i CI

APP `740537721ac1b36574260a57885782495b1dad1a645b72f26032341adbe2a6c0`  
Manifest `00d5e2355c3002d21448cbbccd7af0be68c009b493f3298ba2945c35560dbc16`  
DEPS `b28473be54b3d56acf4ff167ec9edbd4831c7e7183e271b0182e198677328262`

SOURCE_SHA odgovara PR-u. Svi uključeni Git izvori i dokumenti odgovaraju git archive. Nema nedostajućih ili dodatnih fajlova. Gateway OCI, MediaMTX, SquashFS, runtime inventar, slot, wheel-ovi, izvor i migracije 001–006 identični su prethodnom APP-u. Potvrđeni su [Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49858250874) i [Gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/49858250902), oba success na završnom SHA-u, run_attempt=1. B1, puni dependency audit i soak nisu ponavljani.

## Uslovi za instalaciju

Pre boot-a ponovo proveriti zamrznutu bazu, lanac čistog overlay-a, hash oba medijuma i read-only uređaje. Zadržati VM bez NIC-a i deljenja. Koristiti čistu konzolu bez BASH_ENV i komande bash putanja iz vodiča. Skripte na ISO-u su 0444, a mount je noexec. Pri odstupanju stati i nakon gašenja vratiti čist overlay. Potvrditi odsustvo PostgreSQL main klastera, dvostruku pripremu privatne baze i prazan slot. Ostaviti markere odobrenja odsutne.

**Odluka ne odobrava prvi Start.** Pre njega slede zasebne negativne OS provere, odluke vlasnika za gateway provenance i GW-SRT-1 i izričita saglasnost vlasnika za Start. Nema odobrenja za shared-server pilot. Revizija nije menjala kod ili VM diskove, instalirala pakete, pokretala VM ili gateway niti izvršila merge.
