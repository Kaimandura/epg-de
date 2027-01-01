"""Read-only XMLTV release gate shared by producers and Pages.

Identity evidence is explicit aliases, identical IDs, or matching names AND
matching timed titles. A name alone is never permission to discard a schedule.
"""
from __future__ import annotations

import gzip
import csv
import hashlib
import html
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from country_scope import is_swiss_id

FILES = {
    "CH": {"CH-MASTER.xml.gz": "ch.xml.gz"},
    "DE": {"DE-MASTER.xml.gz": "de.xml.gz", "DE-MAGENTA.xml.gz": "magenta.xml.gz",
           "DE-SAMSUNG.xml.gz": "samsung.xml.gz", "DE-PLUTO.xml.gz": "pluto.xml.gz",
           "DE-AMAZON.xml.gz": "amazon.xml.gz"},
    "USA": {"USA-MASTER.xml.gz": "usa.xml.gz", "USA-LOCAL.xml.gz": "usa-local.xml.gz",
            "USA-FAST.xml.gz": "usa-fast.xml.gz", "USA-SPORTS.xml.gz": "usa-sports.xml.gz"},
}
# Separate scope only: full DE continues requiring Pluto.
RELEASE_SCOPES = {**FILES, "DE_CORE": {
    name: stem for name, stem in FILES["DE"].items()
    if name not in {"DE-PLUTO.xml.gz", "DE-AMAZON.xml.gz"}
}, "DE_MASTER_CORE": {name: stem for name, stem in FILES["DE"].items() if name in {"DE-MASTER.xml.gz", "DE-SAMSUNG.xml.gz"}}}

# Every public address has one independently authenticated producer scope.
PRODUCT_SCOPES = {
    "DE_MASTER": {"DE-MASTER.xml.gz": "de.xml.gz"},
    "DE_SAMSUNG": {"DE-SAMSUNG.xml.gz": "samsung.xml.gz"},
    "DE_PLUTO": {"DE-PLUTO.xml.gz": "pluto.xml.gz"},
    "DE_AMAZON": {"DE-AMAZON.xml.gz": "amazon.xml.gz"},
    "MAGENTA": {"DE-MAGENTA.xml.gz": "magenta.xml.gz"},
    "USA_MASTER": {"USA-MASTER.xml.gz": "usa.xml.gz"},
    "USA_FAST": {"USA-FAST.xml.gz": "usa-fast.xml.gz"},
    "USA_LOCAL": {"USA-LOCAL.xml.gz": "usa-local.xml.gz"},
    "USA_SPORTS": {"USA-SPORTS.xml.gz": "usa-sports.xml.gz"},
    "CH": {"CH-MASTER.xml.gz": "ch.xml.gz"},
}
RELEASE_SCOPES.update(PRODUCT_SCOPES)

OPTIONAL_FILES = {'DE-AMAZON.xml.gz'}

# Explicit user-approved DE-MASTER scope:
# 9 IDs from run 50606782237 (artifact 17359232359), plus MinecrafTV US
# and MovieSphere FR from run 50619316034 (artifact 17363534625).
# Plus five exact non-DE regional IDs from run 50636132969
# (artifact 17371282115); Eurosport 2 Germany is repaired, not excluded.
# 21 Dec 2026: user approved three exact IDs from run 50762229851,
# live-de-freshness artifact 17422594163. Preserve independent source records.
# This is not a dynamic exclusion of failing channels. Other regional
# IDs and products remain independent.
DETACHED_MASTER_IDS = frozenset({
    "CartoonNetworkCEE.uk@Romania",
    "Eurosport1.fr@Romania",
    "Eurosport2.fr@Romania",
    "GloryKickboxing.us@UK",
    "INPLUS.nl@SD",
    "MinecrafTV.us@US",
    "MovieSphere.us@AU",
    "MovieSphere.us@ES",
    "MovieSphere.us@FR",
    "RedBullTV.at@US",
    "RiffTrax.us@US",
    "ArcadiaTV.li@SD",
    "ThePetCollective.us@US",
    "Trailers.es@FR",
    "UHD1.lu@SD",
    "XITEHits.nl@UK",
    "ClubbingTV.us@Germany",
    "Eurochannel.uk@SD",
    "NovyyMir.ru@SD",
    # 25 Dec 2026: user approved exactly the eight inactive IDs from
    # run 51740738734, reconciliation artifact 17832282433.
    "1FLTV.li@SD",
    "DW.de@Arabic",
    "Filmgold.de@HD",
    "Naruto.us@Germany",
    "RedBullTV.at@EUMENA",
    "SpiegelTV.de@HD",
    "TOPTRUECRIME.de@HD",
    "TerraMaterWILD.de@German",
    # 26 Dec 2026: user confirmed both Serien+ variants are no longer
    # offered and explicitly detached these exact receiver IDs.
    "SerienPlus.de@HD",
    "SerienPlus.de@SD",
})

