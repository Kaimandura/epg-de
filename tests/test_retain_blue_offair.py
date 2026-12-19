"""Only preserve actual provider-provided off-air rows, no synthetic intervals."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from retain_blue_offair import retain_sendepause

PARSER = """items.forEach(item => {
  const title = parseTitle(item)
  if (title === 'Sendepause') return
  programs.push({
    title,
    description: parseDescription(item),
    start: parseStart(item),
    stop: parseStop(item)
  })
})
"""

class BlueScheduleTests(unittest.TestCase):
    def test_exact_filter_removed_and_every_other_line_preserved(self):
        actual=retain_sendepause(PARSER)
        self.assertEqual(actual,PARSER.replace("  if (title === 'Sendepause') return\n",""))
        self.assertIn("start: parseStart(item)",actual)
        self.assertIn("stop: parseStop(item)",actual)
    def test_upstream_change_is_not_silently_modified(self):
        for changed in [PARSER.replace("if (title === 'Sendepause') return","if (title === 'Other') return"),PARSER+"\n"+PARSER]:
            with self.assertRaises(ValueError):
                retain_sendepause(changed)

if __name__=="__main__":
    unittest.main()
