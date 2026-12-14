# Razvojni plan Kliper Media Engine-a

## Trenutno stanje

- **Phase 1A.2, lokalno provereno.** Native SRT gateway, Caller i Listener, dva nezavisna izlaza, Live HLS preview preko MediaMTX-a, nadzor procesa i SRT statistika. [Rezultati](phase1a2-results.md) i [Zorin provere](zorin-development-setup.md) opisuju granice merenja. File Sink je testni izlaz.
- **Phase 1A.2.1–1A.2.3, završeno.** Prihvaćene su ispravke gateway-a, merenja i bezbednog upravljanja razvojnim resursima. [Završna revizija](reviews/phase1a2.3-final-review.md) i [status](../PROJECT_STATUS.md) beleže obim prihvatanja.
- **Phase 1A.3, APPROVED.** [Završni rezultat](phase1a3-final-results.md) potvrđuje deset SRT kanala sa File Sink-om i Live HLS-om tokom najmanje 60 minuta prema [kriterijumima 1A.3.3](phase1a3.md). [Phase 1A.3.2](phase1a3.2-results.md) zadržava FAIL. Zaseban budući test DVR kapaciteta zahteva sesijski DVR.
- **Shared-server pilot je blokiran.** Lokalni rezultat ne odobrava rad na serveru.
- **Dokumentacija je deo svake isporuke.** Primeni [plan dokumentacije](documentation-plan.md) u istom PR-u kao funkcionalnost.

## Planirani rad i kriterijumi prihvatanja

**Phase 1B · APPROVED WITH CONDITIONS.** Posle odobrene integracije i zelenog CI-ja na integrisanom SHA-u sledi [Channel Manager i REST API](../NEXT_TASK.md). Plan obuhvata deset konfiguracija, validaciju portova i SRT parametara, perzistenciju, autentikaciju, pojedinačne komande, nadzor procesa, centralni health i Live HLS URL. Željeno i zatečeno stanje kanala i zdravlje procesa imaju odvojena polja. Namerni Stop ne sme aktivirati oporavak.

Za produkciju su otvoreni [serverski nalazi](../PROJECT_STATUS.md), kvote i retencija, TSan, WAN prekidi, duži testovi, različiti bitrate i video profili i više gledalaca po putanji.

| Oblast | Kako proveravamo rezultat |
|---|---|
| Kanali, portovi i procesi | Operater preko REST API-ja konfiguriše SRT Caller ili Listener, pokreće i zaustavlja stream i vidi stvarno stanje posle restarta. Konflikti portova se odbijaju. |
| Protokoli i monitoring | Za svaki podržani ulaz i izlaz provereni su prijem, distribucija i oporavak prema [matrici protokola](protocol-matrix.md). Operater vidi prisustvo signala, bitrate, gubitke i stanje svakog izlaza. |
| Live HLS | API vraća URL plejliste kanala. Ovlašćeni player prikazuje aktuelni signal bez potrebe da DVR bude uključen. |
| DVR i arhiva | Operater bira odobrenu lokaciju i politiku snimanja. Sesije imaju odvojene segmente. Proveravaju se kvote, čuvanje, oporavak i integritet arhive. |
| DVR HLS tokom prenosa | Dok snimanje traje, player sa URL-om sesije reprodukuje raniji deo i dobija nove završene segmente. Posle reconnect-a vidi označeni prekid. Sledeći događaj na istom kanalu ne menja prethodnu plejlistu. |
| Samostalni administrativni panel | Bez glavne Kliper aplikacije operater upravlja kanalima, procesima, izlazima, snimanjem i arhivom, prati statistiku i proverava Live i DVR reprodukciju. |
| Kapacitet | Posebno izmeriti dugotrajan rad deset kanala sa DVR-om i paralelnom reprodukcijom. Prihvaćeni test deset kanala pokriva File Sink i Live HLS. |

## Integracija sa glavnom Kliper aplikacijom

Glavna aplikacija koristi [REST API i Live/DVR HLS URL-ove](api-contract.md). Samo glavna aplikacija upravlja korisničkim video projektima i pruža video editor, sečenje, montažu, izdvajanje i eksport klipova. Te funkcije su van plana Media Engine-a.