# Official nationwide discontinuation, effective 2027-01-01. Exact IDs
# from the authenticated public Master, not an outage-driven exclusion.
# https://hilfe.ard.de/artikel/abschaltung-fernsehprogramme/
RETIRED_2027_MASTER_IDS=frozenset({"One.de@HD","One.de@SD",
    "ARDalpha.de@HD","ARDalpha.de@SD","tagesschau24.de@HD","tagesschau24.de@SD",
    # https://www.lilotv.de/abschaltung/
    "LiloTV.de@SD","VolksmusikTV.de@SD",
    # https://www.rijksoverheid.nl/actueel/nieuws/2026/04/30/definitief-besluit-beeindiging-npo-campus-radio-en-npo-soul--jazz-npo-2-extra-bvn-en-bvn-online
    "BVN.nl@SD"})
MASTER_2027_NAMES = {"DMF.de@SD": "DMF 2", "ZDFneo.de@HD":"neo HD",
    "ZDFneo.de@SD":"neo", "ZDFinfo.de@HD":"info HD", "ZDFinfo.de@SD":"info"}
DETACHED_MASTER_IDS=DETACHED_MASTER_IDS | RETIRED_2027_MASTER_IDS

# These are explicit, reviewed *programme* identities, not name-only aliases.
# The separate Samsung product keeps the historical regional IDs; only the
# DE-MASTER projection is canonicalized. All projections must have identical
# programme records. See the regression tests for the CI evidence.
MASTER_PROJECTIONS = (
    {
        "region": "DE",
        "ids": ["DeluxeDance.de@SD", "SamsungTVPlus.at.AT23000017K",
                "SamsungTVPlus.ch.CH2300001O9"],
        "master_id": "DeluxeDance.de@SD",
        "provider_file": "DE-SAMSUNG.xml.gz",
        "expected_name": "deluxe dance by kontor",
        "evidence": "GitHub run 50528847919, artifact 17326812932; "
                    "both Samsung IDs match timed programme titles of the "
                    "native Deluxe Dance by Kontor feed (33 native, three "
                    "Samsung programmes); historical both-provider IDs "
                    "confirmed in run 49540286413, artifact 16880763275",
    },
)


def master_projection(group, aliases, single_master_input=False):
    """Return one exact, explicitly approved projection or None.

    Any additional inferred member is a conflict, not permission to fold it
    into the reviewed identity. Never conflate other regional feeds.
    """
    if any(not c.file.startswith("DE-") for c in group):
        return None
    group_ids = {c.id for c in group}
    matches = [a for a in aliases if "master_id" in a
               and group_ids.intersection(a["ids"])]
    if not matches:
        return None
    if len(matches) != 1 or not group_ids <= set(matches[0]["ids"]):
        raise ValueError(f"unapproved member of master projection: {sorted(group_ids)}")
    alias = matches[0]
    for c in group:
        if c.file not in {"DE-MASTER.xml.gz", alias["provider_file"]}:
            raise ValueError(f"wrong provider for projected identity: {c.file}/{c.id}")
        if c.id == alias["master_id"] and c.file != "DE-MASTER.xml.gz":
            raise ValueError(f"native master identity in wrong file: {c.file}/{c.id}")
        if alias["expected_name"] not in c.names:
            raise ValueError(f"source name changed for master projection: {c.file}/{c.id}")
    return alias


def verify_projection_source_schedules(group):
    """Fail closed if approved source aliases disagree in overlapping slots.

    Exact timed titles established the historical identity. A short source
    window may have only one matching record (or no overlap at all), but it
    must never contradict another source in a shared time interval.
    """
    for pos, left in enumerate(group):
        for right in group[pos + 1:]:
            lslots = sorted(left.slots)
            rslots = sorted(right.slots)
            i = j = 0
            while i < len(lslots) and j < len(rslots):
                ls, le, lt = lslots[i]
                rs, re_, rt = rslots[j]
                if not le or not re_:
                    raise ValueError(f"missing stop for projection: {left.id}/{right.id}")
                if ls < re_ and rs < le and (ls, le, lt) != (rs, re_, rt):
                    raise ValueError(f"conflicting source schedule for master projection: "
                                     f"{left.id}/{right.id} at {max(ls, rs)}")
                if le <= re_:
                    i += 1
                else:
                    j += 1



