# RTL FAST: independent admission of four further channels

Public XMLTV: https://free-epg.de/api/epg/de.xml.gz (documented at
https://www.free-epg.de/docs/api). Only exact source identities are accepted:

- rtlcomedy.de -> RTLComedy.de
- rtlshine.de -> RTLShine.de
- rtlhausgarten.de -> RTLHausGarten.de
- alleswaszähltclassics.de -> AlleswaszaehltClassics.de

The importer uses literal provider title and start/stop values only; no
synthetic or extrapolated events, or alternate station labels. Each station
must have 24 continuous future hours, no overlap, duplicate or invalid time,
and a verified original Waipu logo. The other station IDs and all unrelated
Master records remain untouched. Unavailable candidates are excluded only
from the staging guide. The existing public guide is never changed by the
isolated test workflow, which performs no publication. Standard production
publication and its existing mandatory release gates remain in force.

Initial direct XMLTV audit 2026-12-27 found 126/108/56/126 real timed events
respectively and all four qualified at 19:10 UTC. An independently supplied
EPG.PW Germany feed had none of these exact stations (250 channel records at
the time of inspection). TVGid public search index corroborated selected exact
titles/times, but is not used as an automated source because direct access
returned HTTP 403. The FreeEPG feed has a short forecast horizon; run the
admission check again at every production refresh.

## Open-EPG independent fallback (Germany)

The Germany country guide at https://www.open-epg.com/files/germany.xml.gz
provides a second identity-verified source:

| Open-EPG source ID | Existing DE-Master ID |
| --- | --- |
| RTLComedy.de | RTLComedy.de |
| RTLShine.de | RTLShine.de |
| RTLHausundGarten.de | RTLHausGarten.de |
| AlleswaszaehltClassics.de | AlleswaszaehltClassics.de |

A live read-only audit on 2026-12-28 at approximately 09:25 UTC verified
131, 110, 61 and 130 actual programme records respectively, all with over
46 hours of contiguous future coverage, zero gaps and overlaps, and all four
original logos passing the existing logo gate. These are point-in-time results,
not a substitute for the live release checks. No downloaded schedule or fixture
is committed to this repository.

The provider requests a single fetch daily (around 20:00 CET, corresponding
local time in Germany) with a 20-download daily limit per file. Supply one
centrally maintained local gzip cache, not independent downloads per workflow,
channel or retry. For a private, read-only validation of a downloaded file:

```sh
python scripts/refresh_free_rtlplus.py --audit-open-epg /path/to/germany.xml.gz
````

This mode prints counts, provenance and quality results without publishing XMLTV.
For public distribution, first establish permission to redistribute the provider's
data, then configure the approved shared cache for the production and exact-head
validation jobs with `OPEN_EPG_DE_CACHE` and
`OPEN_EPG_REDISTRIBUTION_APPROVED=1`. No public-cache fetch or redistribution
is enabled by default. Keep the cache outside source control and use an atomic
replacement after successful download and parse; schedule the fetch centrally
once daily. The cache's actual XMLTV time coverage, identity and logo determine
admission, not its file modification time.

FreeEPG remains the primary source. The fallback is parsed at most once per
refresh and used only when an individual primary source fails validation.
No partial schedules are combined. Every candidate must independently satisfy
all existing gates, including the 24-hour continuous coverage and original-logo
requirements. A failed or corrupt fallback preserves the last published record
when present and defers only the affected new identity. No release criteria have
been relaxed and no previously published non-target records are rewritten.

