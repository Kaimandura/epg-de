# Magenta/DE Master separate release transactions

The existing DE Master and DE Magenta URLs do not change. The Master keeps
its collected Magenta receiver identities (the public baseline contained 252
exact shared IDs). It now produces DE-MASTER and DE-SAMSUNG as
DE_MASTER_CORE, without exporting or validating the independent Magenta
product. Update independent Magenta EPG collects and builds only the Magenta
platform candidate set and publishes a separate MAGENTA bundle. Each uses
its own schedule, producer workflow, mandatory quality gates and artifact.

Pages is still serialized and atomic: a new scope can only overwrite its own
product files; retained bytes are authenticated against their original
immutable producer artifacts and checked against public URLs. Legacy DE_CORE
provenance is retained for Magenta until its first independent release.
The old DE_CORE manifest remains readable throughout the transition.

The exact overlap guard rejects removal of previously shared receiver IDs
from the Master, or removal of previously published Magenta IDs from Magenta.
Same receiver IDs must retain compatible channel identity; update timestamps
and programme records may naturally differ between publications.
The Master watchdog monitors only Master/Samsung. USA/CH provider publication
preserves both the Master and Magenta bytes by their respective origins.

For the migration PR, exact-head live test-only artifacts from both producers
are authenticated and roundtripped before merge. This migration proof
requires both producer paths to work once. Subsequent production updates are
independently triggered and do not wait for the other producer.

Rennsteig.TV and Top Serien HD are individually evaluated before sealing the independent Magenta bundle. Top Serien uses the verified exact Teleboy identity before falling back to still-adequate unmodified previously published records, authenticated by the public release manifest. Rennsteig.TV uses the public TLM logo. Each candidate gets a separate schedule and decoded-logo result; the complete product must still pass continuity, freshness and integrity checks. An unusable candidate is not silently removed; if no valid retained records exist, the current public file stays unchanged.
