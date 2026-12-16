# Vlasnikovo odobrenje i prihvatanje laboratorijskih rizika · 16.12.2026.

Zapis odluke vlasnika projekta iz zadatka Phase 1B.2.6. Zapisao izvršilac, ne nezavisni recenzent.

Odobreno:

- Git integracija PR #10 (prihvaćeni SHA `4d3bfe426d5aebdaf9cf7febb4acec8fdae371fd`).
- Instalacija Media Engine servisa u izolovanom VM-u `kliper-lab-01`, kontrolni servisi bez gateway Start-a i negativne OS provere.
- Prihvatanje Gateway provenance rizika isključivo za postojeći verifikovani artefakt u izolovanom jednokanalnom lab-u.
- Prihvatanje GW-SRT-1 rizika isključivo za izolovani jednokanalni laboratorijski test.

Vlasnik je naveo da razume: reproducibilne gradnje nisu potpun dokaz porekla i uzrok ranijeg pojedinačnog SRT neuspeha nije potvrđen. Prihvatanje ne važi za produkciju, višekanalni pilot ili radni server.

**Nije odobreno:** prvi stvarni gateway Start.

Dodatne odluke istog dana:

- Pri pokretanju VM-a dozvoljeni su lokalni QMP Unix socket i serijski port u privatnom direktorijumu (odstupanje od „bez monitora" u vodiču). Bez mrežne kartice i host share-a.
- Posle pada CI-ja na merge commitu odobreno je ponovno pokretanje i nastavak instalacije.
