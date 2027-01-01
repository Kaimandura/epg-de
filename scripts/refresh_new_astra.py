"""Individually admit the three official 2027 Astra programme guides."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from html import unescape
import json
import http.client
from pathlib import Path
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from copy import deepcopy

from epg_schedule_quality import assess_schedule
from audit_logo_reachability import check_url
from audit_public_logo_decode import decode_image
from refresh_crimetime import fetch_public

BERLIN = ZoneInfo("Europe/Berlin")
CHANNELS = {
    "DMF1.de@HD": ("DMF 1 HD", "DMF1", "https://dmf1.de", "/images/dmf-weiss.svg"),
    "DMF3.de@HD": ("DMF 3 HD", "DMF3", "https://dmf3.de", "/images/dmf-weiss.svg"),
    "TeleGold.de@HD": ("TELEGOLD HD", "TELEGOLD", "https://www.telegold.de", "/images/logo.svg"),
}
LAUNCH = datetime(2027, 1, 1, tzinfo=BERLIN).astimezone(timezone.utc)
MAX_PAGE = 2_000_000


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "EPG-DE schedule validation/1.0"}), timeout=20) as r:
        if urlsplit(r.geturl()).hostname != urlsplit(url).hostname:
            raise ValueError("unexpected source redirect")
        data = r.read(MAX_PAGE + 1)
    if len(data) > MAX_PAGE:
        raise ValueError("source page too large")
    return data.decode("utf-8")


def parse_page(html, cid, day):
    _, brand, host, logo = CHANNELS[cid]
    # Require the official site identity, exact requested date and the complete
    # list. A redirected/default day or changed page structure must fail closed.
    if not re.search(r'<link rel="canonical" href="' + re.escape(host + "/tv-programm") + r'">', html):
        raise ValueError("wrong canonical guide")
    if not re.search(r'<img src="' + re.escape(logo) + r'(?:\?[^"]*)?" alt="' + re.escape(brand) + r'"', html):
        raise ValueError("wrong brand identity")
    active = re.findall(r'<a href="([^"]+)" aria-current="date"', html)
    if active != [f"?day={day.isoformat()}&amp;all=true"]:
        raise ValueError("guide returned wrong or ambiguous date")
    lists = re.findall(r'<ul class="schedule">([\s\S]*?)</ul>', html)
    if len(lists) != 1:
        raise ValueError("missing or ambiguous schedule")
    rows = re.findall(r'<li(?:\s[^>]*)?>([\s\S]*?)</li>', lists[0])
    # Each source list item and time must be consumed exactly once. HTML
    # permits optional closing li tags; reject an ambiguous combined row
    # rather than silently extending a programme over an unparsed start.
    if (len(rows) < 2 or len(rows) != len(re.findall(r"<li(?:\s[^>]*)?>", lists[0], re.I))
            or len(rows) != len(re.findall(r"<time(?:\s[^>]*)?>", lists[0], re.I))):
        raise ValueError("incomplete or partially consumed daily schedule")
    result = []
    midnight = datetime.combine(day, datetime.min.time(), BERLIN).astimezone(timezone.utc)
    tomorrow = datetime.combine(day + timedelta(days=1), datetime.min.time(), BERLIN).astimezone(timezone.utc)
    for row in rows:
        m = re.match(r'\s*<time datetime="([^"]+)">[^<]+</time>\s*<span>\s*([^<]+)', row)
        if not m or len(re.findall(r"<time(?:\s[^>]*)?>", row, re.I)) != 1 or re.search(r"<li(?:\s|>)", row, re.I):
            raise ValueError("unparsed programme row")
        timestamp = unescape(m.group(1))
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.0+)?\+00:00', timestamp):
            raise ValueError("invalid original UTC start")
        start = datetime.fromisoformat(timestamp)
        title = unescape(m.group(2)).strip()
        if not title or start >= tomorrow or start < midnight - timedelta(hours=12):
            raise ValueError("invalid programme date or title")
        if result and (start <= result[-1][0] or start < midnight):
            raise ValueError("duplicate or out-of-order start")
        result.append((start, title))
    if result[0][0] > midnight:
        raise ValueError("missing midnight programme")
    return result


def verified_records(cid, first, second, now):
    # The broadcaster publishes starts only. Every stop is the actual following
    # announced start in the complete continuous linear guide; the terminal
    # item is deliberately not emitted, since its end is not announced.
    day2 = datetime.combine(now.astimezone(BERLIN).date()+timedelta(days=1),
                            datetime.min.time(), BERLIN).astimezone(timezone.utc)
    if first[-1] == second[0]:
        rows = first + second[1:]
    elif second[0][0] == day2 and first[-1][0] < day2:
        rows = first + second
    else:
        raise ValueError("consecutive daily schedules disagree at midnight")
    records = []
    for (a, title), (b, _) in zip(rows, rows[1:]):
        if not timedelta(0) < b-a <= timedelta(hours=12):
            raise ValueError("invalid or implausible adjacent guide boundaries")
        if a < LAUNCH:
            continue
        p = ET.Element("programme", channel=cid, start=a.strftime("%Y%m%d%H%M%S +0000"),
                       stop=b.strftime("%Y%m%d%H%M%S +0000"))
        ET.SubElement(p, "title", lang="de").text = title
        records.append(p)
    assessment = assess_schedule(records, now, 24, timedelta(0), minimum_contiguous_hours=24)
    if not assessment.adequate:
        raise ValueError("less than 24h of verified announced schedule")
    return records, assessment


def logo_ok(url):
    if not check_url(url, timeout=12, retries=1, decode_image=decode_image).get("ok"):
        raise ValueError("official logo unavailable or invalid")


def replace(root, cid, channel, records):
    for elem in list(root):
        if (elem.tag == "channel" and elem.get("id") == cid) or (
                elem.tag == "programme" and elem.get("channel") == cid):
            root.remove(elem)
    root.insert(next((i for i,n in enumerate(root) if n.tag == "programme"),len(root)),channel)
    root.extend(records)


def refresh(root, now, download=fetch, verify_logo=logo_ok, previous_fetch=fetch_public):
    report=[]; previous=None
    for cid,(name,brand,host,logo) in CHANNELS.items():
        try:
            if now < LAUNCH:
                raise ValueError("launch not effective")
            day=now.astimezone(BERLIN).date()
            daily=[parse_page(download(host+"/tv-programm?"+urlencode({"day":d.isoformat(),"all":"true"})),cid,d)
                   for d in (day, day+timedelta(days=1))]
            records, assessment=verified_records(cid,*daily,now)
            verify_logo(host+logo)
            old=[c for c in root.findall("channel") if c.get("id")==cid]
            if len(old)>1 or (old and name.casefold() not in {(x.text or "").strip().casefold() for x in old[0].findall("display-name")}):
                raise ValueError("candidate identity conflict")
            channel=ET.Element("channel",id=cid)
            for alias in (name,brand, "DE - "+name):
                ET.SubElement(channel,"display-name",lang="de").text=alias
            ET.SubElement(channel,"icon",src=host+logo)
            replace(root,cid,channel,records)
            report.append({"channel":cid,"status":"verified","source":host+"/tv-programm",
                           "programmes":len(records),"contiguous_until":assessment.contiguous_until.isoformat(),
                           "stop_basis":"next_announced_start; terminal event omitted"})
        except (OSError,ValueError,TypeError,KeyError,ET.ParseError,http.client.HTTPException) as exc:
            # Do not silently drop a previously published channel. Exact prior
            # authenticated original records remain subject to the normal gate.
            current = [c for c in root.findall("channel") if c.get("id") == cid]
            current_records = [p for p in root.findall("programme") if p.get("channel") == cid]
            if len(current) == 1 and name.casefold() in {(n.text or "").strip().casefold() for n in current[0].findall("display-name")}:
                assessment = assess_schedule(current_records, now, 24, timedelta(0), minimum_contiguous_hours=24)
                if (assessment.adequate and not any((assessment.gap_count, assessment.overlap_count,
                                                    assessment.duplicate_count, assessment.invalid_count))
                        and all(p.findtext("title", "").strip() for p in current_records)):
                    report.append({"channel":cid,"status":"retained_adequate_current_for_existing_gate",
                                   "reason":str(exc),"programmes":len(current_records)})
                    continue
            if previous is None:
                try:
                    previous,_=previous_fetch()
                except (OSError,ValueError,TypeError,KeyError,ET.ParseError,http.client.HTTPException) as baseline_error:
                    report.append({"channel":cid,"status":"deferred_unverified_public_baseline",
                                   "reason":str(exc),"baseline_error":str(baseline_error)})
                    continue
            known=[c for c in previous.findall("channel") if c.get("id")==cid]
            if len(known)>1:
                raise ValueError("ambiguous published identity")
            if known:
                replace(root,cid,deepcopy(known[0]),[deepcopy(p) for p in previous.findall("programme")
                                                    if p.get("channel")==cid])
                status="retained_for_existing_gate"
            else:
                status="deferred_new_candidate"
                for e in list(root):
                    if (e.tag=="channel" and e.get("id")==cid) or (e.tag=="programme" and e.get("channel")==cid):
                        root.remove(e)
            report.append({"channel":cid,"status":status,"reason":str(exc)})
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master",type=Path,required=True)
    parser.add_argument("--report",type=Path,required=True)
    args=parser.parse_args()
    root=ET.parse(args.master).getroot()
    report=refresh(root,datetime.now(timezone.utc))
    tmp=args.master.with_suffix(".astra.tmp")
    ET.ElementTree(root).write(tmp,encoding="utf-8",xml_declaration=True)
    tmp.replace(args.master)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,ensure_ascii=False))


if __name__=="__main__":
    main()
