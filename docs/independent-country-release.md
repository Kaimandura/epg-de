# Independent EPG release transactions

The scoped Pages stager selects a successful same-repository main producer
only for the requested scope (DE_CORE, USA, DE_PROVIDER or CH). Other published
products are retrieved from their authenticated immutable producer artifacts
and compared byte-for-byte to the currently published files. Each transaction
validates only the selected country, checks fresh selected products and live
logos, refuses source rollback and concurrent changes, and retains the other
published products. All publishing workflows share the Pages concurrency lock.
A failure in USA must not run a new DE producer or replace DE bytes.

DE_PROVIDER updates the legacy German Pluto/Amazon provider products but
cannot overwrite the independently published DE_CORE. On USA publication,
the previously published DE_CORE, Pluto/Amazon and CH stay byte-identical.
The strict USA logo gate is not bypassed.

The RTL delta regression mode is allowed only for a trusted same-repository
change with explicitly enumerated paths and RTL importer changes. It validates
all seven exact live schedules and logos, authenticates the existing public
DE-MASTER using the release manifest, proves every unrelated XMLTV record
unchanged, and roundtrips the candidate artifact. This is a test-only proof,
not authorization to deploy from a PR. The ordinary main DE_CORE producer
and scoped Pages deployment still apply all production validation.
Unknown paths fall back to global regression; no required GitHub gate is disabled.