def validate_file_set(names, region, extra=()):
    allowed = set(RELEASE_SCOPES[region]) | set(extra)
    required = allowed if region in PRODUCT_SCOPES else allowed - OPTIONAL_FILES
    if not required <= set(names) <= allowed:
        raise ValueError(f'{region}: missing or unexpected release files: {sorted(set(names) ^ required)}')
MAGENTA_REQUIRED = ["MagentaSport.de@SD", "MagentaTV.de@MSSport",
                    *[f"MagentaTV.de@MyTeamTVSport{i:02d}" for i in range(1, 19)],
                    "MagentaTV.de@SkySportKompakt1", "LiloTV.de@SD"]


def name_key(value):
    value = unicodedata.normalize("NFKC", html.unescape(value)).casefold()
    value = re.sub(r"^(?:de|us|usa)\s*[-:|]\s*", "", value)
    value = re.sub(r"\[(?:samsung tv plus|pluto tv|prime video)\]", "", value)
    value = re.sub(r"\b(?:uhd|fhd|hd|sd|4k)\b", "", value)
    return " ".join(re.findall(r"\w+|\+", value))


@lru_cache(maxsize=100000)
def timestamp(value):
    if not re.fullmatch(r"\d{14} [+-]\d{4}", value):
        raise ValueError(f"invalid XMLTV timestamp: {value!r}")
    return datetime.strptime(value, "%Y%m%d%H%M%S %z").astimezone(timezone.utc)


def configured_aliases(root=None, mapping=None):
    root = root or Path(__file__).resolve().parents[1]
    definitions = json.loads((root / "config/amazon-prime-de.json").read_text(encoding="utf-8"))
    aliases = [{"region": "DE", "ids": ["AmazonPrime.de." + c["key"], *c.get("source_ids", [])]}
               for c in definitions["channels"] if c.get("source_ids")]
    aliases.extend(MASTER_PROJECTIONS)
    if mapping:
        with Path(mapping).open(encoding="utf-8-sig", newline="") as stream:
            aliases.extend({"region": "USA", "ids": list(dict.fromkeys([r["xmltv_id"], r["source_id"], r.get('canonical_xmltv_id') or r['xmltv_id']]))} for r in csv.DictReader(stream))
    return aliases


def variant(cid):
    """Explicit regional/language feeds are not inferred equivalent by names.

Quality suffixes don't create a separate schedule identity. Regional station
IDs (including US callsigns) are otherwise left intact.
"""
    # The required DE-MASTER receiver IDs for SERIEN+ are deliberately
    # distinct deliverables even when the HD and SD schedule is identical.
    # Run 50595460726 (artifact 17354636176) proved that generic inference
    # erased the required SD ID. Protect only these exact receiver IDs;
    # all other quality-suffix duplicate rules remain unchanged.
    required_receiver_variants = {
        "serienplus.de@hd": "serienplus:hd",
        "serienplus.de@sd": "serienplus:sd",
    }
    if cid.casefold() in required_receiver_variants:
        return required_receiver_variants[cid.casefold()]
    # Receiver-level 3sat/ORF III and Bundesliga feeds are protected after
    # the exact-head 24 Dec candidate lost known IDs through schedule grouping.
    # Bundesliga's main channel and numbered event feeds can air identical
    # programmes temporarily but are not the same receiver identity.
    receiver = cid.casefold()
    # Both receiver variants were already publicly served before the
    # independent migration: failed run 53159490177 / reconciliation
    # artifact 18410367896 shows that fresh source identities were merged.
    # Preserve these exact legacy receiver variants, never create a new alias.
    if receiver in {"3sat.de@hd", "3sat.de@sd", "orfiii.at@hd", "orfiii.at@sd",
                    "skysport3.de@hd","skysport3.de@sd","ntv.at@hd","ntv.at@sd",
                    "sixxaustria.at@hd","sixxaustria.at@sd"}:
        return "receiver:" + receiver
    if re.fullmatch(r"skysportbundesliga[0-9]*\.de@(?:sd|hd|uhd)", receiver):
        return "receiver:" + receiver
    suffix = cid.partition("@")[2].casefold()
    suffix = re.sub(r"(?:uhd|fhd|hd|sd|4k)$", "", suffix)
    suffix = {'dach':'de','germany':'de','german':'de','deutsch':'de'}.get(suffix,suffix)
    if cid.startswith(("SamsungTVPlus.", "PlutoTV.", "AmazonPrime.")):
        return cid.split(".")[1].casefold()
    # Affiliate callsigns and subchannels are distinct even while simulcasting
    # the same network programme. Name/schedule similarity cannot erase them.
    station = re.match(r'^([KW][A-Z]{2,4}(?:[.-]?(?:DT|TV))?(?:[.-]?\d+)?)\.(?:us|ca)(?:@|$)', cid)
    if station:
        return 'station:' + station.group(1).casefold() + (':' + suffix if suffix else '')
    return suffix


