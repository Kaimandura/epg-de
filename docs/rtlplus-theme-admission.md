# RTL thematic admission in DE-MASTER (2026-12-27)

No new receiver URL. The existing core producer already calls the exact-provider
refresh, which now considers only three exact RTL thematic SD identities:
ShoppingQueen.de@SD, BauersuchtFrau.de@SD, hundkatzemaus.de@SD. These are canonical
German SD IDs from iptv-org/database; the public Magenta source catalogue,
actual station GUID/ID and daily XMLTV timestamps are checked independently.
The channel logos are linked from the official waipu.tv channel list. They are
kept in an isolated candidate config, not the global override gate, so an
unadmitted logo cannot block ongoing releases.

The onboarding stage is optional per new channel: do not pass an unverified
candidate to the DE master gate. Only 24h uninterrupted genuine data, no
conflicts/duplicates/overlaps, and a decodable logo admit a candidate. The
existing master continues on its normal schedule. No old channel is silently
removed: if a candidate has previously been published, its real last-published
records are retained on refresh failure and it is subject to the existing
release checks. If the public snapshot is unavailable during source failure,
publication safety cannot be established; fail closed rather than silently
remove an already admitted station.

Observed 2026-12-27: official RTL+ public TV program has one partial day of
server-rendered listings; its multi-day endpoint rejected unauthenticated
requests. No authenticated access was attempted. Magenta supplied 82, 44 and 64
unique timed records across three consecutive UTC days, respectively. Waipu
channel logos had HTTP 200 and decoded SVG; waipu programming was not verified.
No schedule from a similarly named but unverified different feed is substituted.
Other FAST and event stations remain pending public, exact, sufficient schedules.

Targeted test: `PYTHONPATH=scripts python -m unittest discover -s tests -p test_rtlplus_themes.py -v`.
The standalone importer can test just the new stations atop a copy of the
published master; unrelated XML elements remain identical. This is not a new
public release and does not override the existing production publication policy.
