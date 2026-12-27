"""Scoped DE core does not disguise missing Pluto as a complete DE release."""
import gzip
import tempfile
import unittest
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from partition_pluto_candidates import partition
from release_policy import FILES, RELEASE_SCOPES, MAGENTA_REQUIRED, validate_file_set
from reconcile_release import reconcile, compare_lkg
from release_bundle import seal, verify
from audit_programme_freshness import PRODUCTS


def guide(path, ids):
    root=ET.Element("tv")
    for cid in ids:
        c=ET.SubElement(root,"channel",id=cid)
        ET.SubElement(c,"display-name").text=cid
        for i in range(3):
            p=ET.SubElement(root,"programme",channel=cid,start=f"20261219{10+i:02}0000 +0000",stop=f"20261219{11+i:02}0000 +0000")
            ET.SubElement(p,"title").text=f"Programme {i}"
    path.write_bytes(gzip.compress(ET.tostring(root, encoding="utf-8"),mtime=0))


class CoreScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.paths={}
        for name,ids in {"DE-MASTER.xml.gz":["Silverline.de"],"DE-SAMSUNG.xml.gz":["SamsungTVPlus.de.abc"],"DE-MAGENTA.xml.gz":MAGENTA_REQUIRED}.items():
            path=self.root/name
            guide(path,ids)
            self.paths[name]=path

    def test_partition_preserves_native_alternatives_and_pluto_inventory(self):
        native={"attrs":{"site":"tvprofil.com"}}
        pluto={"attrs":{"site":"pluto.tv"}}
        core, independent, withheld=partition({"Silverline.de":[native],"PlutoTV.de.a":[pluto],"native.de":[pluto,native]})
        self.assertEqual(core,{"Silverline.de":[native],"native.de":[native]})
        self.assertEqual(independent,{"PlutoTV.de.a":[pluto]})
        self.assertEqual(withheld,{"native.de":[pluto]})

    def test_pluto_mjh_aliases_are_partitioned_by_verified_provider_path(self):
        pluto={"attrs":{"site":"i.mjh.nz","site_id":"PlutoTV/de#id"}}
        samsung={"attrs":{"site":"i.mjh.nz","site_id":"SamsungTVPlus/de#id"}}
        plex={"attrs":{"site":"i.mjh.nz","site_id":"Plex/gb#id"}}
        native={"attrs":{"site":"tvprofil.com"}}
        core, independent, withheld=partition({
            "Silverline.de":[native], "BeverlyHills90210.us@Germany":[pluto],
            "native.de":[pluto,native], "SamsungTVPlus.de.id":[samsung], "Plex.de":[plex],
        })
        self.assertEqual(core,{"Silverline.de":[native],"native.de":[native],
                               "SamsungTVPlus.de.id":[samsung],"Plex.de":[plex]})
        self.assertEqual(independent,{})
        self.assertEqual(withheld,{"BeverlyHills90210.us@Germany":[pluto],"native.de":[pluto]})

    def test_full_scope_rejects_missing_pluto(self):
        self.assertIn("DE-PLUTO.xml.gz",FILES["DE"])
        with self.assertRaises(ValueError):
            validate_file_set(self.paths,"DE")
        with self.assertRaises(ValueError):
            reconcile(self.paths,self.root/"full","DE")

    def test_core_reconciles_without_pluto_and_retains_samsung(self):
        report=reconcile(self.paths,self.root/"core","DE_CORE")
        self.assertEqual(report["status"],"passed")
        with gzip.open(self.root/"core/de.xml.gz","rb") as stream:
            ids={c.get("id") for c in ET.parse(stream).getroot().findall("channel")}
        self.assertEqual(ids,{"Silverline.de","SamsungTVPlus.de.abc"})
        self.assertNotIn("DE-PLUTO.xml.gz",report["outputs"])
        self.assertEqual(compare_lkg(report,report,"DE_CORE"),[])

    def _welt_fixture(self, conflict=False):
        for label, cid in (("DE-MASTER.xml.gz", "WELT.de@SD"),
                           ("DE-MAGENTA.xml.gz", "WELT.de@SD"),
                           ("DE-SAMSUNG.xml.gz", "SamsungTVPlus.de.DE2200005GX")):
            path=self.paths[label]
            with gzip.open(path,"rb") as stream:
                root=ET.parse(stream).getroot()
            c=ET.SubElement(root,"channel",id=cid)
            ET.SubElement(c,"display-name").text="WELT"
            for i in range(3):
                pr=ET.SubElement(root,"programme",channel=cid,
                    start=f"20261219{10+i:02}0000 +0000",stop=f"20261219{11+i:02}0000 +0000")
                ET.SubElement(pr,"title").text="Different" if conflict and label=="DE-SAMSUNG.xml.gz" and i==1 else f"Welt programme {i}"
            root[:]=sorted(root,key=lambda node:node.tag!="channel")
            path.write_bytes(gzip.compress(ET.tostring(root),mtime=0))

    def test_reviewed_welt_keeps_canonical_master_and_magenta_owner(self):
        self._welt_fixture()
        report=reconcile(self.paths,self.root/"welt","DE_CORE")
        self.assertEqual(report["status"],"passed")
        for stem in ("de","magenta","samsung"):
            with gzip.open(self.root/"welt"/f"{stem}.xml.gz","rb") as stream:
                ids={c.get("id") for c in ET.parse(stream).getroot().findall("channel")}
            self.assertEqual("WELT.de@SD" in ids,stem!="samsung")
            self.assertNotIn("SamsungTVPlus.de.DE2200005GX",ids)

    def test_reviewed_welt_refuses_divergent_source_programme(self):
        self._welt_fixture(conflict=True)
        with self.assertRaisesRegex(ValueError,"conflicting source schedule"):
            reconcile(self.paths,self.root/"welt","DE_CORE")

    def test_core_rejects_missing_non_pluto_product(self):
        invalid={k:v for k,v in self.paths.items() if k!="DE-SAMSUNG.xml.gz"}
        with self.assertRaises(ValueError):
            reconcile(invalid,self.root/"missing","DE_CORE")

    def test_core_cannot_be_sealed_or_verified_as_full_de(self):
        reconcile(self.paths,self.root/"core","DE_CORE")
        provenance={"test_only":True}
        seal(self.root/"core",self.root/"bundle","DE_CORE",provenance)
        verify(self.root/"bundle","DE_CORE",provenance)
        with self.assertRaises(ValueError):
            verify(self.root/"bundle","DE",provenance)
        with self.assertRaises(ValueError):
            seal(self.root/"core",self.root/"wrong","DE",provenance)

    def test_core_lkg_threshold_not_weakened(self):
        report=reconcile(self.paths,self.root/"core","DE_CORE")
        import copy
        baseline=copy.deepcopy(report)
        baseline["outputs"]["DE-MASTER.xml.gz"]["channels"]=100
        with self.assertRaisesRegex(ValueError,"LKG regression"):
            compare_lkg(report,baseline,"DE_CORE")

    def test_freshness_scope_does_not_skip_other_products(self):
        self.assertIn("pluto",PRODUCTS["DE"])
        self.assertEqual(PRODUCTS["DE_CORE"],{k:v for k,v in PRODUCTS["DE"].items() if k not in {"pluto","amazon"}})
        self.assertNotIn("DE-PLUTO.xml.gz",RELEASE_SCOPES["DE_CORE"])
        self.assertNotIn("DE-AMAZON.xml.gz",RELEASE_SCOPES["DE_CORE"])

if __name__=="__main__":
    unittest.main()
