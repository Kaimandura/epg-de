import json
import unittest
from pathlib import Path
import tempfile
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
IDS=[["ALFTV.ch@SD","ALF-TV.ch","ALF-TV"],["BodenseeTV.ch@SD","Bodensee.TV.ch","Bodensee TV"],["HelvetiaOneTV.ch@SD","Helvetia.One.TV.ch","Helvetia One TV"],["TeleM1.ch@SD","Tele.M1.ch","Tele M1"],["Sudostschweiz.ch@SD","TV.Südostschweiz.ch","TV Südostschweiz"],["TVO.ch@SD","TVO.ch","TVO"]]
class SwissSourceTests(unittest.TestCase):
    def test_exact_manual_overrides_and_existing_blue_source_preserved(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t); upstream=p/"upstream/sites"; upstream.mkdir(parents=True)
            selected=json.loads((ROOT/"config/channel-overrides.json").read_text())["channels"]
            rows=[r for r in selected if r["xmltv_id"] in {x[0] for x in IDS} and r["site"]=="epgshare01.online"]
            self.assertEqual(len(rows),6)
            (p/"overrides.json").write_text(json.dumps({"channels":rows}))
            share=ET.Element("channels");blue=ET.Element("channels")
            for i,(cid,sid,name) in enumerate(IDS):
                n=ET.SubElement(share,"channel",site="epgshare01.online",site_id="CH1#"+sid,lang="de",xmltv_id="")
                n.text=name
                n=ET.SubElement(blue,"channel",site="tv.blue.ch",site_id=str(i+1),lang="de",xmltv_id=cid)
                n.text=name
            ET.ElementTree(share).write(upstream/"share.channels.xml",encoding="utf-8")
            ET.ElementTree(blue).write(upstream/"blue.channels.xml",encoding="utf-8")
            (p/"feeds.csv").write_text("channel,id,broadcast_area\n")
            command=[sys.executable,str(ROOT/"scripts/collect_channels.py"),"--epg-root",str(p/"upstream"),"--feeds-csv",str(p/"feeds.csv"),"--override-file",str(p/"overrides.json"),"--candidates",str(p/"candidates.json"),"--channels",str(p/"channels.xml"),"--unmapped-report",str(p/"unmapped.csv")]
            r=subprocess.run(command,capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            actual=json.loads((p/"candidates.json").read_text())["channels"]
            for cid,sid,name in IDS:
                match=[c for c in actual[cid] if c["attrs"]["site"]=="epgshare01.online"]
                self.assertEqual(len(match),1)
                self.assertEqual(match[0]["attrs"]["site_id"],"CH1#"+sid)
                self.assertEqual(match[0]["reasons"],["manual_override"])
                self.assertTrue(any(c["attrs"]["site"]=="tv.blue.ch" for c in actual[cid]))
            # A renamed upstream identity must fail closed rather than publish the wrong channel.
            share[0].text="Different station"
            ET.ElementTree(share).write(upstream/"share.channels.xml",encoding="utf-8")
            r=subprocess.run(command,capture_output=True,text=True)
            self.assertNotEqual(r.returncode,0)
            self.assertIn("Override source identity changed",r.stderr)

if __name__=="__main__":unittest.main()
