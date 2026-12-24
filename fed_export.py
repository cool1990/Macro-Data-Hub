"""Build the Fed application's versioned, checksummed public data package."""
import hashlib, json, sys
from datetime import date
from pathlib import Path
from collectors.data import get, parse, fred, prior

sys.path.insert(0, str(Path(__file__).resolve().parent/'fed/scripts'))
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
    update_dollar(market,status)
    write(root/'sources.json',status)
    market['asof'] = date.today().isoformat()

def update_dollar(market,status):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    rows = market['charts']['usd'][0]
    values = dict(rows)
    snapshots = read(api/'dxy_observations.json')
    for t,v in snapshots.items():
        if t>rows[-1][0] and 50<v<200: values[t]=v
    source = 'observation' if max(values) in snapshots else 'retained'
    try:
        chart = json.loads(get('https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB?interval=1d&range=6mo'))['chart']['result'][0]
        if chart['meta']['symbol']!='DX-Y.NYB': raise ValueError('wrong symbol')
        ny = ZoneInfo('America/New_York')
        daily = {}
        for ts,v in zip(chart['timestamp'],chart['indicators']['quote'][0]['close'],strict=True):
            day = datetime.fromtimestamp(ts,ny).date()
            if day<datetime.now(ny).date() and v and 50<v<200:
                daily[day.isoformat()] = round(v,4)
        if len(daily)>=62 and max(daily)>=max(values):
            values = daily
            source = 'Yahoo DX-Y.NYB'
    except Exception as exc:
        print('::warning::DXY',str(exc)[:100])
    market['charts']['usd'][0] = sorted(values.items())[-62:]
    status['usd0'] = ['DXY',max(values),source]

def build(live):
    conference = read(root/'conference.json')
    press_date = conference['date']
    date.fromisoformat(press_date)
    rows = read(root/'press.json')
    starts = [a for a,b,c in conference['exchanges']]
    cuts = conference['cuts']
    if not (cuts[0]==0 and cuts[-1]==starts[0] and cuts==sorted(set(cuts))
            and all(a<=b<c<end for (a,b,c),end in zip(conference['exchanges'],starts[1:]+[len(rows)]))
            and all(en.strip() and zh.strip() for en,zh in rows)):
        raise ValueError('invalid bilingual conference')
    market = read(root/'market.json')
    meetings = read(minutes.MEETINGS)
    directory = read(api/'content/meetings.json')
    if live:
        if '--content' in sys.argv:
            status = read(root/'sources.json')
            if max(read(api/'dxy_observations.json'),default='') > market['charts']['usd'][0][-1][0]:
                update_dollar(market,status)
                write(root/'sources.json',status)
            budget = 0
        else:
            update_market(market)
            budget = 12
        retries = root/'minutes_retry.json'
        failed = read(retries) if retries.exists() else {}
        from datetime import timedelta
        for m in reversed(meetings):
            day = m['end']
            url = directory.get('fomc-'+day,{}).get('documents',{}).get('minutes')
            if m.get('has_minutes_text'): continue
            if not url and day<'2021-01-01' and budget:
                if failed.get(day,'')>date.today().isoformat(): continue
                url = next((p['url'] for p in m.get('documents',[]) if p['type']=='minutes' and p['url'].endswith('.htm')),None)
                if url: budget -= 1
            if not url: continue
            if url != 'https://www.federalreserve.gov/monetarypolicy/fomcminutes'+day.replace('-','')+'.htm': continue
            try:
                state, body, release = minutes.usable(m,200,get(url))
                if state!='ok': raise ValueError(state)
                path = minutes.DOCS/(m['id']+'.json')
                if path.exists() and read(path)['texts'].get('minutes'): continue
                minutes.store(m,url,body,release)
                failed.pop(day,None)
            except Exception as e:
                failed[day]=(date.today()+timedelta(days=7)).isoformat()
                print('::warning::minutes',day,str(e)[:100])
        write(retries,failed)
        write(minutes.MEETINGS,meetings)
    market['minutes'] = directory.get('fomc-'+press_date,{}).get('documents',{}).get('minutes','')
    for key,slot,index in [('dgs2','effr',3),('dgs10','yields',0),('t10y2y','curve',0)]:
        path = root/'history/indicators'/(key+'.json')
        indicator = read(path)
        series = points(key)
        if any(v is not None and series.get(t) is None for t,v in indicator['points']):
            raise ValueError('missing Treasury observations: '+key)
        indicator['points'] = sorted(series.items())
        write(path,indicator)
        market['charts'][slot][index] = [(t,v) for t,v in indicator['points'] if v is not None][-62:]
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
    meta_path = root/'history/meta.json'
    meta = read(meta_path)
    events = read(root/'history/events.json')
    actions = [e for e in events if e['kind']=='action']
    matched = sum(bool(e.get('meeting_id')) for e in actions)
    coverage = meta['coverage']
    coverage.update(meeting_count=len(meetings),event_count=len(events),matched_actions=matched,
                    unmatched_actions=len(actions)-matched,statement_text=counts['statement'],minutes_text=counts['minutes'])
    for year,row in coverage['years'].items():
        group = [m for m in meetings if m['end'].startswith(year+'-')]
        row.update(meetings=len(group),verified=sum(m.get('decision_status')=='verified' for m in group),
                   statements=sum(bool(docs.get(m['id'],{}).get('statement')) for m in group),
                   minutes=sum(bool(docs.get(m['id'],{}).get('minutes')) for m in group))
    write(meta_path,meta)
    files = {str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(root.rglob('*.json')) if p!=root/'package.json'}
    # Generated transport only. Canonical records remain in their own files.
    import gzip
    initial = ['market','press','conference','officials','notes','vintages','summaries',
               'statementTranslations','history/indicators','history/meta','history/target',
               'history/dff','history/premeeting-macro','history/events','history/meetings',
               'history/recessions','history/chairs','history/fedfunds','history/fomc-calendar']
    initial.extend('history/indicators/'+k for k in ('pce_core_yoy','cpi_core_yoy','unrate','payems_diff','sp500'))
    payload = {k+'.json':read(root/(k+'.json')) for k in initial}
    binary = gzip.compress(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode(),mtime=0)
    (root/'startup.gz').write_bytes(binary)
    write(root/'package.json',dict(version=1,startup=hashlib.sha256(binary).hexdigest(),press_date=press_date,counts=counts,files=files))
    print(counts)

if __name__=='__main__': build('--offline' not in sys.argv)
