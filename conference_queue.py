"""Fetch the latest official transcript for local bilingual editing."""
from datetime import date
from pathlib import Path
import io,json,subprocess
from pypdf import PdfReader

root=Path('api/v1')
def extract(day):
    url='https://www.federalreserve.gov/mediacenter/files/FOMCpresconf'+day.replace('-','')+'.pdf'
    raw=subprocess.check_output(['curl','-fsSL','--proto','=https','--max-time','60','--retry','2',url])
    pages=[p.extract_text() for p in PdfReader(io.BytesIO(raw)).pages]
    d=date.fromisoformat(day)
    label=f'{d:%B} {d.day}, {d.year}'
    if len(pages)<3 or label not in pages[0] or 'Press Conference' not in pages[0] or any(len(p.strip())<50 for p in pages):
        raise ValueError('incomplete or mismatched transcript')
    return dict(date=day,url=url,pages=pages)

if __name__=='__main__':
    current=json.loads((root/'fed/conference.json').read_text())['date']
    queue=root/'content/pending_press.json'
    meetings=json.loads((root/'content/meetings.json').read_text()).values()
    days=sorted(m['date'] for m in meetings if current<m['date']<=date.today().isoformat() and m['documents'].get('conference'))
    if days:
        queue.write_text(json.dumps(extract(days[0]),ensure_ascii=False))
    elif queue.exists() and json.loads(queue.read_text())['date']<=current:
        queue.unlink()
