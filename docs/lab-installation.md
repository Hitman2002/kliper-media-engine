# Laboratorija 01 · instalacija i povratak

Ovo su komande za sledeću posebno odobrenu sesiju. Instalacija, negativne probe u gostu i prvi Start su tri odvojene odluke. Nema automatskog odobrenja, enable, produkcionog profila ili povezivanja na server. Zaustaviti se pri prvom odstupanju. Koristiti čist overlay i konzolu, bez SSH, mrežne kartice, host share-a i dodatnih diskova.

## 1. Provera bez pokretanja gosta

Veruje se odobrenom Git stablu i hash vrednostima iz odvojene primopredaje. Fajl pored ISO-a sam ne dokazuje poreklo. Na hostu iz korena checkout-a, kao običan korisnik, postaviti MEDIA na direktorijum isporuke i APP_SHA na 64 heksadecimalne cifre primljene od recenzenta. Kod na ISO-u je tačan commit iz SOURCE_SHA. Zato njegov hash nije smešten unutar tog commita.

~~~bash
set -eu
V="$HOME/Projects/kliper-lab-vm"
. lab/vm/vm.env
python3 lab/review/preflight.py
python3 -I lab/vm/check_disk.py "$V/disk"
printf '%s  %s\n' "$BASE_SHA256" "$V/disk/base.qcow2" "$OFFLINE_SHA256" "$MEDIA/KLIPER_DEPS.iso" "$APP_SHA" "$MEDIA/KLIPER_APP.iso" | sha256sum -c -
qemu-img check "$V/disk/lab01.qcow2"
isoinfo -R -i "$MEDIA/KLIPER_APP.iso" -x /SOURCE_SHA
for n in KLIPER_DEPS KLIPER_APP; do
  isoinfo -R -i "$MEDIA/$n.iso" -x /SHA256SUMS | cmp - "$MEDIA/$n.manifest"
done
~~~

Tražiti KVM, dve niti, 6 GiB MemAvailable, 45 GiB prostora i ugašen QEMU. Baza je prazan instaliran Ubuntu Server 24.04.5 amd64, 20 GiB, 475 paketa, bez Kliper servisa. Novi install sa istog Ubuntu ISO-a ne daje nužno isti disk ili dpkg inventar. Za drugu bazu ponoviti rešavanje, proveru i odobrenje pinova. Nikada ne prilagođavati hash pri grešci.

## 2. Offline mediji i simulacija

Tek po odobrenju gosta kopirati dva ISO-a pod nova imena u privatni offline direktorijum. Ne prepisivati postojeće medije. Priključuju se kao dva read-only CD-a. VGA std, GTK, Intel HDA output i PulseAudio preko hosta. Bez mikrofona, VNC, monitora ili export diska.

~~~bash
for n in KLIPER_DEPS KLIPER_APP; do
  test ! -e "$V/offline/$n.iso"
  install -m400 "$MEDIA/$n.iso" "$V/offline/"
done
sh lab/vm/30-run.sh "$APP_SHA"
~~~

U gostu otvoriti root konzolu i raditi u Bash-u. Ako je gost već menjan ili traži mrežu, stati. Uređaje birati po etiketi.

~~~bash
set -eu
umask 077
mkdir /mnt/deps /mnt/app
mount -o ro,nodev,nosuid,noexec LABEL=KLIPER_DEPS /mnt/deps
mount -o ro,nodev,nosuid,noexec LABEL=KLIPER_APP /mnt/app
for d in /mnt/deps /mnt/app; do (cd "$d"; sha256sum --quiet -c SHA256SUMS); done
cat /mnt/app/SOURCE_SHA
bash /mnt/app/lab/install/packages.sh
~~~

Očekuje se validan Ubuntu/PGDG potpis za svaki korišćeni indeks, manifest 243 paketa, 18 wheel-ova, tačan status gosta, 43 nadogradnje, 200 novih i nula uklanjanja. python3-gi je već u bazi. Ova simulacija ne izvršava maintainer skripte. Zabraniti druge izvore paketa. Na neuspeh sačuvati izlaz bez tajni, ostati na NO-GO.

## 3. Instalacija u gostu

~~~bash
bash /mnt/app/lab/install/packages.sh --install-dependencies
pg_lsclusters
bash /mnt/app/lab/install/application.sh --stage-only
cd /opt/kliper-lab
bash runtime.sh --prepare-empty-slot
bash database.sh --prepare-private-cluster
bash database.sh --prepare-private-cluster
~~~

Svaka instalaciona skripta pre bilo kakve izmene proverava `guest.sh` (pinovan SHA-256, root vlasništvo) i identitet gosta. Skripta se sama ponovo pokreće sa praznim okruženjem i ne veruje argumentima ili funkcijama pozivaoca. Pokretati je kao `bash putanja` ili direktno, nikad preko `source`, `sh`, stdin-a ili `bash -c`, iz konzole koja nema `BASH_ENV`. Svaki izlaz različit od 0 uz poruku `installer guard` znači da ništa nije urađeno: stati, ne menjati skripte. Pokretati ih iz celog medijuma, a ne kao pojedinačno prekopirane fajlove. application.sh kreira identitete iz `/mnt/app/slot/kliper.conf`.

