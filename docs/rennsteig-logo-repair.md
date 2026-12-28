# Rennsteig.TV isolated repair

Incident: Germany core producer run [52274023723](https://github.com/Kaimandura/epg-de/actions/runs/52274023723), job 161657709587, step 36. Programme freshness passed for DE Master (843 / 843), Magenta (252 / 252) and Samsung (455 / 455). The complete live logo audit failed for one HTTP 500 response from the old Rennsteig.TV PNG.

Use the identity-specific override for `RennsteigTV.de@SD`. The [Thuringian media authority sender profile](https://www.tlm.de/radio-tv-internet/frequenzkarte/rennsteig-tv) links the exact JPEG and identifies the MagentaTV service. The new link is not a generic replacement. It is the same verified candidate previously staged in PR #56.

The channel-level workflow tests only the replacement logo and proves that both Master and Magenta enrichment preserve every other channel and all programme XML records. It can be run separately following a logo incident. It does not publish an EPG, remove a receiver identity, disable any complete product gate, or certify another product. A failed isolated repair must not be reported as a successful release. Publication still requires all existing applicable integrity, freshness, logo and review checks; the ongoing independent product publication migration stays separate.

No programme or published EPG files are edited by this change.
