# Phase 1B.2.7 · prvi Live test · 17.12.2026.

**FIRST LIVE — FAIL.** Gateway je vezao port, ali je kontrolni sloj stavio slot 01 u karantin pre pokretanja izvora. REST Stop je uspeo i zatvorio zakup. VM je ugašen. Novi Start zahteva novu odluku vlasnika.

## Opseg i preflight

Vlasnik je odobrio jedan pokušaj u kliper-lab-01. Integrisani commit `ab09fc3a6e9c2ae08ab6112091992a49f382217c`, APP sa 67536ff. Postojeća instalacija, 2 vCPU, 4096 MiB, samo lo, tri izolovana mrežna prostora, bez File Sink-a, DVR-a, GPU-a i spoljne mreže. Prošli su hash baze i oba CD-a, UUID, SquashFS i inventar, ELF i unit. PostgreSQL 18.7 prijavio je prethodno uredno gašenje i pg_is_in_recovery=false. Svih pet kontrolnih servisa i DB aktivni, API ready. Slot pouzdano stopped, exit_confirmed, PID 0, bez poslova, runtime zakupa ili UDP binda. Oba markera root:root 0644 prema proceduri, LabGate=True.

## Jedan pokušaj i kontrolisani prekid

Vremena su UTC iz gosta. Lokalno vreme u Beogradu je UTC+1.

| Vreme | Dokaz |
|---|---|
| 08:50:28.194 | Autentikovani REST Start, If-Match "1", jedinstven Idempotency-Key, HTTP 202. Operacija e56dce8b-90f0-41da-a2d7-6ac12433fdc3. |
| 08:50:32.188 | launch_pending, generacija 1. PID 1221, InvocationID a8837534-a6eb-4316-a15d-a168171edd12. Gateway Listening na 127.0.0.1:12020 u kl-gw01. |
| 08:50:32.383 | quarantine_backend. Desired running, observed orphaned, reliable=false, runtime lease 1. Posle 10 s operacija je još running. Nema potvrđenog vezivanja invokacije u authority. |
| 08:51:03.929 | Posle provere iste invokacije poslat autentikovani REST Stop sa novim ključem. HTTP 202, operacija 8ff1048f-aca9-415c-8b89-46892eff9d8c. Start prelazi u superseded. |
| 08:51:07.363 | Authority dokaz za istu invokaciju potrošen, exit_certified, quarantine_resolved, Stop succeeded. |
| 08:52:47 | Ponovo pouzdan stopped, exit_confirmed=true, karantin uklonjen, PID 0, prazna cgroup putanja, bez procesa gateway-a, izvora i plejera, bez poslova, restarta i UDP binda. Konfiguracija 12020 ostaje, runtime_generation i runtime_op su NULL. Markeri uklonjeni, LabGate=False. |

Posle uklanjanja markera upit operacije je vratio očekivani 501. Završna stanja operacija potvrđena su i SQL upitom. Systemd je zadržao failed, ExecMainStatus=3. Greška nije ručno obrisana. VM je ugašen putem systemctl poweroff. QEMU je izašao sa 0, qcow2 check je prošao.

## Nalazi za ciljanu dijagnostiku

1. **Start nije dobio potvrdu.** Pri pregledu pre Stop-a broker je imao samo fence, direktorijum authority je bio prazan. Oba zapisa postoje posle Stop-a. Prvo proveriti control_plane/unit_broker.py oko submit, settle i prvog records.write, zatim systemd_slot.py oko JobRemoved, Job i ListJobs, identiteta, PID-a i cgroup. Uzastopna čitanja tokom prelaza mogu dati različite snimke. Dnevnik beleži backend_unavailable bez tačne neuspele provere. Uzrok nije dokazan. Testirati izolovano sa dvojnicima i beležiti fazu odbijanja bez tajni, bez ponavljanja Start-a ili slabljenja provera.
2. **Gateway je izašao sa 3 tokom Stop-a.** Pre Stop-a media je Healthy, povezan, 0 grešaka. Završni zapis Stopping beleži writer_failed=true, errors=1 i incomplete_closes=1. Unit ima KillMode=control-group, a gateway/media_sink.c:230 vraća SIGTERM na SIG_DFL u podprocesu. Istovremeni signal roditelju i podprocesu je proverljiva hipoteza. Nema dokaza o tačnom signalu za podproces. Proveriti gašenje bez izvora i uredno zatvaranje obaveznog media sink-a. Zadržati proveru odsustva orphan procesa.
3. **N-1** ostaje odvojena provera gašenja PostgreSQL-a pri reboot-u. U ovoj sesiji preflight je prošao. Unit nije menjan. Uzrok ranijeg nalaza i predlog KillMode=mixed zahtevaju posebnu regresiju.

## Telemetrija bez izvora

Sedam uzoraka sa aktivnim gateway-em u razmaku od ukupno 30,45 s. CPU je razlika CPUUsageNSec kao procenat jednog jezgra. RAM je najveći uzorak MemoryCurrent.

| Servis | CPU % | MiB |
|---|---:|---:|
| PostgreSQL | 0,322 | 42,18 |
| API | 0,455 | 48,71 |
| MediaMTX | 1,058 | 39,04 |
| Authority | 0,000 | 35,51 |
| Broker | 0,001 | 33,15 |
| Supervisor | 0,013 | 26,98 |
| Gateway | 1,558 | 2,25 |

Gost ukupno 2,59% kapaciteta dva vCPU, 554–559 MiB od 3915 MiB, swap 0. Korišćenje diska poraslo je 40 KiB između prvog i poslednjeg aktivnog uzorka. Veza prema MediaMTX je postojala, bez medijskih podataka. Prijem i slanje 0 B, maksimum reda 0/4194304 B, odbačeno 0 B. Nema ulazne SRT sesije. RTT, gubici i retransmisije nisu merljivi. Nule ne potvrđuju kvalitet prenosa.

Izvor, reader i MPV nisu pokrenuti. Nema HLS liste ili segmenta, provere autentikacije uz signal, A/V dekodiranja, tona, slike, latencije ili petominutnog merenja. PR11-GW-1 nije ispitan jer FFmpeg nije pokrenut. Jednokratno prihvatanje rizika je iskorišćeno. Bez novog odobrenja nema ponavljanja, reconnect-a ili širenja profila.

## Dokazi

[REST Start](evidence/phase1b2.7/01-rest-start.png) · [Karantin i resursi](evidence/phase1b2.7/02-quarantine.png) · [REST Stop](evidence/phase1b2.7/03-rest-stop.png) · [Dnevnik i dokaz izlaska](evidence/phase1b2.7/04-final.png) · [Telemetrija bez izvora](evidence/phase1b2.7/05-telemetry.png) · [Prazan slot](evidence/phase1b2.7/06-stopped.png) · [Završni audit](evidence/phase1b2.7/07-audit.png) · [Monitor](evidence/phase1b2.7/live-monitor.log)

Nadzor je radio u pozadini na istoj konzoli uz zaseban journal. Pri pripremi je QMP propustio znakove u prvom upitu. Prvi prenos pomoćne skripte odbijen je pri raspakivanju. Pre aktivacije ponovljena je provera identiteta i potvrđeni su SHA-256 i sintaksa obe pomoćne skripte. Nije ponavljan REST Start.