Prvi korak postavlja create_main_cluster=false pre instalacije. pg_lsclusters mora biti prazan. Instalater odbija zauzete identitete i putanje, koristi sistemski Gio iz venv-a, pip bez indeksa sa hash proverama i kreira lokalne tajne samo jednom. Nikada ih ne kopirati u Git ili snimak ekrana. Pregledati slot/kliper.conf, grupe, tmpfiles, polkit pravilo za kl-broker i unit-e. Jedinice se ne omogućavaju za boot. Jedino DB skripta sme pokrenuti kliper-db. Posle prekida delimične instalacije vratiti overlay, ne popravljati nepoznatu bazu.

Runtime montira SquashFS ro,nosuid,nodev, proverava svih 531 stavku uključujući vlasnike, modove, linkove i hash sadržaja. systemd-analyze verify u privatnom mount namespace-u vidi stvarni ExecStart u /usr/local/bin samo tokom provere. Ručno proveriti odsustvo drop-in i automatskih zavisnosti. Mrežni plan pravi samo kl-gw01, kl-mtx i kl-reader, bez default rute, sa nft pre podizanja veza, bez prosleđivanja. Ne ponavljati runtime.sh preko aktivnih namespace-ova. Posle reboot-a prvo nova provera slotova i dozvola.

PostgreSQL 18.7 radi sa /var/lib/kl-pg, /run/kl-pg i portom 55432 samo na Unix socketu. Lokalni postgres koristi peer. Pet odvojenih SCRAM prijava imaju privatne DSN fajlove. kl_migrator prelazi na kl_owner, kl_api, kl_supervisor, kl_authority i kl_auditor dobijaju samo migracijama dozvoljene operacije. kl_config i kl_worker su NOLOGIN. Ponovljen poziv zahteva isti system identifier, OID, uloge, checksum migracija i ključ. Očekivati Dedicated cluster ready oba puta. Ne kopirati identifikatore u drugu bazu.

~~~bash
runuser -u postgres -- /usr/lib/postgresql/18/bin/psql -X -h /run/kl-pg -p 55432 kliper -c 'TABLE schema_migrations' -c 'SHOW listen_addresses' -c 'TABLE lifecycle.runtime'
for ns in kl-gw01 kl-reader kl-mtx; do
  ip -n "$ns" route
  ip netns exec "$ns" nft list ruleset
done
systemctl cat kliper-gw@01.service
systemctl list-dependencies --reverse kliper-gw@01.service
systemctl start kliper-api kliper-mtx kliper-authority kliper-broker kliper-supervisor
curl -fsS http://127.0.0.1:18081/health/live
curl -fsS http://127.0.0.1:18081/health/ready
~~~

Pre supervisora zahtevati 001–006, prazan runtime, praznu bazu operacija i bez TCP bind-a. API je kl-api na loopback-u sa LoadCredential i blokiranim D-Bus i broker socketima. API health potvrđuje proces i bazu, zasebno proveriti supervisor, polkit, MediaMTX i observer. Za 4 GiB koristiti Live umesto istovremenog curl reader-a. Uz raniji budžet 3520 MiB oduzeti reader 64 i dodati Live 320 MiB, preostaje 320 MiB procenjene margine. Proveriti stvarne pritiske na CPU i RAM pre nastavka.

Posle reboot-a gosta nijedan Kliper servis, mount ni namespace ne postoji. U root Bash konzoli ponoviti, svaku komandu tek posle uspeha prethodne:

~~~bash
cd /opt/kliper-lab \
  && bash runtime.sh --prepare-empty-slot \
  && bash database.sh --prepare-private-cluster \
  && systemctl start kliper-api kliper-mtx kliper-authority kliper-broker kliper-supervisor
~~~

## 4. Negativni testovi i prazan slot

~~~bash
C=http://127.0.0.1:18081/api/v1/channels
curl -fsS -K /etc/kliper-lab/manage.curl -H 'Content-Type: application/json' -d '{"slot":1,"name":"Lab 01","enabled":true,"mode":"listener","bind_host":"127.0.0.1","bind_port":12020,"allowed_cidrs":["127.0.0.1/32"]}' "$C"
systemctl show kliper-gw@01.service -p MainPID -p ActiveState -p Job -p ControlGroup
systemctl list-jobs
ip netns exec kl-gw01 ss -H -lun 'sport = :12020'
ss -lntup
~~~

