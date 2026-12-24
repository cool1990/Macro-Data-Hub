import unittest
from fed_export import read,root,points
from lib.fed_parse import parse_calendar

class Integrity(unittest.TestCase):
    def test_calendar(self):
        html='<h4>2023 FOMC Meetings</h4><div class="fomc-meeting"><div class="fomc-meeting__month"><strong>Jan/Feb</strong></div><div class="fomc-meeting__date">31-1</div>'
        m,=parse_calendar(html,'https://www.federalreserve.gov/')
        self.assertEqual((m['start'],m['end']),('2023-01-31','2023-02-01'))
        h=root/'history'
        for day in ('2023-02-01','2023-11-01','2024-05-01'):
            row,=[m for m in read(h/'meetings.json') if m['end']==day]
            e,=[x for x in read(h/'events.json') if x.get('meeting_id')==day]
            self.assertEqual(row['event_id'],e['id'])
            self.assertTrue(read(h/'docs'/(day+'.json'))['texts']['minutes'])

    def test_rates(self):
        for key in ('dgs2','dgs10','t10y2y'):
            self.assertEqual(points(key),dict(read(root/'history/indicators'/(key+'.json'))['points']))
