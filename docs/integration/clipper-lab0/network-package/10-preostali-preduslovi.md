# 10. Tačan spisak preostalih operativnih preduslova (stanje pripreme)

Stvarni LAB-0A: **NO-GO**. Primena mrežnog paketa: **nije odobrena** (odobrena je samo izrada).

1. Integracija PR #28: PR #35 i PR #28 su spojeni (integracija `414c4d4`); PR #36 je usklađen sa novom osnovom i ostaje draft, bez odobrenja za merge ili primenu.
2. **B2** rotacija lozinke gosta preko konzole, pre mreže.
3. **B3** nezavisan pregled ovog mrežnog paketa i pisano odobrenje primene (`LAB0A_APPROVAL_REF`).
4. **B4** odobren boot VM-a, kopija diska, hash.
5. **B5** SHA-256 digest tokena od Clipper strane, kanalom koji vlasnik odredi.
6. **B6** potpisana saglasnost: manifest u fazi `consent` (`check manifest --stage consent` = 0) pre omogućavanja mreže; izvršenje se upisuje naknadno (`record`).
7. Bilateralna potvrda predloženih kriterijuma (95 % OK, ≤ 2 uzastopna ne-OK) ili dogovor da se ocenjuju samo izmerene vrednosti.
8. Nepoznanice koje se razrešavaju tek u preflight-u B (gostu se do tada ne pristupa): stvarni `nft list ruleset` gosta (mogući konflikt druge input tabele sa `policy drop`), prisustvo `/usr/lib/systemd/systemd-socket-proxyd`, tačan `ss -ltn` gosta.
9. Slobodan TCP 18181 i UDP 11020–11029 na domaćinu u času termina.

Nije dirano: PR #27 i paket 3 (Caller profil), produkcioni REST API, Start, playback, DVR.