@dataclass
class Channel:
    file: str
    id: str
    names: set = field(default_factory=set)
    slots: set = field(default_factory=set)
    records: set = field(default_factory=set)
    count: int = 0


def inspect(path, label=None, require_active=True):
    label = label or path.name
    channels = {}
    errors = []
    count = 0
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as stream:
        iterator = ET.iterparse(stream, events=("start", "end"))
        _, root = next(iterator)
        if root.tag != "tv":
            raise ValueError(f"{label}: expected tv root")
        for event, node in iterator:
            if event != "end":
                continue
            if node.tag == "channel":
                cid = node.get("id", "").strip()
                if not cid or cid in channels:
                    errors.append(f"{label}: empty/duplicate channel ID {cid}")
                names = {name_key(n.text or "") for n in node.findall("display-name")}
                names.discard("")
                if not names:
                    errors.append(f"{label}: {cid}: missing display name")
                channels[cid] = Channel(label, cid, names)
            elif node.tag == "programme":
                count += 1
                cid = node.get("channel")
                title = (node.findtext("title") or "").strip()
                if cid not in channels:
                    errors.append(f"{label}: unknown programme channel {cid}")
                elif not title:
                    errors.append(f"{label}: {cid}: missing title")
                else:
                    try:
                        start = timestamp(node.get("start", ""))
                        stop = timestamp(node.get("stop")) if node.get("stop") else None
                        if stop is not None and stop <= start:
                            raise ValueError("non-positive programme duration")
                        signature = (start.isoformat(), stop.isoformat() if stop else "", title.casefold())
                        channel = channels[cid]
                        if signature in channel.slots:
                            errors.append(f"{label}: {cid}: duplicate programme {signature}")
                        channel.slots.add(signature)
                        channel.count += 1
                        # Full content hash excludes only the alias ID and formatting.
                        attrs = dict(node.attrib)
                        attrs.pop("channel", None)
                        def content(element):
                            return [element.tag, sorted(element.attrib.items()),
                                    (element.text or "").strip(), [content(c) for c in element]]
                        payload = [sorted(attrs.items()), [content(c) for c in node]]
                        channel.records.add(hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest())
                    except ValueError as exc:
                        errors.append(f"{label}: {cid}: {exc}")
            else:
                continue
            root.remove(node)
        if not channels or not count:
            errors.append(f"{label}: empty guide")
    if require_active:
        errors.extend(f"{label}: inactive channel {c.id}" for c in channels.values() if not c.count)
    if label == "DE-MAGENTA.xml.gz":
        errors.extend(f"{label}: missing/inactive required channel {cid}" for cid in MAGENTA_REQUIRED
                      if cid not in channels or not channels[cid].count)
    return list(channels.values()), errors, {"channels": len(channels), "programmes": count}


def identity_groups(channels, aliases=()):
    parent = list(range(len(channels)))
    variants = [{variant(c.id)} - {""} for c in channels]
    evidence = []
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    def join(a, b, reason):
        aroot, broot = find(a), find(b)
        if aroot != broot:
            if reason == "name-and-schedule" and len(variants[aroot] | variants[broot]) > 1:
                return
            parent[broot] = aroot
            variants[aroot].update(variants[broot])
            evidence.append({"left": [channels[a].file, channels[a].id],
                             "right": [channels[b].file, channels[b].id], "reason": reason})
    ids = defaultdict(list)
    names = defaultdict(list)
    for i, c in enumerate(channels):
        # DE and USA contain different regional products, never conflate by name.
        region = c.file.split("-", 1)[0]
        ids[(region, c.id.casefold())].append(i)
        for name in sorted(c.names):
            names[(region, name)].append(i)
    for bucket in ids.values():
        for i in bucket[1:]:
            join(bucket[0], i, "same-id")
    for alias in aliases:
        bucket = [i for cid in alias["ids"] for i in ids.get((alias["region"], cid.casefold()), [])]
        for i in bucket[1:]:
            join(bucket[0], i, "explicit-alias")
    compared = set()
    for bucket in names.values():
        for pos, a in enumerate(bucket):
            for b in bucket[pos + 1:]:
                key = (min(a,b), max(a,b))
                if key in compared or find(a) == find(b):
                    continue
                compared.add(key)
                left, right = channels[a], channels[b]
                lv, rv = variant(left.id), variant(right.id)
                if lv and rv and lv != rv:
                    continue
                # Explicit country feeds are not inferred interchangeable.
                if is_swiss_id(left.id) != is_swiss_id(right.id):
                    continue
                shared = len(left.slots & right.slots)
                minimum = min(len(left.slots), len(right.slots))
                # Titles and UTC instants both have to agree. Timing alone is unsafe.
                varied_titles = len({slot[2] for slot in left.slots & right.slots}) >= 2
                if shared >= 3 and varied_titles and minimum and shared / minimum >= .9:
                    join(a, b, "name-and-schedule")
    groups = defaultdict(list)
    for i, channel in enumerate(channels):
        groups[find(i)].append(channel)
    return list(groups.values()), evidence


