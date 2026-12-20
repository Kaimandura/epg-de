import unittest
import xml.etree.ElementTree as ET
from enrich_epg_logos import apply_verified_url_rewrites, load_verified_url_rewrites


class VerifiedLogoRewritesTest(unittest.TestCase):
    def test_exact_urls_only_and_preserve_programmes(self):
        old = "https://official.example/logo.png"
        replacement = "https://assets.example/sha.jpg"
        other = "https://official.example/other.png"
        root = ET.fromstring(f'<tv><channel id="exact"><display-name>Exact</display-name><icon src="{old}"/><icon src="{other}"/></channel><programme channel="exact"><title>Real show</title></programme></tv>')
        original_programme = ET.tostring(root.find("programme"))
        self.assertEqual(apply_verified_url_rewrites(root, {old: replacement}), 1)
        self.assertEqual([x.get("src") for x in root.findall("channel/icon")], [replacement, other])
        self.assertEqual(ET.tostring(root.find("programme")), original_programme)
        self.assertEqual(root.find("channel").get("id"), "exact")
        self.assertEqual(apply_verified_url_rewrites(root, {old: replacement}), 0)

    def test_insecure_replacement_rejected(self):
        root = ET.fromstring('<tv><channel id="exact"><icon src="https://official.example/logo.png"/></channel></tv>')
        with self.assertRaises(ValueError):
            apply_verified_url_rewrites(root, {"https://official.example/logo.png": "http://insecure.example/logo.jpg"})

    def test_config_uses_immutable_exact_jpeg_urls(self):
        data = load_verified_url_rewrites()
        self.assertEqual(len(data), 110)
        for source, url in data.items():
            self.assertTrue(source.startswith("https://tvpnlogopeu.samsungcloud.tv/"))
            self.assertRegex(url, r"^https://raw\.githubusercontent\.com/Kaimandura/epg-de/[a-f0-9]{40}/logo-cache/samsung/[a-f0-9]{64}\.jpg$")
