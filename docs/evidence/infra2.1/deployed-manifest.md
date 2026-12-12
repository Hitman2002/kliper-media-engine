# INFRA-2.1 deploy manifest

Server `source/DEPLOYED_SHA`: `88dd317007f002528475c7227e28fe8fb9f92ad1` (source commit pre evidencione dokumentacije). Vrednost je pročitana sa servera posle upisa. SHA-256 lokalnih fajlova, Git blobova tog commita i server `source/` kopija je upoređen; svih 13 parova se poklapa.

| Fajl u `staging/` | SHA-256 deployovane kopije |
| --- | --- |
| `compose.smoke.yaml` | `f480047ea6e6210ff986f4b703024362596396120e648dad0304b65995e49835` |
| `mediamtx.yml` | `53277a2b141fe66d09a836d06ce9c83ea5cd51014872cdb9be8d816f2de8937b` |
| `kliper-ctl.sh` | `c950d14604f81c3b477bccdc9dc60d10daf6e621d6d262bab9aeb0621e7229d2` |
| `kliper-rollback.sh` | `efb0c2539ad59abb41eb88e80c07159d405a31a3cafc4823b8a8f4fa8baf4095` |
| `check-space.sh` | `7195206b42fb10ebaca1660e5e6f84360009380023f05947c5c1dc738bbe757e` |
| `render-mediamtx-auth.py` | `99ff50b2763accbb1fe01649bc996cf70a82fecd4f6543cd6dbd4fe3009aa183` |
| `smoke-media.sh` | `6da4092202bdd237d5d06a41c189fad499295f41f5c812076085accbe8dd3320` |
| `smoke-host-srt.sh` | `097ae49ed5293a3ce5cbe5cdee6f7d7d592ff4e63dbcf38f3186e42a3727139a` |
| `smoke-db-recreate.sh` | `c66dabaae06dd5c44b855610e9ad961488a4d812f245e2c9dced851ee30c108b` |
| `Dockerfile.srt-auth-sender` | `3493f8fef6464c32178d1b087f91efc23c2542f33c74cace0ffe3fcb04bb68e9` |
| `srt-auth-sender.c` | `67378dbccadbef2eafdef2d405187c770c75ab09d15faf71cf38a99f7afc5aaf` |
| `smoke-preflight.sh` | `aa3cb185dc617d690826269f8def6cc1bfd5eedd7344c39bfc612f21d39be14d` |
| `prepare-smoke-host.sh` | `eb8284ab2f5a40e8dd2551b6cb546233af1b48be323f7ee26d9971ca7545cf62` |

Server `source/mediamtx.auth.template.yml` ima isti hash kao `staging/mediamtx.yml`. Aktivni `/srv/kliper-engine-staging/config/mediamtx.yml` se generiše iz šablona i nasumičnih secret fajlova van Git-a; njegov sadržaj/hash nije commitovan. MediaMTX kontejner montira baš taj runtime fajl. Probe image `kliper-srt-auth-probe:infra21` ima lokalni image ID `sha256:2dec9527ddd782450708edd9824cd5767daa905585089cf2770029a1cf71eb57`; baza je digest-pinovani FFmpeg image, a direktni build paketi su verzionisani. Transitivni Alpine paketi nisu zaključani snapshot repozitorijumom, pa ponovna izgradnja image-a nije bitno-po-bit reproduktivna.
