# PR #13 · ciljana nezavisna potvrda · 17.12.2026.

[PR #13](https://github.com/Hitman2002/kliper-media-engine/pull/13) · draft · 02f2b03 → `9ea1f202f683627be44e9ad03498065a15287acf`

| Stavka | Odluka |
|---|---|
| B-1 | PASS. Izvorni režimi odgovaraju paketu. |
| B-2 | Obe originalne greške zatvorene. Otvoreno dokazivanje porekla procesa kada je posao završen bez zapisa. |
| U-3 | PASS. Brava nad postojećim /root, bez lock fajla. |
| Upgrade paket | Integritet i probna primena PASS. Primena u gostu zadržana zbog B-2. |
| Merge | CHANGES REQUIRED zbog neispunjenog zahteva za potvrdu identiteta. |
| Nadogradnja postojećeg VM-a | NO-GO do zatvaranja B-2. |

## B-2 · šta je nezavisno potvrđeno

Originalni edge.py nad PostgreSQL 18.7 i systemd dvojnikom daje karantin backend pri isteku 120 s sa prisutnim PID-om i aktivnim poslom, kao i pri neupisanom identitetu aktivnog posla. I po završetku posla ostaju zakup generacije 1 i jedno slanje. Istek je simuliran promenom roka u privremenoj evidenciji (edge.log).

**Otvoren slučaj posle završetka posla.** U identity.py sam izazvao neuspeh upisa start_job odmah nakon slanja, obnovio brokera, a pre prve provere postavio drugi InvocationID i PID 678 umesto 321. Posla više nema. Dva odvojena dvojnika za broker i authority vide istu zamenu u istoj jedinici, na istom boot-u, sa istim artefaktom i vezanim portom. Rezultat je listening bez karantina, sa upisanom authority evidencijom za drugu invokaciju. Jedan negativni slučaj od sedam pada (identity.log, replacement). Originalna invokacija prolazi. Različiti ID-evi kod posmatrača, drugi boot, prazna cgroup, PID 0 i drugi artefakt odbijeni su.

U control_plane/unit_broker.py:297–307 pending=0 prolazi i bez start_job. Ako nedostaje i sačuvana invocation, poređenje koristi trenutno očitanu vrednost. slot_authority.py:287–327 proverava trenutno stanje i DB operaciju, pa tek tada kreira prvi zapis. Time se potvrđuje koja invokacija sada radi. Nedostaje nezavisna veza sa konkretnim slanjem.

**Granica nalaza.** Zamena je ubrizgana na dvojniku. Restart=no i zabrana drugih pokretača u lab profilu smanjuju rizik. Nije dokazano da redovan tok sam stvara drugu invokaciju. Dokumentovano usvajanje aktivne jedinice posle pada je očekivano, ali samo po sebi ne zadovoljava traženu strožu garanciju porekla.

Za zatvaranje zahtevati nezavisno zabeleženu vezu operacije sa invokacijom ili zadržati zakup i karantin bez automatskog listening kada nema takvog dokaza. Očuvati bezbedan Stop i sprečiti ponovno slanje. Ponoviti samo ovaj slučaj, legitimni oporavak i Stop.

## B-1 i U-3

Svih 126 relevantnih putanja sa Rock Ridge odgovara testnom spisku. Od 117 fajlova sedam skripti ima 0555, a 110 fajlova 0444. Ekstrakcija je dala 0755 za devet direktorijuma koje originalni actual.sh vraća na 0555. Nije bilo normalizacije fajlova APP-a. Instalirani BASELINE ima 155 stavki 0444, sedam 0555 i devet 0644 (mode-check, integrity).

Originalni actual.sh daje check=0 i apply=0. Izlaz 1 potiče od stare završne provere koja očekuje nepromenjene ciljeve. Odvojeni cycle.sh potvrđuje svih 171 stavku BASELINE, šest ciljnih hash vrednosti i režima, evidenciju applied → rolled-back, reload i četiri aktivna kontrolna servisa na dvojniku. Dostavljeni zapis sa pravim systemd i PostgreSQL ima 16/16.

Tokom zadržanog check-a deskriptor 9 pokazuje na /root. Paralelni check, apply i rollback odbijeni su zbog zauzete brave, bez promena praćenih ciljeva, evidencije i servisa. Posle oslobađanja prolaze apply i rollback. Ponovni apply je odbijen. /run/kliper-upgrade.lock nije nastao (cycle.log).

## Integritet i regresije

Arhiva `40764d21de944f9f58e80973356876d4ba6244e6388ad0b17d2bbfd53d18975a` prolazi 43/43 sume. Paket iz instalirane verzije 67536ff do cilja nezavisno je izgrađen i identičan dostavljenom. Svih devet stavki prolazi. PACKAGE_SHA256 je `16d44e0fccacc52686307c7349ba19aa3afeca6819509787f2f6afaf64af717a`.

[Channel Manager](https://github.com/Hitman2002/kliper-media-engine/actions/runs/50086037486) i [Native gateway](https://github.com/Hitman2002/kliper-media-engine/actions/runs/50086037811) prošli su iz prvog pokušaja na završnom SHA.

Lokalno test_systemd 67/67 i test_upgrade 3/3. Poslednji test uključuje prekide apply i rollback, relevantne za oslobađanje nove brave pri prekidu procesa. Dodatna proba zamene invokacije je van tih skupova.

Postojeći VM, radni server i projektni kod nisu menjani. Nije bilo ISO izrade ni stvarnog Start-a. Posle zatvaranja B-2 ostaju posebno odobrenje transporta i provera stvarnog gosta pre apply. Novi Start traži zasebno odobrenje. PR11-GW-1 ostaje otvoren, N-1 odvojen.