Sačuvati odgovore, ID i ETag bez bearer-a. Zahtevati MainPID 0, inactive, bez job-a, odsutnu cgroup ili populated 0, bez UDP binda, bez lease-a, desired stopped i pouzdan stopped posle osveženja. U glavnom namespace-u nema 8888/8890. Bez tokena očekivati 401, monitor pri pisanju 403. Proveriti da kl-api ne može otvoriti broker ni system bus unutar unit-a, kl-gw01 ne može čitati supervisor.key, a neautorizovan reader ne dobija HLS. Pre aktivnog izvora 404 sam ne dokazuje ACL. Proveriti polkit odbijanje za slot 02 bez slanja StartUnit. Za proveru 501 koristiti samo simulirane testove ili Stop nad praznim slotom bez markera. Nikad ne izdavati probni Start.

Podrazumevano nema guest.json ni verified-artifact. Posle prihvatanja gateway provenance ili eksplicitnog pisanog izuzetka, GW-SRT-1, negativnih OS testova i posebnog odobrenja, administrator može pripremiti dva root:root 0644 JSON dokumenta u /etc/kliper-lab. Prvi zahteva lab=true, slot=1 i machine_id_sha256 nad sadržajem /etc/machine-id bez novog reda. Drugi zahteva approved=true, slot=1, unit_sha256 za renderovani kliper-gw@01.service, elf_sha256 za usr/local/bin/kliper-gateway, runtime_rootfs iz candidate.json i squashfs_sha256 iz odobrenog payload.sha256. Koristiti odobrene vrednosti van gosta, bez automatskog potpisivanja zatečenog sadržaja. Izmena bilo koje stavke mora odbiti proveru. Ovde se postupak završava pre Start-a.

## 5. Live posle odvojeno odobrenog Start-a

Samo uz aktivni slot 01 i važeću rezervaciju operater pokreće izvor pa proverava HLS i Live. Držati drugu konzolu za gašenje. Koristiti slobodan tty7, bochs DRM, snd-hda-intel, ALSA default i neutišan audio izlaz QEMU prozora.

~~~bash
ls -l /dev/dri /dev/snd
aplay -l
systemctl start kliper-source
systemctl start kliper-reader
systemctl start kliper-live
chvt 7
~~~

Reader mora završiti uspešno (prati preusmerenje MediaMTX-a i pada na 401 ili 404). Live čita http://10.63.2.1:8888/ch01/index.m3u8 samo u kl-reader, uz privatni MPV include preko LoadCredential. Potvrditi pokretnu sliku i ton od 880 Hz dok stream traje. Ako nema slike ili zvuka proveriti DRM master, VT, audio uređaj, grupe, kredencijale i HLS status. Ne davati root plejeru. Za prekid iz druge konzole izvršiti sledeće.

~~~bash
systemctl stop kliper-live kliper-source
chvt 1
~~~

Zatim autorizovani API Stop uz novi Idempotency-Key, sačekati succeeded i ponoviti proveru praznog slota, audita i lease-a. Ne uklanjati markere pre potvrđenog Stop-a.

## 6. Backup, restore, rollback i uninstall

Samo uz prazan slot i bez pending operacija. Zaustaviti pisce. Privatna kopija ostaje u gostu i nikada na isporučivom mediju.

~~~bash
systemctl stop kliper-api kliper-supervisor kliper-broker kliper-authority kliper-mtx
B=$(mktemp -d /root/kl-private.XXXXXXXX)
runuser -u postgres -- /usr/lib/postgresql/18/bin/pg_dump -Fc -h /run/kl-pg -p 55432 kliper > "$B/check.dump"
/usr/lib/postgresql/18/bin/pg_restore -l "$B/check.dump" >/dev/null
systemctl stop kliper-db
tar -C / -cpf "$B/cold.tar" var/lib/kl-pg etc/kliper-lab
(cd "$B"; sha256sum cold.tar check.dump > SHA256SUMS)
~~~

Za fizički restore na istoj verziji i istom gostu, uz sve servise zaustavljene, sačuvati novije stanje pod novim imenom. B postaviti na potvrđenu privatnu kopiju. Gube se noviji upisi u aktivnom stanju. Nikada ne pokretati supervisor iz neproverenog restore-a.

~~~bash
(cd "$B"; sha256sum -c SHA256SUMS)
mv /var/lib/kl-pg "$B/later-data"
mv /etc/kliper-lab "$B/later-config"
tar -C / --numeric-owner -xpf "$B/cold.tar"
for f in guest.json verified-artifact; do
  if test -f "/etc/kliper-lab/$f"; then mv "/etc/kliper-lab/$f" "$B/$f"; fi
done
bash /opt/kliper-lab/database.sh --prepare-private-cluster
~~~

Potvrditi checksum migracija, ACL, odsustvo aktivnih namera, ključ i readiness. Za potpun uninstall koristiti povratak na zamrznutu bazu. Posle poweroff i potvrde da QEMU ne radi, na hostu izvršiti sh lab/vm/40-rollback.sh pa python3 -I lab/vm/check_disk.py "$V/disk". Stari overlay sa podacima i tajnama ostaje privatan. Nema brisanja baze, snimaka ili tuđih resursa.
