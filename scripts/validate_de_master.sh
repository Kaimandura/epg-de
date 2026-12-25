#!/usr/bin/env bash
# Validate intermediate structure, then enforce unchanged LKG and freshness on actual final Master.
set -euo pipefail
stage=${1:?expected intermediate or final}
case "$stage" in
  intermediate) xml=build/validated-input-de/de.xml; gz=build/validated-input-de/de.xml.gz ;;
  final) mkdir -p build/final-master-validation; xml=build/final-master-validation/de.xml; gz=build/reconciled-de/de.xml.gz; gzip -dc "$gz" > "$xml" ;;
  *) echo "Unknown Master validation stage: $stage" >&2; exit 2 ;;
esac
args=(
  "$xml"
  --gzip "$gz"
  --min-channels 25
  --min-programmes 100
  --require-display-names
  --required-active-channel SkyCinemaBlockbuster.de@HD
  --required-display-name "SkyCinemaBlockbuster.de@HD=Sky Cinema Blockbuster HD"
  --required-active-channel SkyCinemaFeelgood.de@HD
  --required-display-name "SkyCinemaFeelgood.de@HD=Sky Cinema Feelgood HD"
  --required-active-channel SkyCinemaBlockbuster.de@Plus24HD
  --required-display-name "SkyCinemaBlockbuster.de@Plus24HD=Sky Cinema Blockbuster HD +24"
  --required-active-channel SkyCinemaFeelgood.de@Plus24HD
  --required-display-name "SkyCinemaFeelgood.de@Plus24HD=Sky Cinema Feelgood HD +24"
  --required-active-channel Silverline.de
  --required-contiguous-hours Silverline.de=24
  --required-active-channel SerienPlus.de@HD
  --required-active-channel SerienPlus.de@SD
  --required-active-channel OneTerra.de@SD
  --required-active-channel CrimeTime.de@SD
  --required-display-name "Silverline.de=Silverline"
  --required-display-name "SerienPlus.de@HD=SERIEN+ HD"
  --required-display-name "SerienPlus.de@SD=SERIEN+"
  --required-display-name "SerienPlus.de@SD=Serien Plus"
  --required-display-name "SerienPlus.de@SD=SerienPlus"
  --required-display-name "OneTerra.de@SD=One TERRA"
  --required-display-name "CrimeTime.de@SD=Crime Time"
)

if [[ "$stage" == final ]]; then
  # The previous real DE candidate had these receiver IDs. A zero-programme
  # source failure or identity merge must not silently erase any of them.
  for cid in \
    1FLTV.li@SD 3sat.de@HD DW.de@Arabic Filmgold.de@HD Naruto.us@Germany \
    ORFIII.at@HD RedBullTV.at@EUMENA SkySportBundesliga.de@SD SpiegelTV.de@HD \
    TOPSERIEN.de@HD TOPTRUECRIME.de@HD TerraMaterWILD.de@German \
    R9.at@SD XITEHits.nl@Germany; do
    args+=(--required-active-channel "$cid")
  done
  baseline=""
  if [[ -f epg/de.xml.gz ]]; then
    mkdir -p build/baseline
    python scripts/finalize_master_epg.py \
      --input epg/de.xml.gz \
      --output build/baseline/de.xml \
      --config config/master-cleanup.json \
      --report build/baseline/master-cleanup.csv \
      --skip-fallback
    baseline="build/baseline/de.xml"
  elif [[ -f epg/de.xml ]]; then
    mkdir -p build/baseline
    python scripts/finalize_master_epg.py \
      --input epg/de.xml \
      --output build/baseline/de.xml \
      --config config/master-cleanup.json \
      --report build/baseline/master-cleanup.csv \
      --skip-fallback
    baseline="build/baseline/de.xml"
  fi

  if [[ -n "$baseline" ]]; then
    python scripts/country_scope.py guide --scope DE --source "$baseline" --output "$baseline"
    args+=(
      --baseline "$baseline"
      --min-baseline-programme-ratio 0.60
      --min-baseline-active-channel-ratio 0.70
    )
  fi

fi
python scripts/validate_epg.py --skip-pre-validation-cleanup "${args[@]}"
python scripts/validate_channel_namespace.py \
  "$xml" \
  --forbid-id CrimeTime.us@SD

if [[ "$stage" == final ]]; then
  PYTHONPATH=scripts python - "$gz" <<'PY'
import json, sys
from datetime import datetime, timezone
from pathlib import Path
from audit_programme_freshness import audit_file
result=audit_file(Path(sys.argv[1]), datetime.now(timezone.utc), 4, require_silverline=True)
Path("build/final-master-validation/freshness.json").write_text(json.dumps(result, indent=2))
print("Final DE-MASTER current coverage:", result["fully_covered_channels"], "/", result["channels"])
if result["status"]!="passed":
    raise SystemExit("Final DE-MASTER current coverage failed")
PY
fi

