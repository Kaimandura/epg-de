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
