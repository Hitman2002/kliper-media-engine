# INFRA-0 — plan benchmark-a (nije izvršen)

Nijedan stres, load ili soak test nije pokrenut. Testovi ispod traže zasebno odobrenje, testne izvore, definisane granice resursa i proveru da ne utiču na postojeće servise. Rezultati se ne smeju predstavljati kao trenutni kapacitet.

## Preduslovi

- Staging Compose project i testni storage profil izolovani od postojećih produkcionih procesa; dostupnost UDP 11020–11029 potvrđena u trenutku testa i mrežni pristup posebno odobren.
- Bazna merenja CPU/RAM, disk i mreže, Triton GPU zauzeća i temperatura; alarm i pravilo prekida ako se postojeći servis pogorša.
- Sintetički ili odobreni testni signal, nikad privatni produkcioni snimci. Jedinstven session ID za svaki kanal. DVR budžet i retention aktivni.
- Potvrđeni backup/restore i vlasnik testa; bez promene RAID-a ili firewall-a u okviru benchmark-a.

## Sekvenca

| Korak | Opterećenje | Metrike i kriterijumi |
|---|---|---|
| 0 | Kratki 1-kanal SRT Caller/Listener smoke, sa i bez Stream ID-a. | Uspešna veza, identitet kanala, nema mešanja sesija; proveriti ID rejection kada adapter postoji. |
| 1 | 1, 3, 5, zatim 10 kanala × 8 Mb/s, 1 h, samo stream copy i DVR. | Nominalno 80 Mb/s ulaz i oko 36 GB/h deset snimaka; meriti stvarni disk write, gap/drop, poslednji segment, RTT/loss, CPU/RAM, iowait i NIC. |
| 2 | Isti ulazi + HLS preview i više izlaza. | Neuspeh sporog izlaza ne sme prekinuti DVR; meriti dodatni network egress i latenciju. |
| 3 | Kontrolisani GPU transcode 1080p50: jedan, potom dva posla ako korak 1–2 i Triton ostanu stabilni. | Real-time speed ≥1 po poslu, bez pada originalnog DVR-a; GPU enc/dec, VRAM, temperatura, power, postojeći Triton latency. |
| 4 | Oporavak: prekid API-ja/MediaMTX-a, SRT reconnect, disk-low simulacija na izolovanom testnom profilu, nedostupna arhiva. | Bez duple sesije/procesa, evidentiran gap, segment izolacija, predvidiv retry i rollback. |

Prekinuti test pri degradaciji postojećih servisa, rastu disk latencije/temperatura iznad dogovorenih pragova, gubitku segmenata ili padu slobodnog prostora prema staging politici. Pragove treba numerički usaglasiti sa vlasnikom servera pre izvršenja; trenutni dokument ih ne izmišlja.

## Kapacitet i ograničenja planiranja

Trenutni fizički link je 1 Gb/s, a ne 2,5 Gb/s. Nominalnih 80 Mb/s ulaza ne uključuje više izlaza, TCP/UDP overhead, postojeći promet ni bitrate skokove. Na RAID1 korenu je oko 714 GiB slobodno; staging početni DVR budžet od 100 GiB bi pokrio tek oko 2,8 h pri nominalnih 10 × 8 Mb/s bez overhead-a. Storage Box ima oko 784 GiB prikazano slobodno, ali kvota, performanse i restore nisu potvrđeni. GPU već služi Triton-u. Nijedan od ovih podataka sam po sebi ne potvrđuje kapacitet za 10 kanala.

Izveštaj o budućem testu mora sadržati tačan Git SHA, image digest-e, vremenski period, konfiguraciju, bitrate/codec, izlaze, baseline, rezultate po koraku, prekide, uticaj na postojeće servise i rollback rezultat.
