# Kliper Media Engine — razvojna pravila

Pročitaj `docs/architecture.md`, `docs/protocol-matrix.md`, `docs/api-contract.md` i `docs/decisions.md` pre promene ponašanja servisa. Ovaj repozitorijum je novi, samostalni Engine; ne menjaj Laravel produkciju.

- Radi na zasebnoj Git grani. Ne koristi produkcione pristupne podatke, privatne snimke ili produkcione portove u testovima.
- Svaka funkcija mora raditi bez Laravel aplikacije. Laravel je opcioni API klijent.
- Konfiguriši input, output i DVR odvojeno. Ne spajaj identitet kanala, eventa, assignment-a i recording session-a.
- Za SRT razlikuj lokalni bind port od udaljenog porta. Stream ID je odluka Caller strane; prazna vrednost nije putanja niti autentikacija.
- Aktivna konfiguracija prolazi validaciju konflikta portova, adresa i udaljenih destinacija. Tajne se ne loguju i ne ubacuju u shell komande.
- DVR segmenti moraju biti izolovani po session ID-u. Reconnect je prekid unutar sesije, ne nova sesija. Nikad ne preuzimaj segmente iz druge dodele.
- Pozivi za aktivaciju i snimanje moraju biti idempotentni. Razdvoji desired i observed state i dokumentuj ponašanje nakon restarta.
- Zavisnosti i kontejnerske slike pinuj na proverene verzije; digest zaključaj pre produkcionog deploy-a. Svaku pretpostavku o backend-u proveri dokumentacijom ili testom.
- Napiši samo ciljane testove koji potvrđuju ponašanje. U izveštaju jasno odvoji izvršene testove od planiranih i navedi ograničenja merenja.
- Ne dodaj frontend, cloud infrastrukturu ili nove servise dok ih konkretna faza ne zahteva.
