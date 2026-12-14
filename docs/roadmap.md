# Razvojni plan Kliper Media Engine-a

## Trenutno stanje

- **Phase 1A.2, lokalno provereno.** Native SRT gateway, Caller i Listener, dva nezavisna izlaza, Live HLS preview preko MediaMTX-a, nadzor procesa i SRT statistika. [Rezultati](phase1a2-results.md) i [Zorin provere](zorin-development-setup.md) opisuju granice merenja. File Sink je testni izlaz.
- **Phase 1A.2.1–1A.2.3, završeno.** Prihvaćene su ispravke gateway-a, merenja i bezbednog upravljanja razvojnim resursima. [Završna revizija](reviews/phase1a2.3-final-review.md) i [status](../PROJECT_STATUS.md) beleže obim prihvatanja.
- **Phase 1A.3, priprema.** [Harness i dijagrami](phase1a3.md) dostupni su za lokalnu proveru. [Preflight i uslovi prolaza](../NEXT_TASK.md) za deset lokalnih SRT kanala sa File Sink-om i Live HLS-om prethode merenju. [Kratka kalibracija](phase1a3.1-results.md) je prošla. [Produžena kalibracija](phase1a3.2-results.md) nije zadovoljila kriterijum stabilnosti. [Phase 1A.3.3](phase1a3.3-results.md) uvodi aktivnu memorijsku i HLS proveru. Za jednosatni test potrebni su kratka kalibracija na istom SHA-u, svež GO i odobrenje vlasnika. Zaseban budući test DVR kapaciteta zahteva sesijski DVR.
- **Shared-server pilot je blokiran.** Lokalni rezultat ne odobrava rad na serveru.
- **Dokumentacija je deo svake isporuke.** Primeni [plan dokumentacije](documentation-plan.md) u istom PR-u kao funkcionalnost.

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
