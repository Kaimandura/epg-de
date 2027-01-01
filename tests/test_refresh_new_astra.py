import json
from datetime import datetime,timezone,date
from html import escape
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from refresh_new_astra import CHANNELS,parse_page,verified_records,refresh

DATA=json.loads((Path(__file__).parent/"fixtures/astra_2027_starts.json").read_text())
NOW=datetime(2027,1,1,8,tzinfo=timezone.utc)

def page(cid,day):
    _,brand,host,logo=CHANNELS[cid]
    rows=''.join(f'<li><time datetime="{a}">00:00</time><span>{escape(t)}</span></li>'
                 for a,t in DATA[cid][str(day)]["starts"])
    return f'<link rel="canonical" href="{host}/tv-programm"><img src="{logo}" alt="{brand}"><a href="?day={day}&amp;all=true" aria-current="date">Today</a><ul class="schedule">{rows}</ul>'

class AdmissionTests(unittest.TestCase):
    def test_authentic_starts_and_terminal_not_invented(self):
        for cid in CHANNELS:
            with self.subTest(cid=cid):
                first=parse_page(page(cid,date(2027,1,1)),cid,date(2027,1,1))
                second=parse_page(page(cid,date(2027,1,2)),cid,date(2027,1,2))
                records,assessment=verified_records(cid,first,second,NOW)
                self.assertTrue(assessment.adequate)
                self.assertEqual(records[-1].get("stop"),second[-1][0].strftime("%Y%m%d%H%M%S +0000"))
                self.assertNotEqual(records[-1].get("start"),records[-1].get("stop"))
    def test_wrong_date_and_identity(self):
        cid="DMF1.de@HD"
        s=page(cid,date(2027,1,1))
        with self.assertRaises(ValueError):parse_page(s,cid,date(2027,1,2))
        with self.assertRaises(ValueError):parse_page(s,"DMF3.de@HD",date(2027,1,1))
        with self.assertRaises(ValueError):parse_page(s.replace("<time datetime=", "<time x=" ,1),cid,date(2027,1,1))
    def test_midnight_conflict_fails_closed(self):
        cid="DMF1.de@HD"; a=parse_page(page(cid,date(2027,1,1)),cid,date(2027,1,1));b=parse_page(page(cid,date(2027,1,2)),cid,date(2027,1,2))
        b[0]=(b[0][0],"wrong title")
        with self.assertRaises(ValueError):verified_records(cid,a,b,NOW)
    def test_independent_and_existing_preserved(self):
        root=ET.Element("tv");other=ET.SubElement(root,"channel",id="Other.de")
        prior=ET.Element("tv");cid="DMF3.de@HD";ET.SubElement(prior,"channel",id=cid);ET.SubElement(prior,"programme",channel=cid)
        def download(url):
            from urllib.parse import urlsplit,parse_qs
            u=urlsplit(url)
            if u.hostname=="dmf3.de": raise OSError("source offline")
            target=next(c for c,(_,_,host,_) in CHANNELS.items() if host=="https://"+u.hostname)
            return page(target,date.fromisoformat(parse_qs(u.query)["day"][0]))
        r=refresh(root,NOW,download=download,verify_logo=lambda u:None,previous_fetch=lambda:(prior,"hash"))
        self.assertIn(other,root)
        self.assertEqual([x["status"] for x in r],["verified","retained_for_existing_gate","verified"])
        self.assertEqual(len([x for x in root.findall("programme") if x.get("channel")==cid]),1)

if __name__=="__main__":unittest.main()
