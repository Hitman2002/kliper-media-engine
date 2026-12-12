# Kliper Media Engine

Zajednička pravila za sve agente i saradnike su u [AGENTS.md](AGENTS.md). Prati isti opseg faze, bezbednosne granice, Git pravila i obavezu dokumentovanja testova. Tehnički izvor istine je `docs/`.

## Mandatory shared server isolation

Korisnička politika izolacije u `AGENTS.md` ima prioritet nad drugim tehničkim pravilima projekta. Na zajedničkom serveru koristi samo naše resurse: Compose project `kliper-engine-staging`, root `/srv/kliper-engine-staging/`, sopstvene kontejnere, mreže, volumene i bazu. UDP 11020–11029 koristi samo ako su slobodni; prvi testovi ostaju na loopback ili kontrolisanoj privatnoj mreži.

Ne menjaj i ne restartuj tuđe servise, kontejnere, mreže, volumene, baze, konfiguracije ili podatke. Ne menjaj globalni Docker, daemon, OS, NVIDIA driver/Toolkit, RAID, particije, mount lokacije ili firewall; ne radi globalni prune i ne preuzimaj zauzet port. Biblioteke instaliraj samo u naše image-e. Test, update i rollback ograniči na naš projekt. Kod konflikta prilagodi naš projekt ili zaustavi rad i prijavi blokadu.
