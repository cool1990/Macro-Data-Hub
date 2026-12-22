import unittest
from hub import *
class Tests(unittest.TestCase):
    def test_quality(self):
        for pts in [[],[['2026-02-30',1]],[['2020-01-01',1]]*2,[['2020-01-01',float('nan')]]]:
            with self.assertRaises(ValueError):valid(pts)
    def test_series(self):
        for k,m in read(Path('api/v1/catalog.json')).items():
            p=read(Path('api/v1/series')/(k+'.json'))['points']
            valid(p)
            self.assertEqual(m['count']+m['missing'],len(p))
    def test_vintage(self):
        rows=read(Path('api/v1/vintages/payems_diff.json'))
        self.assertEqual([r for r in rows if r['cutoff']<'2023-07-25'][-1]['value'],209)
    def test_quotes(self):
        rows=read(Path('api/v1/expectations.json'))
        self.assertGreaterEqual(len(rows),54)
        self.assertTrue(all(r['source']!='Obsidian' for r in rows))
        for key in ('next','year_end','next_year_end'):
            self.assertEqual([[r['date'],r[key]] for r in rows],read(Path('api/v1/series/effr_'+key+'.json'))['points'])
    def test_api(self):
        for k,m in read(Path('api/v1/catalog.json')).items():
            p=read(Path('api/v1/series')/(k+'.json'))['points']
            valid(p)
            self.assertEqual(m['count'],sum(v is not None for t,v in p))
