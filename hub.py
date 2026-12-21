"""Build with Python 3.11+. Inputs are read as data, never imported as code."""
import ast,csv,json,math,re,sys,statistics,shutil
from datetime import date
from pathlib import Path

def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))

def write(p,data):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n')

def valid(points):
    prev=''
    for t,v in points:
        if date.fromisoformat(t).isoformat()!=t or t<=prev: raise ValueError(t)
        if v is not None and (type(v) not in (float,int) or not math.isfinite(v)): raise ValueError(t)
        prev=t
    if not any(v is not None for t,v in points): raise ValueError('empty series')

def freq(p):
    days=[date.fromisoformat(t) for t,v in p]
    if len(days)<3:return 'irregular'
    gap=statistics.median((b-a).days for a,b in zip(days,days[1:]))
    return {1:'daily',7:'weekly',30:'monthly',31:'monthly',90:'quarterly',91:'quarterly',92:'quarterly',365:'annual',366:'annual'}.get(round(gap),'irregular')

def notes(folder):
    keys=['下次会议EFFR','年底EFFR','明年底EFFR']
    out={}
    for f in sorted(folder.glob('宏观数据表_20??-??-??.md')):
        daily={}
        for line in f.read_text().splitlines():
            a=[v.strip() for v in line.split('|')]
            if len(a)<6 or a[1] not in keys or not re.fullmatch(r'20\d\d-\d\d-\d\d',a[4]):continue
            t=date.fromisoformat(a[4]).isoformat()
            if not '2026-10-02'<=t<=min(f.stem[-10:],date.today().isoformat()):continue
            try:v=float(a[2].rstrip('%'))
            except ValueError:continue
            if 0<=v<15:daily.setdefault(t,{})[a[1]]=v
        for t,d in daily.items():
            if len(d)==3:out[t]=[d[k] for k in keys]
    if not out:raise ValueError('No complete EFFR quotes')
    return out

