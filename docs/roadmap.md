# Razvojni plan Kliper Media Engine-a

## Trenutno stanje

- **Phase 1A.2, lokalno provereno.** Native SRT gateway, Caller i Listener, dva nezavisna izlaza, Live HLS preview preko MediaMTX-a, nadzor procesa i SRT statistika. [Rezultati](phase1a2-results.md) i [Zorin provere](zorin-development-setup.md) opisuju granice merenja. File Sink je testni izlaz.
- **Phase 1A.2.1, u toku.** Odobreni zadaci B1–B4 i DEV-1/DEV-2 ostaju neizmenjeni. Ovo pojašnjenje obima ne dodaje zahteve toj fazi.

## Planirani rad i kriterijumi prihvatanja

Sledeće oblasti opisuju ciljni proizvod. Redosled implementacije i rokovi ostaju otvoreni.

| Oblast | Kako proveravamo rezultat |
|---|---|
| Kanali, portovi i procesi | Operater preko REST API-ja konfiguriše SRT Caller ili Listener, pokreće i zaustavlja stream i vidi stvarno stanje posle restarta. Konflikti portova se odbijaju. |
| Protokoli i monitoring | Za svaki podržani ulaz i izlaz provereni su prijem, distribucija i oporavak prema [matrici protokola](protocol-matrix.md). Operater vidi prisustvo signala, bitrate, gubitke i stanje svakog izlaza. |
| Live HLS | API vraća URL plejliste kanala. Ovlašćeni player prikazuje aktuelni signal bez potrebe da DVR bude uključen. |
| DVR i arhiva | Operater bira odobrenu lokaciju i politiku snimanja. Sesije imaju odvojene segmente. Proveravaju se kvote, čuvanje, oporavak i integritet arhive. |
| DVR HLS tokom prenosa | Dok snimanje traje, player sa URL-om sesije reprodukuje raniji deo i dobija nove završene segmente. Posle reconnect-a vidi označeni prekid. Sledeći događaj na istom kanalu ne menja prethodnu plejlistu. |
| Samostalni administrativni panel | Bez glavne Kliper aplikacije operater upravlja kanalima, procesima, izlazima, snimanjem i arhivom, prati statistiku i proverava Live i DVR reprodukciju. |
| Kapacitet | Posebno izmeriti dugotrajan rad deset kanala sa DVR-om i paralelnom reprodukcijom. Dosadašnji test jednog kanala ne potvrđuje taj kapacitet. |

## Integracija sa glavnom Kliper aplikacijom

Glavna aplikacija koristi [REST API i Live/DVR HLS URL-ove](api-contract.md). Samo glavna aplikacija upravlja korisničkim video projektima i pruža video editor, sečenje, montažu, izdvajanje i eksport klipova. Te funkcije su van plana Media Engine-a.
