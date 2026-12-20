# Prvi Live test · slot 01 · procedura

**Odobrenje za jedan pokušaj iskorišćeno je 17.12.2026.** [Rezultat je FAIL](phase1b2.7-results.md). Posle koraka 4 izvršeni su prekid i REST Stop. Koraci 5–7 ostaju neprovereni. Ne ponavljati bez nove odluke vlasnika.

**Pre novog pokušaja** potrebna je [ciljana nadogradnja](lab-upgrade.md) i [laboratorijska zaštita od automatskog recovery-ja](phase1b2.9-results.md) (druga ciljana nadogradnja, posebno odobrenje i potvrda). `unit_sha256` u koraku 2 već odgovara nadograđenoj jedinici. Na nenadograđenom gostu gate zato odbija.

## Uslovi pre početka

1. Vlasnik pisano odobrava jedan stvarni Start i pravljenje dva markera.
2. Vlasnik pisano odlučuje o **PR11-GW-1**. Preporuka [revizije](reviews/phase1b2.6-pr11-codex-2026-12-16.md): jedan slot, jedan izvor, jedan pokušaj, bez automatskog ili ručnog reconnect-a. Svaki novi pokušaj traži novu odluku.
3. Gateway provenance i GW-SRT-1 važe samo za ovaj izolovani jednokanalni lab.
4. Koristi se overlay iz [završne instalacije](phase1b2.6-results.md). Ne radi se rollback pre testa.

## 1. Boot i polazno stanje

Na hostu, iz korena checkout-a:

~~~bash
sh lab/vm/30-run.sh 5a6f6ae0e047685ca604cabb98e731618664c2e3d48ce41480e2622a96d5bce0
~~~

U root Bash konzoli gosta. Posle reboot-a ništa ne kreće samo.

~~~bash
cd /opt/kliper-lab \
  && bash runtime.sh --prepare-empty-slot \
  && bash database.sh --prepare-private-cluster \
  && systemctl start kliper-api kliper-mtx kliper-authority kliper-broker kliper-supervisor
curl -fsS http://127.0.0.1:18081/health/ready
K=/etc/kliper-lab
API=http://127.0.0.1:18081/api/v1
ID=$(cat /root/channel.id)
C=$API/channels/$ID
curl -fsS -K $K/monitor.curl $C/status; echo
systemctl show kliper-gw@01 -p MainPID -p ActiveState
systemctl list-jobs --no-legend
ip netns exec kl-gw01 ss -H -lun 'sport = :12020'
~~~

Zahtevati `ready`, pouzdan `stopped`, `MainPID=0`, bez poslova i slobodan port. Proveriti i `amixer -c0 sget Master` (instalirano stanje: 73 %, uključen).

**Preflight 60 s (obavezno pre markera).** Uzimati uzorak statusa na svakih 5 s tokom 60 s (13 uzoraka). Svaki uzorak mora imati pouzdano `stopped`, `MainPID=0`, bez poslova i slobodan UDP 12020. Pojava `evidence_unavailable` ili nepouzdanog stanja prekida pripremu **pre** pravljenja markera. Uzorci idu u jedan fajl u gostu, a u evidenciju samo sažetak, ne ceo izvoz.

**Serijska konzola nije kanal za velike izlaze.** Ne izvoziti dugačke logove ni žurnal kroz serijski port dok servisi rade. Procena je da to troši budžet od 80/100 ms (nije dokazano, vidi [plan dijagnostike](evidence-unavailable-diagnostics-plan.md)). Izvoz tek posle STOP+60 i MARKERS_REMOVED+60, uvek istog opsega i istog načina.

**Dugačke komande i SQL.** Ne kucati duge komande preko QMP-a (oko 80 s) i ne nizati navodnike kroz više slojeva (`\x27` i `$"..."` ne rade). Pripremiti skriptu na hostu, preneti je sa proverom SHA-256 i pokrenuti. Za SQL koristiti `psql -f` ili dolar-navodnike (`$$ ... $$`), ne jednostruke navodnike u komandnoj liniji.

## 2. Markeri

