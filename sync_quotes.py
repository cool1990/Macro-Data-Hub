"""Read only explicitly selected numeric fields. Run locally from the Hub root."""
from datetime import date
from pathlib import Path
import json, re
from refresh import save, read, root

keys = ['下次会议EFFR','年底EFFR','明年底EFFR']
fields = ['next','year_end','next_year_end']

def extract(folder):
    quotes, dollar = {}, {}
    for path in sorted(folder.glob('宏观数据表_20??-??-??.md')):
        day = path.stem[-10:]
        if not '2026-10-05' <= day <= date.today().isoformat(): continue
        date.fromisoformat(day)
        daily = {}
        for line in path.read_text().splitlines():
            a = [x.strip() for x in line.split('|')]
            if len(a)<6 or not re.fullmatch(r'\d+(?:\.\d+)?%?',a[2]): continue
            v = float(a[2].rstrip('%'))
            if a[1]=='美元指数' and 50<v<200 and day>'2026-12-20':
                dollar[day]=v
            if a[1] in keys and 0<v<15 and re.fullmatch(r'20\d\d-\d\d-\d\d',a[4]) and '2026-10-05'<=a[4]<=day:
                date.fromisoformat(a[4])
                daily.setdefault(a[4],{})[a[1]]=v
        for d,row in daily.items():
            if len(row)==3: quotes.setdefault(d,[row[k] for k in keys])
    return quotes,dollar

def sync():
    quotes,dollar = extract(Path.home()/'Obsidian/整理箱/日更')
    if not quotes: raise ValueError('no complete quotes')
    rows = read(root/'expectations.json')
    known = {r['date'] for r in rows}
    rows.extend(dict(date=t,source='ZQ',**dict(zip(fields,v))) for t,v in quotes.items() if t not in known)
    rows.sort(key=lambda r:r['date'])
    save(root/'expectations.json',rows)
    catalog = read(root/'catalog.json')
    for key in fields:
        name = 'effr_'+key
        path = root/'series'/(name+'.json')
        obj = read(path)
        obj.update(points=[[r['date'],r[key]] for r in rows],end=rows[-1]['date'],count=len(rows))
        save(path,obj)
        catalog[name]={k:v for k,v in obj.items() if k!='points'}
    save(root/'catalog.json',catalog)
    dest = root/'dxy_observations.json'
    old = read(dest) if dest.exists() else {}
    save(dest,dict(sorted((dollar|old).items())))
    print('EFFR',len(rows),rows[-1]['date'],'DXY observation',max(dollar,default=None))

if __name__=='__main__': sync()