def build(fed,inv,local=None):
    F=fed/'public/data'
    D=inv/'data/macro'
    dash=read(D/'dashboard.json')
    dest=Path('bundle')
    tmp=Path('.cache/staging')
    if tmp.exists():shutil.rmtree(tmp)
    catalog={}
    old=read(Path('catalog.json')) if Path('catalog.json').exists() else {}
    def add(key,name,unit,group,src,p,frequency=None,**detail):
        if key in catalog or not re.fullmatch('[a-z0-9_]+',key):raise ValueError(key)
        valid(p)
        dates=[t for t,v in p if v is not None]
        info=dict(id=key,name=name,unit=unit,group=group,source=src,frequency=frequency or freq(p),
                  start=dates[0],end=dates[-1],count=len(dates),missing=len(p)-len(dates),**detail)
        catalog[key]=info
        write(tmp/'series'/(key+'.json'),dict(**info,points=p))
    for m in read(F/'indicators.json'):
        k=m['id']
        group='financial' if k in ('dgs2','dgs10','sp500','nfci','t10y2y') else 'economic'
        add(k,m['name'],m['unit'],group,'fed-policy-explorer/'+m['series'],read(F/'indicators'/(k+'.json'))['points'],m['frequency'],method=m['transform'])
    for k,label,f in [('dff','联邦基金有效利率（日）','daily'),('fedfunds','联邦基金有效利率（月）','monthly')]:
        add(k,label,'%','policy','fed-policy-explorer/'+k,read(F/(k+'.json'))['points'],f)
    for k,p in read(F/'target.json').items():
        if isinstance(p,list):add('target_'+k,'政策目标 '+k,'%','policy','fed-policy-explorer/target',p,'daily')
    registry=ast.literal_eval(ast.parse((inv/'pipeline/macro/indicators.py').read_text()).body[-1].value)
    registry['VIXCLS']=('VIX','点','日')
    for code,(name,unit,f) in registry.items():
        path=inv/'data/raw/fred'/(code+'.csv')
        p=[[r['date'],float(r['value'])] for r in csv.DictReader(path.open()) if r['value'] not in ('','.')]
        group='economic'
        if code in 'WALCL WDTGAL RRPONTSYD WCURCIR WRBWFRBL SOFR IORB IOER'.split():group='liquidity'
        if code.startswith(('BAML','DGS','DFII','T10Y','VIX','NFCI')):group='financial'
        if code.startswith(('EFFR','DFED','FEDTAR')):group='policy'
        add('fred_'+code.lower(),name,unit,group,'Invest_Dashboard_V2/FRED/'+code,p,{'日':'daily','月':'monthly','季':'quarterly','周三':'weekly','周':'weekly','年':'annual'}.get(f,'irregular'),upstream_ok=dash['status']['series'].get(code,{}).get('ok'))
    classes={k:s['key'] for s in dash['sections'] for g in s['groups'] for k in g['charts']}
    mapping=read(Path('mapping.json')) if Path('mapping.json').exists() else {}
    for k,c in dash['charts'].items():
        if c['kind']=='path':
            write(tmp/'reference'/(k+'.json'),c)
            continue
        labels=mapping.setdefault(k,[s['name'] for s in c['series']])
        group={'growth':'economic','inflation':'economic'}.get(classes[k],classes[k])
        if k in ('nfci','hy','usd','yields','curve','mortgage'):group='financial'
        for s in c['series']:
            key='dash_'+k+'_'+str(labels.index(s['name'])+1)
            add(key,c['title']+' · '+s['name'],c['unit'],group,'Invest_Dashboard_V2/'+k,s['data'],method=c.get('note',''))
    for k,rows in read(fed/'src/lib/vintages.json').items():
        key={'cpi':'cpi_core_yoy','pce':'pce_core_yoy'}.get(k,k)
        info=catalog[key]
        p=[[r['cutoff'],r['value']] for r in rows]
        if any(r['period']>r['cutoff'][:7] for r in rows):raise ValueError(key)
        add('vintage_'+key,info['name']+' · 当时值',info['unit'],'vintage','fed-policy-explorer/ALFRED',p,'release',date_role='version_date')
        write(tmp/'vintages'/(key+'.json'),rows)
    hist={t:v for t,*v in read(fed/'src/market.json')['hist']}
    source={t:'fed-policy-explorer' for t in hist}
    if local:
        for t,v in notes(local).items():
            hist[t]=v
            source[t]='Obsidian'
    if any(len(v)!=3 or not all(0<=n<15 for n in v) for v in hist.values()):raise ValueError('invalid triplet')
    for i,key in enumerate(['next','year_end','next_year_end']):
        add('effr_'+key,['下次会议后','今年底','明年底'][i]+'隐含 EFFR','%','expectations','ZQ',[[t,v[i]] for t,v in sorted(hist.items())],'trading_day',date_role='quote_date')
    write(tmp/'expectations/quotes.json',[dict(date=t,source=source[t],next=v[0],year_end=v[1],next_year_end=v[2]) for t,v in sorted(hist.items())])
    archive=[]
    for r in csv.DictReader((D/'effr_expectations.csv').open()):
        archive.append(dict(record_date=r['date'],quote_date=r['obs_date'] or None,key=r['series_id'],value=float(r['value']),method='ZQ' if 'ZQ' in r['remark'] else 'legacy'))
    write(tmp/'expectations/source_records.json',archive)
    report=[]
    def points(k):
        return {t:v for t,v in read(tmp/'series'/(k+'.json'))['points'] if v is not None}
    for main,others in read(Path('aliases.json')).items():
        primary=points(main)
        for k in others:
            if k not in catalog:continue
            alt=points(k)
            overlap=sorted(primary.keys() & alt.keys())
            diff=[t for t in overlap if abs(primary[t]-alt[t])>0.005001]
            report.append(dict(primary=main,alternate=k,common_dates=len(overlap),different=len(diff),
                               last_difference=diff[-1] if diff else None,primary_end=max(primary),alternate_end=max(alt)))
    write(tmp/'comparison.json',report)
    for k,m in old.items():
        n=catalog[k]
        if n['unit']!=m['unit'] or n['end']<m['end'] or n['count']<m['count']*.95:raise ValueError('regression '+k)
    write(tmp/'catalog.json',catalog)
    with (tmp/'inventory.csv').open('w',encoding='utf-8-sig') as stream:
        w=csv.DictWriter(stream,fieldnames='id name group frequency unit source start end count missing'.split(),extrasaction='ignore')
        w.writeheader();w.writerows(catalog.values())
    if dest.exists():shutil.rmtree(dest)
    tmp.rename(dest)
    write(Path('mapping.json'),mapping)
    shutil.copy(dest/'catalog.json','catalog.json')
    shutil.copy(dest/'inventory.csv','inventory.csv')
    shutil.copy(dest/'comparison.json','comparison.json')
    print(len(catalog),sum(m['count'] for m in catalog.values()),len(hist),min(hist),max(hist))

if __name__=='__main__':build(*map(Path,sys.argv[1:]))
