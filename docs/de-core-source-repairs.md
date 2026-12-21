# DE core source fixes

- `tv.blue.ch`: upstream parser `sites/tv.blue.ch/tv.blue.ch.config.js` explicitly discards Sendepause. On 19 Dec 2026 the actual provider schedule for MySports 2 D, ID 1544, contained the explicitly titled off-air period 17:00–18:40 UTC (followed by a broadcast starting 18:40 UTC). Source: https://services.sg101.prd.sctv.ch/catalog/tv/channels/list/(ids=1544;start=202612190000;end=202612200000;level=normal) . Local patch retains the real provider title/start/stop; no gap filling or generated programme.
- `i.mjh.nz`: upstream `sites/i.mjh.nz/i.mjh.nz.config.js` and `i.mjh.nz_pluto.channels.xml` establish provider namespace `PlutoTV/<region>#<id>`. Scope partition now routes those exact source rows separately, alongside pluto.tv, without removing independent native/Samsung/Plex alternatives. Core scope exclusions are not full-DE certification.
- Logo exact IDs: `SerienPlus.de@SD` reuses existing same-station HD logo mapping; tested HTTP 200, image/png, 512×133 full PNG decoding. `MagentaTV.de@SkySportPremierLeague` uses German Sky Sport Premier League logo repository asset, tested HTTP 200, image/png, 512×97 full PNG decoding. Candidate remains subject to final live logo audit.

## Zwei Music Television (2026-12-20)

- Live run `50624019494`: `ZweiMusicTelevision.de@SD` was the sole failing ID in both DE-MASTER and Magenta. Coverage evidence artifact `17366615514`, source/coverage artifact `17366400498`. At 12:40:45 UTC the Blue source was future-only until 12:45 UTC; the existing Magenta candidates had adequate schedules but were rejected as unreviewed automatic name matches.
- Upstream iptv-org/epg `sites/www.magenta.tv/www.magenta.tv.channels.xml` blob `192f7679e4ee3d023148390daecfd56a5aea74d4` lists exact provider schedule ID `389265960194`, display name `ZWEI MUSIC TELEVISION`, no assigned XMLTV ID. Blue lists the same named station as ID 1791, published XMLTV ID `ZweiMusicTelevision.de@SD`.
- Direct provider station feed returned HTTP 200: `https://feed.entertainment.tv.theplatform.eu/f/mdeprod/mdeprod-channel-stations-main?byId=389265960194&lang=short-de`. Station object `340046376443` is named ZWEI MUSIC TELEVISION; schedule entry is ZWEI MUSIC TELEVISION HD - Main. Station response SHA-256 `0147c1a9a5aa7fb1b501447ed5b6b7084d2840d8e0445fd7912105b8880abcf8`.
- Direct provider schedule feed `https://feed.entertainment.tv.theplatform.eu/f/mdeprod/mdeprod-all-channel-schedules`, byId 389265960194, existing provider location and UTC windows for 20 and 21 December, returned HTTP 200 both days. Response SHA-256 `f06e8b0f9dda876c11d5742282c367c177c672ac0606ebf46572a79d1cc6e337` and `ce6437e5fc635a65b41c4ce29235982a086280728e5a2759ad39d2b4fb93e016`. 23 exact title/start/stop matches (8 distinct titles) against the original Blue candidate, confirming schedule equivalence rather than name-only association. Genuine programme Genius 11:00–12:45 UTC covers the reported gap. Continuous 35.5 hours from verification at 12:59:42 UTC until 22 December 00:30 UTC.
- Add only this reviewed exact Magenta source in channel-overrides.json (provider ID and expected source name); preserve Blue and unreviewed sources under normal validation. No timestamp extension, placeholder programme, ID deletion, or change to quality gates. The complete candidate and production logo/freshness checks must still pass.

## 20 December: five exact foreign variants independent; German Eurosport 2 retained

Run 50636132969, freshness artifact 17371282115 (SHA-256
e3df8ec8e773696f6fc28422dca7bb5fda71a49f3f172398af900ed6d6e0108c):
837/843 DE-MASTER current at 14:43:39 UTC; both Magenta (248/248) and
Samsung (458/458) current. User explicitly approved detachment of only
ArcadiaTV.li@SD, ThePetCollective.us@US, Trailers.es@FR, UHD1.lu@SD and
XITEHits.nl@UK, in addition to the prior eleven exact IDs and Swiss country
scope. Preserve their original XMLTV records in reconciliation evidence and
retain other regional variants/products; never infer country exclusions from
names. Eurosport2.fr@Germany is deliberately not detached while its verified
German source works.

Actual public iptv-org registry:
- sites/epgshare01.online/epgshare01.online_DE1.channels.xml:
  site_id DE1#Eurosport.2.de, lang de, name Eurosport 2, empty upstream XMLTV ID.
- sites/tv.blue.ch/tv.blue.ch.channels.xml: site_id 170, lang de,
  Eurosport2.fr@Germany, name Eurosport 2 D (France and Italy have distinct
  IDs 171 and 172).
- Prior coverage.csv (artifact 17371605377) already found an adequate DE1
  schedule but correctly rejected an unverified auto-name match.

Direct HTTPS download https://epgshare01.online/epgshare01/epg_ripper_DE1.xml.gz
on 20 December 2026, SHA-256
ee34f754410bdd67a2bce13ce000514144f5b6751eb49666ce2aac82c3482bbc:
exact XMLTV channel Eurosport.2.de with display name Eurosport 2 and 65
programmes. Compared to the actual 122-programme German Blue snapshot from
artifact 17371605377, 51 identical UTC start/stop intervals and consistent
German event categories (e.g. Skispringen, Rodeln, Snowboard, Ski Freestyle,
Ski Alpin, Scottish Open, Mountainbike, Nordische Kombination). EPGShare
titles are shorter; no claim of byte-identical titles. The real 14:00–14:45
UTC Skispringen programme covers the gap at 14:43:39. The project's actual
assess_schedule validator reports adequate=True, valid=True, zero gaps,
duplicates, invalid intervals and overlaps; contiguous through 23 December
04:00 UTC, over 60 hours at the time checked. Explicit manual source override
requires exact upstream name and ID; the authentic Blue fallback remains.
No manufactured schedules, no time extension, no relaxed identity gate.
If a later live run cannot keep this feed valid, user granted conditional
temporary detachment of just this exact Germany-feed ID; reintroduce only
after independent validation. No further IDs were authorized on 20 December.


## 21 December: three additional exact DE-MASTER detachments

User explicitly authorized only `ClubbingTV.us@Germany`, `Eurochannel.uk@SD`
and `NovyyMir.ru@SD` after the latest DE_CORE candidate (run 50762229851,
artifact 17422594163) reported 849/852 Master channels with continuous required
freshness; Magenta 255/255 and Samsung 458/458 passed programme freshness.
The first and third had no future programme at the check; Eurochannel started
again at 09:30 UTC, after the 09:07 UTC check. Preserve all original channel
and programme records in detached-master/records.xml.gz and its hashed report.
No other ID or provider is detached; no transfer to a different region based
only on the suffix. The three IDs were present solely in the publicly served
DE-MASTER snapshot checked on 21 December. A new complete fresh candidate,
logo and provenance audit is required for public release.
