# Phase 1A.3.3 · Kriterijumi memorije i zaštita tokom soak testa

Osnova je `53063c48c25a417b77a67171f958b53ffe1ac840`. [Phase 1A.3.2](phase1a3.2-results.md) zadržava originalni FAIL i dokaze. [Nezavisna revizija](reviews/phase1a3.2-memory-acceptance-2026-12-14.md) prihvata funkcionalnost deset kanala, uslovno prihvata memorijsku stabilnost i traži korekciju kriterijuma. Nova desetominutna proba nije preduslov po toj preporuci.

[Operativni vodič](phase1a3.md) dokumentuje prag od 1843,2 MiB i jednostrane granice +5,5 MiB/min za ukupnu memoriju, +2,75 MiB/min za NextGC/2 i +65 MiB za porast medijane živog heapa. Aktivni nadzor vrha i HLS dijagnostika važe i za jednosatni režim. Kratka kalibracija proverava funkciju i preventivni prag. Pokretanje jednosatnog testa zahteva posebnu saglasnost vlasnika.

## Provere pre kalibracije

- 79 razvojnih i harness testova. Pokriveni su rast, GC, skokovi, pad početnog nivoa, HLS pokrivenost, kernel vrh između uzoraka, kontrolisano gašenje, nepotpuni dokazi i blokada neodobrenog testa.
- [Ponovljene Claude simulacije](evidence/phase1a3.3/claude-simulations.log) imaju iste rezultate kao nezavisni izveštaj. To je offline provera modela sa 300 ponavljanja po scenariju. Izvorno merenje zadržava svoju presudu.
- Kratku kalibraciju veži za tačan SHA sa zelenim CI-jem. Izveštaj te probe je `report.json` u privatnom direktorijumu pokretanja. Proveri deset A/V rezultata, bilans, stanje postojećih servisa, sve uzorke HLS dijagnostike i dvostruko čišćenje pre odluke o odobrenju.

## Ograničenja merenja

Deset minuta slabo razdvaja veoma spor rast od GC oscilacija. Kratka provera ne meri dugoročan trend. Polling može propustiti priliku za prekid tokom naglog skoka pre nego što hard limit reaguje. Kernel peak beleži maksimum između uzoraka. Podaci NextGC/2 su procena veličine živog heapa. Shared-server pilot je blokiran.
