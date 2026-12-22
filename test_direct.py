import unittest
from unittest.mock import patch
import refresh
from collectors import data,content
from hub import read,Path

class Direct(unittest.TestCase):
    def test_outage(self):
        path=refresh.root/'series/unrate.json'
        before=path.read_bytes()
        with patch.object(data,'get',side_effect=TimeoutError):
            self.assertEqual(refresh.run('unrate')['status'],'retained')
        self.assertEqual(before,path.read_bytes())

    def test_short_history(self):
        with patch.object(data,'get',return_value='observation_date,UNRATE\n2026-11-01,4'):
            with self.assertRaises(ValueError):data.update(read(refresh.root/'series/unrate.json'))

    def test_gap(self):
        points={'2024-12-01':1,'2025-11-01':2}
        self.assertIsNone(data.derive('cpi_core_yoy','2025-11-01',points))
        self.assertIsNone(data.derive('payems_diff','2025-11-01',points))

    def test_ids(self):
        base=refresh.root/'content'
        entities=read(base/'entities.json')
        for key in ('meetings','speech','testimony'):
            for id,r in read(base/(key+'.json')).items():
                self.assertEqual(id,r['id'])
                self.assertIn(r['organization'],entities['organizations'])
                if key!='meetings':
                    self.assertIn(r['person'],entities['people'])
                    self.assertFalse((r['published_at'] or '').startswith('1899'))

    def test_empty_feeds(self):
        with self.assertRaises(ValueError):content.feed('speech','<rss/>')

    def test_sources(self):
        for k in data.codes:
            self.assertEqual(read(refresh.root/'catalog.json')[k]['source'],data.fred+data.codes[k])

    def test_private(self):
        for f in refresh.root.rglob('*.json'):
            self.assertNotRegex(f.read_text(),r'/Users/|Obsidian/|/private/|整理箱/')
