# INFRA-2.1 — bezbedan staging rollback

Aktivan je samo Compose project `kliper-engine-staging`, fajl `/srv/kliper-engine-staging/source/compose.smoke.yaml`. Rollback znači ciljano zaustavljanje naših servisa uz očuvan DB volume i secret fajlove. Povratak na INFRA-2 konfiguraciju nije automatski rollback: ona je imala anoniman MediaMTX publish i host SRT mapu.

```bash
bash /srv/kliper-engine-staging/source/kliper-ctl.sh ps
bash /srv/kliper-engine-staging/source/check-space.sh
bash /srv/kliper-engine-staging/source/kliper-rollback.sh
docker ps -a --filter label=com.docker.compose.project=kliper-engine-staging
docker volume inspect kliper-engine-staging_db_data
```

`kliper-rollback.sh` prihvata **nula argumenata** i poziva `kliper-ctl.sh down` sa fiksnim project name-om i apsolutnom Compose putanjom. `down` je bez `-v`, bez `--remove-orphans` i bez globalnog prune-a. Skripta prvo proverava oznake i imena projektnih kontejnera, mreža i volumena. Ako ih ne prepozna, staje. DB volume, `/srv/kliper-engine-staging/db`, tajne, izvorni fajlovi i `DEPLOYED_SHA` ostaju sačuvani.

Po zaustavljanju proveriti da su portovi oslobođeni, da DB volume postoji i da se nijedan drugi kontejner nije promenio. Ne brisati image-e, volume-e, mreže drugih projekata ili podatke. Eventualno uklanjanje samo naših neupotrebljenih image digest-a zahteva zasebnu proveru da ih ne koristi nijedan kontejner; nije automatizovano. Nema DVR loop image-a ni mount-a za uklanjanje.

Za ponovni start prvo proveriti `/srv/kliper-engine-staging/source/DEPLOYED_SHA`, SHA-256 operativnih fajlova, runtime auth config, host prostor i konfliktnost portova. Zatim koristiti samo `bash /srv/kliper-engine-staging/source/kliper-ctl.sh up`. `restart: "no"` znači da se servisi nakon reboot-a ne podižu sami. PostgreSQL verziju ili data format ne menjati bez posebnog plana migracije, backup-a i restore testa.

Wrapper štiti od greške operatera, ali **nije potpuna sigurnosna granica dok se koristi root pristup**. Budući deploy nalog treba da bude bez Docker grupe i bez opšteg sudo pristupa; zasebno odobren sudoers entry sme da dozvoli samo root-owned wrapper sa kontrolisanim `secure_path` i bez izmenljivih argumenata. U INFRA-2.1 nisu menjani sistemski korisnici, sudoers ni globalne dozvole.