def audit(paths, aliases=None, require_active=True):
    if aliases is None:
        aliases = configured_aliases()
    channels, errors, summaries = [], [], {}
    allowed = set().union(*(set(names) for names in FILES.values()))
    for label, path in paths.items():
        if label not in allowed:
            errors.append(f"uncontrolled release file: {label}")
            continue
        try:
            rows, issues, counts = inspect(Path(path), label, require_active)
            channels.extend(rows)
            errors.extend(issues)
            if label == "DE-MASTER.xml.gz":
                present = sorted(c.id for c in rows if c.id in DETACHED_MASTER_IDS or is_swiss_id(c.id))
                if present:
                    errors.append(f"{label}: detached channel IDs present: {present}")
            if label == "CH-MASTER.xml.gz":
                foreign = sorted(c.id for c in rows if not is_swiss_id(c.id))
                if foreign:
                    errors.append(f"{label}: foreign channel IDs present: {foreign}")
            summaries[label] = counts
        except (OSError, ValueError, ET.ParseError) as exc:
            errors.append(f"{label}: {exc}")
    groups, evidence = identity_groups(channels, aliases)
    violations = []
    for group in groups:
        files = [c.file for c in group]
        owners = [f for f in files if not f.endswith("-MASTER.xml.gz")]
        # USA-MASTER is the existing national category, not a union of all USA.
        if files[0].startswith("USA-"):
            owners = files
        try:
            projection = master_projection(group, aliases)
        except ValueError as exc:
            projection = None
            errors.append(str(exc))
        if projection:
            # One canonical Master entry, plus only the existing exact
            # regional Samsung aliases in the standalone provider product.
            # No extra Master entry is accepted, even with identical data.
            placements = [(c.file, c.id) for c in group]
            expected = {
                ("DE-MASTER.xml.gz", projection["master_id"]),
                *((projection["provider_file"], cid)
                  for cid in projection["ids"] if cid != projection["master_id"]),
            }
            if (not set(placements) <= expected
                    or len(placements) != len(set(placements))
                    or ("DE-MASTER.xml.gz" in paths and ("DE-MASTER.xml.gz", projection["master_id"]) not in placements)):
                violations.append({"reason": "invalid master projection",
                                   "occurrences": [{"file": c.file, "id": c.id,
                                                    "programmes": c.count} for c in group]})
            elif any(c.records != group[0].records for c in group[1:]):
                errors.append(f"owner/MASTER schedule mismatch in projected identity: {placements}")
        elif len(group) > 2 or len(owners) > 1 or len(files) != len(set(files)):
            violations.append({"reason": "identity outside one owner plus optional master",
                               "occurrences": [{"file": c.file, "id": c.id, "programmes": c.count} for c in group]})
        elif len(group) == 2 and group[0].records != group[1].records:
            errors.append(f"owner/MASTER schedule mismatch: {files}: {[c.id for c in group]}")
        for c in group:
            prefixes = {"SamsungTVPlus.": "DE-SAMSUNG.xml.gz", "PlutoTV.": "DE-PLUTO.xml.gz",
                        "AmazonPrime.": "DE-AMAZON.xml.gz", "MagentaTV.": "DE-MAGENTA.xml.gz"}
            for prefix, owner in prefixes.items():
                if (c.id.startswith(prefix) and c.file not in (owner, "DE-MASTER.xml.gz")
                        and not (c.file == "CH-MASTER.xml.gz" and is_swiss_id(c.id))):
                    errors.append(f"{c.file}: {c.id}: wrong provider (expected {owner})")
    return {"status": "failed" if errors or violations else "passed", "errors": errors,
            "identity_violations": violations, "identity_evidence": evidence, "outputs": summaries,
            "aliases": list(aliases)}