Referentne vrednosti su izvedene **van gosta**: `elf_sha256`, `runtime_rootfs` i `squashfs_sha256` iz prihvaćenog APP ISO-a, a `unit_sha256` iz jedinice u paketu za nadogradnju. Ne zamenjivati ih vrednostima izračunatim u gostu. Ako provera odbije, stati.

~~~bash
python3 -I - <<'PY'
import hashlib, json, os, pathlib
machine = pathlib.Path("/etc/machine-id").read_text().strip()
documents = {
    "guest.json": {"lab": True, "slot": 1,
                   "machine_id_sha256": hashlib.sha256(machine.encode()).hexdigest()},
    "verified-artifact": {"approved": True, "slot": 1,
        "unit_sha256": "4a3a65a0d828e6a743f141472bf6bef46cac44cf31d4ad080ad1dded34751491",
        "elf_sha256": "fe7287f8e27ce9397f692afc011268b8f9e0aac22422b04767c9a9129e016d8b",
        "runtime_rootfs": "7aff1ed1fb11a1802b41e4ea153d5405de92e805ff3340e8d05db0b32e5fa956",
        "squashfs_sha256": "b514f5fdcac0af9b3ffc1e911073c182e30c426562d317dc62d24c9c0f47e500"},
}
for name, value in documents.items():
    path = pathlib.Path("/etc/kliper-lab") / name
    with open(path, "x") as file:
        json.dump(value, file)
    os.chmod(path, 0o644)
PY
/opt/kliper-lab/venv/bin/python -I -c 'from control_plane.lab_gate import LabGate; print(LabGate(True).active())'
~~~

Mora ispisati `True`. Gate se proverava pri svakom zahtevu, pa restart servisa nije potreban. Od ovog trenutka Start je moguć.

## 3. Nadzor, u drugoj konzoli (tty2), tokom celog testa

