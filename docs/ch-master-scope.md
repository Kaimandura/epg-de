# Independent Swiss XMLTV product

User-authorized 20 December 2026. The completed DE candidate run 50628485791
contained 205 Swiss-coded Master IDs (63 native and 142 regional Samsung IDs).
The eight new gaps were all native Swiss channels using tv.blue.ch. Source
inventory: artifact 17367454481; reconciliation mapping: artifact 17368097848.
The eight IDs were MySportsOne.ch@SD, PulsAcht.ch@SD, RegioTVplus.ch@SD,
SchaffhauserFernsehen.ch@SD, TeleBielingue.ch@SD, TeleZuri.ch@SD,
Telebasel.ch@SD and Televista.ch@SD.

Country ownership is based on explicit .ch native IDs and known platform .ch.
namespaces, not language, display-name heuristics or the provider's domain.
Separate Samsung/Magenta products keep their own IDs. The previously approved
German Deluxe Dance canonical ID remains in DE; the Swiss Samsung alias remains
in the standalone provider. All Swiss Master candidate rows and surviving
source XMLTV records are preserved in independently named CI evidence. The 205
previously published-in-candidate identities form a strict CH migration gate,
not a blanket permission to discard other identities.

CH has a separate producer, source inventory, reconciliation and 4-hour
per-channel freshness gate, including every migrated ID, strict structure,
real programme intervals, and logo metadata. The baseline uses the immutable
previous main snapshot be2d64e6b7672e011edf4b46850614bc7601bb9d. The main producer
is scheduled every eight hours and triggered on relevant main source changes.
CH has its own immutable artifact and independent Pages update, targeting
CH-MASTER.xml.gz. Pages stages only the selected product scope, revalidates
freshness after strict live image decoding, and preserves every other public
product byte-for-byte with trusted artifact provenance. CH failure before
first CH publication does not block DE_CORE. First CH publication requires an already published independent DE_CORE,
which was successfully released on 20 December 2026. A fresh DE run is not
required for CH publication; the public DE_CORE files must match the trusted
retained producer artifact byte-for-byte. Legacy DE/USA Pages
staging preserves existing CH bytes where present. No test-only artifact may
be deployed, no synthetic programme fillers, no weakened DE gates.

The first CH live run 50636133185 failed applying the unrelated German CrimeTime.us@SD remap to a CH-only collection. The new country-specific remap selector ignores only rules with neither source nor target in CH; every CH-involving rule remains mandatory. The default DE remap behavior is unchanged.
