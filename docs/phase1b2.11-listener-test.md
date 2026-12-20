# Prvi laboratorijski SRT Listener test · M2 Listener ACCEPTED

Izvršen 20.12.2026 u izolovanom lab VM-u (slot 01, `-nic none`), po odobrenju i prihvaćenom planu SRT testova. Nezavisna formalna revizija je prihvatila test i vlasnik je potvrdio **M2 Listener ACCEPTED**. Test se **ne ponavlja**. Ceo izveštaj i privatni dokazi su van repozitorijuma (sadrže putanje i zapise gosta); ovde su samo prihvaćene činjenice.

## Uslovi

PR11-GW-1 prihvaćen samo za ovaj jedan izolovan pokušaj, nalaz ostaje otvoren. Svi B2-LAB-1 uslovi na snazi (slot 01, jedan sintetički izvor, Start samo kroz broker, dokaz jedinstvene invokacije, bez drugih pokretača). Paket 2 (`aed40df`, `PACKAGE_SHA256` `6f9b74ff…7738`) primenjen pre testa. `AUTO_RECOVERY=False`, `Restart=no`. Granice 80/100 ms nepromenjene.

## Izvršeno

- Preflight 60 s na 5 s (13 uzoraka): svi čisti. Tek tada markeri.
- Tačno jedan REST Start (HTTP 202), jedna invokacija jedinice (jedini InvocationID u žurnalu), jedan zakup.
- Jedan sintetički FFmpeg Caller izvor. Povezan 974 s (193 uzorka).
- Kontrolisani REST Stop (202), `exit_certified`, `stopped`/pouzdano/`exit_confirmed`, `MainPID=0`, UDP slobodan, zakup 0. Markeri uklonjeni, `LabGate=False`, VM isključen.

## Izmereno

| Veličina | Vrednost |
|---|---|
| Preneto | 110,86 MB, 0,911 Mbit/s |
| RTT (medijan) | 0,046 ms |
| Gubici, retransmisije, odbijanja, reconnect, drop, greške | 0 |
| CPU gateway-a (medijan) | 1,56 % jednog jezgra |
| RAM gateway-a | 7,6 MiB |
| Gost | 535–690 MiB, swap 0, OOM 0 |
| HLS | `avc1.64001e`/`mp4a.40.2`, 640x360, 25 fps, MEDIA-SEQUENCE napreduje |
| Audio | 28,6 s neprekidan ton od 880 Hz |

## Otvorene opservacije (osnov za ovu fazu)

1. **`evidence_unavailable`**: izvezeni žurnal ima **8** događaja (00:16:58 pri pokretanju, 00:53:39 oko **STOP+20 s**, i šest od 00:59:34 do 01:00:09 dok sam izvozio veliki serijski log), a završni brojač kaže **9** (poslednji 01:00:29, nije u izvozu). Nijedan u preflight-u ni u prozoru Start→Stop. Uzorkovanje 60 s koje je izvršeno počelo je od uklanjanja markera, dakle je to MARKERS_REMOVED+60 (bez događaja), a STOP+60 nije uzorkovan. Uzrok **nije dokazan**, serijsko opterećenje je samo hipoteza. [Plan dijagnostike](evidence-unavailable-diagnostics-plan.md).
2. Posle Stop-a jedinica `kliper-source` ostaje `failed` (255), što je očekivano za FFmpeg na SIGTERM.
3. Nedostaci procedure (parsiranje liste, semantika `?session=`, uzorkovanje posle Stop-a, rad posle `chvt`) ispravljeni u [proceduri](first-live-procedure.md).
4. Vremenski kod izvora se ponavlja zbog `-stream_loop`.

## Šta ovaj test ne pokriva

Caller režim, `reconnect`, File Sink, automatski recovery, mrežni pristup gosta, radni server. Caller je na postojećem VM profilu **NO-GO**; pripremni razvoj je u [Caller profilu](phase1b2.12-caller-lab-profile.md).
