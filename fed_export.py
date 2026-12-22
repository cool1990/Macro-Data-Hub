"""Build the Fed application's versioned, checksummed public data package."""
import hashlib, json, sys
from datetime import date
from pathlib import Path
from collectors.data import get, parse, fred, prior

sys.path.insert(0, 'fed/scripts')
import import_minutes as minutes

api = Path('api/v1')
root = api/'fed'
def read(path):
    return json.loads(path.read_text())

def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':'))+'\n')

def points(key):
    return dict(read(api/'series'/f'{key}.json')['points'])

def update_market(market):
    sources = {'effr2':'fred_effr','effr3':'dgs2','yields0':'dgs10','curve0':'t10y2y',
               'unrate0':'unrate','core_cpi1':'cpi_core_yoy','core_pce1':'pce_core_yoy',
               'nfp0':'payems_diff','nfp1':'payems_ma3','reserves_lv0':'fred_wrbwfrbl',
               'sofr_iorb0':'fred_sofr','yields1':'DFII10','nfci0':'NFCI','hy0':'BAMLH0A0HYM2',
               'hy1':'BAMLC0A0CM','expect0':'T5YIFR','claims0':'IC4WSA','real_pce0':'PCEC96',
               'ahe0':'CES0500000003','gdp_q0':'GDPC1'}
    status = {}
    iorb = points('fred_iorb')
    for slot, key in sources.items():
        rows = market['charts'][slot[:-1]]
        i = int(slot[-1])
        try:
            data = points(key) if key.islower() else parse(key, get(fred+key))
            out = []
            for t,v in sorted(data.items())[-100:]:
                if v is None: continue
                if slot == 'sofr_iorb0':
                    if iorb.get(t) is None: continue
                    v = (v-iorb[t])*100
                if slot in ('claims0','reserves_lv0'): v /= 1000
                if key in ('GDPC1','PCEC96','CES0500000003'):
                    quarterly = key=='GDPC1'
                    base = data.get(prior(t,3 if quarterly else 12))
                    if not base: continue
                    v = ((v/base)**(4 if quarterly else 1)-1)*100
                out.append([t,round(v,6)])
            if len(out)<len(rows[i]) or out[-1][0]<rows[i][-1][0]:
                raise ValueError('short or regressed')
            rows[i] = out[-62:]
            status[slot] = [key,out[-1][0]]
        except Exception as e:
            print('::warning::',key,str(e)[:120])
            status[slot] = [key,rows[i][-1][0],'retained']
    status['usd0'] = ['DXY',market['charts']['usd'][0][-1][0],'archive']
    write(root/'sources.json',status)
    market['asof'] = date.today().isoformat()

def build(live):
    market = read(root/'market.json')
    meetings = read(minutes.MEETINGS)
    directory = read(api/'content/meetings.json')
    if live:
        update_market(market)
        for m in meetings:
            day = m['end']
            url = directory.get('fomc-'+day,{}).get('documents',{}).get('minutes')
            if not url or m.get('has_minutes_text'): continue
            if url != 'https://www.federalreserve.gov/monetarypolicy/fomcminutes'+day.replace('-','')+'.htm': continue
            try:
                state, body, release = minutes.usable(m,200,get(url))
                if state!='ok': raise ValueError(state)
                minutes.store(m,url,body,release)
            except Exception as e:
                print('::warning::minutes',day,str(e)[:100])
        write(minutes.MEETINGS,meetings)
    market['minutes'] = directory.get('fomc-2026-12-09',{}).get('documents',{}).get('minutes',market['minutes'])
    hist = {d:v for d,*v in market['hist']}
    for q in read(api/'expectations.json'):
        hist[q['date']] = [q[k] for k in ('next','year_end','next_year_end')]
    market['hist'] = [[t,*v] for t,v in sorted(hist.items())]
    write(root/'market.json',market)
    write(root/'vintages.json',{k:read(api/'vintages'/f'{v}.json') for k,v in
        dict(cpi='cpi_core_yoy',pce='pce_core_yoy',unrate='unrate',payems_diff='payems_diff').items()})
    docs = {p.stem:read(p)['texts'] for p in minutes.DOCS.glob('*.json')}
    counts = {k:sum(bool(v.get(k)) for v in docs.values()) for k in ('statement','minutes')}
    counts.update(meetings=len(meetings),summaries=len(read(root/'summaries.json')),
                  officials=len(read(root/'officials.json')['items']),press_pairs=len(read(root/'press.json')))
    files = {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(root.rglob('*.json')) if p!=root/'package.json'}
    write(root/'package.json',dict(version=1,press_date='2026-12-09',counts=counts,files=files))
    print(counts)

if __name__=='__main__': build('--offline' not in sys.argv)
