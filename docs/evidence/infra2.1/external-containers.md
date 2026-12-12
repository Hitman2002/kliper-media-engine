# Redigovano poređenje drugih kontejnera

Poređenje je urađeno pre i posle poslednjeg Kliper network/config retesta 2026-12-12. Imena i ID-ovi drugih projekata nisu sačuvani. `E01`–`E26` su stabilni pseudonimi samo u ovoj tabeli. `StartedAt` je UTC.

| ID | Running pre/posle | StartedAt pre/posle | RestartCount pre/posle |
| --- | --- | --- | --- |
| E01 | true/true | 2026-12-12T21:25:39.28245765Z/2026-12-12T21:25:39.28245765Z | 0/0 |
| E02 | true/true | 2026-12-12T14:07:26.434525126Z/2026-12-12T14:07:26.434525126Z | 0/0 |
| E03 | true/true | 2026-12-11T17:38:15.926273979Z/2026-12-11T17:38:15.926273979Z | 0/0 |
| E04 | false/false | 2026-12-11T16:13:31.31592009Z/2026-12-11T16:13:31.31592009Z | 0/0 |
| E05 | false/false | 2026-12-11T16:13:30.674232434Z/2026-12-11T16:13:30.674232434Z | 0/0 |
| E06 | false/false | 2026-12-11T16:13:30.074593046Z/2026-12-11T16:13:30.074593046Z | 0/0 |
| E07 | true/true | 2026-12-12T16:50:37.904223862Z/2026-12-12T16:50:37.904223862Z | 0/0 |
| E08 | true/true | 2026-12-12T16:43:27.614555678Z/2026-12-12T16:43:27.614555678Z | 0/0 |
| E09 | true/true | 2026-12-12T16:52:47.24177447Z/2026-12-12T16:52:47.24177447Z | 0/0 |
| E10 | false/false | 2026-12-11T16:59:58.227148737Z/2026-12-11T16:59:58.227148737Z | 0/0 |
| E11 | true/true | 2026-12-10T16:31:06.74758192Z/2026-12-10T16:31:06.74758192Z | 0/0 |
| E12 | false/false | 2026-12-10T17:42:23.942039959Z/2026-12-10T17:42:23.942039959Z | 0/0 |
| E13 | true/true | 2026-11-28T12:50:59.162682808Z/2026-11-28T12:50:59.162682808Z | 0/0 |
| E14 | true/true | 2026-11-28T12:50:59.16290544Z/2026-11-28T12:50:59.16290544Z | 0/0 |
| E15 | true/true | 2026-11-26T23:30:31.718520398Z/2026-11-26T23:30:31.718520398Z | 0/0 |
| E16 | true/true | 2026-11-15T20:37:55.171793388Z/2026-11-15T20:37:55.171793388Z | 0/0 |
| E17 | true/true | 2026-11-15T08:51:54.887215554Z/2026-11-15T08:51:54.887215554Z | 0/0 |
| E18 | false/false | 2026-11-11T16:49:57.582408965Z/2026-11-11T16:49:57.582408965Z | 0/0 |
| E19 | false/false | 2026-11-11T16:41:17.091788629Z/2026-11-11T16:41:17.091788629Z | 0/0 |
| E20 | false/false | 2026-11-11T16:01:21.914666618Z/2026-11-11T16:01:21.914666618Z | 0/0 |
| E21 | false/false | 2026-11-11T16:01:21.914929059Z/2026-11-11T16:01:21.914929059Z | 0/0 |
| E22 | false/false | 2026-11-11T15:03:26.634756488Z/2026-11-11T15:03:26.634756488Z | 0/0 |
| E23 | false/false | 2026-11-11T15:03:26.633785758Z/2026-11-11T15:03:26.633785758Z | 0/0 |
| E24 | true/true | 2026-11-11T16:52:01.323974007Z/2026-11-11T16:52:01.323974007Z | 0/0 |
| E25 | true/true | 2026-10-30T01:42:00.770415345Z/2026-10-30T01:42:00.770415345Z | 0/0 |
| E26 | true/true | 2026-10-27T13:29:24.432821105Z/2026-10-27T13:29:24.432821105Z | 0/0 |

Rezultat: 26/26 početno zabeleženih ne-Kliper kontejnera je prisutno, 15/15 aktivnih je ostalo aktivno; nijedan njihov `StartedAt` ili `RestartCount` se nije promenio ni posle poslednjeg Kliper DB recreate testa. Najnoviji `StartedAt` među tih 26 je pre 22:00 UTC, pre početka INFRA-2.1 server testova. Dva **nova** kontejnera drugih projekata pojavila su se nezavisno tokom završnog prozora; konačni broj je 28 ne-Kliper kontejnera, od kojih 17 aktivnih. Nisu menjani ili zaustavljani. Prvi read-only inventar u ovom zadatku zabeležio je 26 ne-Kliper kontejnera, ali detaljna početna tabela nije sačuvana nakon promene tool sesije; zato puni per-container pre/post dokaz za raniji deo zadatka nije dostupan.
