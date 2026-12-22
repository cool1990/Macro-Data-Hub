import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
from sync_quotes import extract
import fed_export as f

class Updates(unittest.TestCase):
    def test_whitelist(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'宏观数据表_2026-12-21.md'
            path.write_text('|下次会议EFFR|4.35|x|2026-12-21|x|private|\n|年底EFFR|4.17|x|2026-12-21|x|\n|美元指数|106.14|x|x|x|')
            self.assertEqual(extract(Path(folder)),({}, {'2026-12-21':106.14}))
            path.write_text(path.read_text()+'\n|明年底EFFR|4.69|x|2026-12-21|x|')
            self.assertEqual(extract(Path(folder))[0],{'2026-12-21':[4.35,4.17,4.69]})

    @patch('fed_export.get',return_value='{}')
    @patch('fed_export.read',return_value={'2026-12-21':106.14})
    def test_dollar_fallback(self,*args):
        m={'charts':{'usd':[[['2026-12-22',107]]]}}
        f.update_dollar(m,{})
        self.assertEqual(m['charts']['usd'][0][-1],('2026-12-22',107))