~~~bash
K=/etc/kliper-lab; C=http://127.0.0.1:18081/api/v1/channels/$(cat /root/channel.id)
while :; do
  date -u +%T
  curl -sS -m3 -K $K/monitor.curl $C/status; echo
  systemctl show kliper-gw@01 -p MainPID -p ActiveState -p NRestarts -p MemoryCurrent -p CPUUsageNSec | tr '\n' ' '; echo
  cat /run/kliper-lab/ch01/status/* 2>/dev/null; echo
  free -m | sed -n 2p
  journalctl -q --since -5s -p warning --no-pager -o cat
  sleep 5
done 2>&1 | tee /root/live-monitor.log
~~~

## 4. REST Start

~~~bash
ETAG=$(curl -fsS -D - -o /dev/null -K $K/monitor.curl $C | tr -d '\r' | awk -F': ' 'tolower($1)=="etag"{print $2}')
curl -fsS -i -K $K/manage.curl -X POST -H "Idempotency-Key: $(cat /proc/sys/kernel/random/uuid)" -H "If-Match: $ETAG" $C/start | tee /root/start.txt; echo
OP=$(tail -n1 /root/start.txt | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["operation_id"])')
sleep 10
curl -fsS -K $K/monitor.curl $API/operations/$OP; echo
curl -fsS -K $K/monitor.curl $C/status; echo
systemctl show kliper-gw@01 -p MainPID -p ActiveState -p InvocationID
ip netns exec kl-gw01 ss -H -lunp 'sport = :12020'
~~~

Očekivati 202, operaciju `succeeded`, `observed_state` `listening`, pouzdano stanje, `MainPID` veći od 0 i UDP 12020 vezan na 127.0.0.1. Inače korak 9.

## 5. SRT izvor, jednom

~~~bash
systemctl start kliper-source
sleep 10
systemctl show kliper-source -p ActiveState -p NRestarts
cat /run/kliper-lab/ch01/status/*; echo
~~~

U telemetriji gateway-a brojači prijema moraju rasti, bez gubitaka i grešaka. Supervisor i dalje prikazuje `listening`, pa to samo po sebi nije dokaz prijema.

## 6. Autentikovani HLS: lista, segment, odbijanja

HTTP uspeh readera nije dovoljan (ostatak R-4). Reader je `Type=exec`, pa sačekati kraj.

~~~bash
systemctl start kliper-reader
while systemctl is-active -q kliper-reader; do sleep 1; done
systemctl show kliper-reader -p Result -p ExecMainStatus

T=$(mktemp -d /root/hls.XXXXXXXX)
U=http://10.63.2.1:8888/ch01
h() { ip netns exec kl-reader curl -fsS -L --max-redirs 3 -m10 -c $T/jar -b $T/jar --netrc-file $K/reader.netrc "$@"; }
h $U/index.m3u8 > $T/master.m3u8 && head -1 $T/master.m3u8 | grep -x '#EXTM3U'
# Prazne redove izbaciti, inače se uzme prazan red i vrati HTML plejera umesto liste.
MEDIA=$(grep -v -e '^#' -e '^$' $T/master.m3u8 | head -1)
h "$U/$MEDIA" > $T/media.m3u8 && head -1 $T/media.m3u8 | grep -x '#EXTM3U'
SEG=$(grep -v -e '^#' -e '^$' $T/media.m3u8 | tail -1)
test -n "$MEDIA" && test -n "$SEG"   # prazna promenljiva = sesija je istekla ili je procedura pogrešna
h "$U/$SEG" > $T/segment.ts && test -s $T/segment.ts
ffprobe -v error -count_frames -show_entries stream=codec_type,codec_name,width,height,nb_read_frames -of compact $T/segment.ts
ffmpeg -v info -i $T/segment.ts -af volumedetect -f null - 2>&1 | grep -E 'frame=|max_volume|[Ee]rror'
grep -m1 '^#EXT-X-MEDIA-SEQUENCE' $T/media.m3u8
# Napredak se dokazuje brojem MEDIA-SEQUENCE. Ne ispisivati i ne čuvati URI segmenta: nosi ?session=.
sleep 6; h "$U/$MEDIA" | grep -m1 '^#EXT-X-MEDIA-SEQUENCE'

# Negativne probe: URL bez ikakvog ?session= parametra (taj parametar je capability i prolazi bez kredencijala).
SEGBARE=${SEG%%\?*}
case "$SEGBARE" in *session*) echo "URL i dalje nosi session, stati" >&2; exit 1;; esac
for auth in "" "-u preview:wrong"; do
  ip netns exec kl-reader curl -s -L --max-redirs 3 -m10 -c /dev/null -b /dev/null $auth -o /dev/null -w '%{http_code}\n' $U/index.m3u8
  ip netns exec kl-reader curl -s -L --max-redirs 3 -m10 -c /dev/null -b /dev/null $auth -o /dev/null -w '%{http_code}\n' "$U/$SEGBARE"
done
rm -rf "$T"   # liste i segment sadrže ?session= URI-je, ne ostavljati ih
~~~

Zahtevati: `Result=success`, obe liste, neprazan segment, dekodirane video i audio okvire, ton iznad tišine, veći MEDIA-SEQUENCE posle čekanja i sva četiri odgovora 401.

**Pravila za HLS proveru (iz nezavisne revizije Listener testa).**

- Ceo korak 6 izvršiti u jednom prolazu. HLS sesija ističe, pa kasnije ponavljanje daje prazan `SEG`.
- Odbijanja (401) proveravati samo na **golim putanjama** bez `?session=`. Adresa sa `?session=` koju je server izdao važi kao sposobnost (capability) i MediaMTX je prihvata bez kredencijala (200). To nije greška, ali takav URL je tajna.
- URL-ove sa `?session=` ne upisivati u izveštaje, evidenciju, commit poruke ni PR opise. Pre čuvanja izlaza ukloniti vrednost: `sed -E 's/(session=)[^&" ]+/\1REDACTED/g'`.
- Besmislena (`?session=bogus`) i pogrešna kredencijalna adresa moraju dati 401. Navesti sva tri ishoda (gola, pogrešna lozinka, izmišljena sesija).
- Vremenski kod u izvoru se ponavlja jer se datoteka vrti (`-stream_loop`). Napredovanje proveravati po MEDIA-SEQUENCE, ne po vremenskom kodu.

## 7. MPV: slika i zvuk

Za audio dokaz pre pokretanja, preko postojećeg lokalnog QMP socket-a na hostu, snimati samo zvuk gosta (`wavcapture <fajl> snd0`, kasnije `stopcapture 0`).

~~~bash
systemctl start kliper-live
chvt 7
~~~

Posle `chvt 7` tastatura ide u MPV konzolu, ne u shell. Pre svake komande u shellu vratiti se sa Ctrl+Alt+F1 (`guest.py key ctrl alt f1`). Komanda otkucana na tty7 se ne izvršava.

Potvrditi: dva snimka ekrana sa razmakom od 10 s pokazuju da vremenski kod napreduje, snimak zvuka sadrži neprekidan ton od 880 Hz, `systemctl show kliper-live -p ActiveState -p MemoryPeak -p CPUUsageNSec` i `free -m` bez pritiska (bez swap-a, bez OOM-a). Posmatrati najmanje 5 minuta.

## 8. Kontrolisani Stop

~~~bash
systemctl stop kliper-live kliper-source
chvt 1
curl -fsS -i -K $K/manage.curl -X POST -H "Idempotency-Key: $(cat /proc/sys/kernel/random/uuid)" $C/stop | tee /root/stop.txt; echo
OP=$(tail -n1 /root/stop.txt | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["operation_id"])')
sleep 15
curl -fsS -K $K/monitor.curl $API/operations/$OP; echo
curl -fsS -K $K/monitor.curl $C/status; echo
systemctl show kliper-gw@01 -p MainPID -p ActiveState
systemctl list-jobs --no-legend
ip netns exec kl-gw01 ss -H -lun 'sport = :12020'
runuser -u postgres -- /usr/lib/postgresql/18/bin/psql -X -h /run/kl-pg -p 55432 kliper -c 'table lifecycle.audit' -c 'select runtime_generation, runtime_op from lifecycle.runtime'
~~~

Zahtevati `succeeded`, pouzdan `stopped` sa `exit_confirmed`, `MainPID=0`, slobodan port i prazan zakup. Posle `systemctl stop kliper-source` jedinica ostaje `failed` sa `ExecMainStatus=255` (FFmpeg izlazi tako na SIGTERM). To je očekivano, ne čistiti ručno i ne tumačiti kao grešku gateway-a.

**STOP+60.** Posle potvrđenog Stop-a uzimati uzorak statusa na 5 s tokom 60 s (13 uzoraka): `stopped`, pouzdano, `MainPID=0`, slobodan port, bez `evidence_unavailable`. Tek tada ukloniti markere:

~~~bash
rm /etc/kliper-lab/guest.json /etc/kliper-lab/verified-artifact
~~~

**MARKERS_REMOVED+60.** Odmah posle uklanjanja markera ponoviti isti nadzor 60 s (13 uzoraka). Zabeležiti trenutak uklanjanja (UTC) i `LabGate` (`False`). Svaki `evidence_unavailable` sa tačnim vremenom ide u izveštaj odvojeno po fazama: pokretanje, preflight, Start→Stop, STOP+60, MARKERS_REMOVED+60. Tek posle ova dva prozora gasiti VM.

## 9. Prekid

Prekinuti pri: neslaganju identiteta, izostanku prijema ili HLS-a, gubicima, restartu ili OOM-u, tajni u logu, neočekivanoj mrežnoj dostupnosti.

1. `systemctl stop kliper-live kliper-source`
2. Sačuvati `journalctl -b -u 'kliper-*'`, `/root/live-monitor.log`, telemetriju, SRT odbijanja i CPU/RAM.
3. Poslati REST Stop (korak 8) za potvrđenu invokaciju. Ne gasiti nepoznat proces i ne uklanjati markere bez potvrđenog Stop-a.
4. Ako Stop ne uspe, ne popravljati stanje ručno. Sačuvati dokaze i ugasiti izolovani VM (`systemctl poweroff`); overlay ostaje za analizu.
5. Ne ponavljati pokušaj bez nove odluke.

Dokazi pre objave prolaze proveru tajni. `preview.conf`, `reader.netrc` i cookie jar ne napuštaju gosta.
