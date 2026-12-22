from datetime import date
import csv,io,json,math,subprocess
from functools import lru_cache

codes=dict(pce_core_yoy='PCEPILFE',cpi_core_yoy='CPILFESL',payems_diff='PAYEMS',payems_ma3='PAYEMS',
           unrate='UNRATE',dgs2='DGS2',dgs10='DGS10',t10y2y='T10Y2Y',fedfunds='FEDFUNDS',dff='DFF')
codes.update({'fred_'+s.lower():s for s in 'EFFR WALCL WDTGAL RRPONTSYD WRBWFRBL SOFR IORB'.split()})
fred='https://fred.stlouisfed.org/graph/fredgraph.csv?id='
ny='https://markets.newyorkfed.org/api/rates/'

@lru_cache(None)
def get(url):
    return subprocess.check_output(['curl','-fsSL','--proto','=https','--max-time','45','--retry','2',url],timeout=145).decode('utf-8-sig')

def prior(t,n):
    d=date.fromisoformat(t)
    y,m=divmod(d.year*12+d.month-1-n,12)
    return date(y,m+1,1).isoformat()

def derive(key,t,values):
    v=values[t]
    if v is None:return None
    if key.endswith('_yoy'):
        base=values.get(prior(t,12))
        return round(100*(v/base-1),6) if base else None
    if key.startswith('payems_'):
        n=3 if key.endswith('ma3') else 1
        if any(values.get(prior(t,i)) is None for i in range(1,n+1)):return None
        return round((v-values[prior(t,n)])/n,6)
    return v

def parse(code,text):
    r=csv.reader(io.StringIO(text))
    if next(r)!=['observation_date',code]:raise ValueError('unexpected series header')
    result={}
    for t,v in r:
        if t in result or date.fromisoformat(t)>date.today():raise ValueError('duplicate or future date')
        value=float(v) if v not in ('','.') else None
        if value is not None and not math.isfinite(value):raise ValueError('nonfinite')
        result[t]=value
    return result

def update(old):
    k=old['id']
    code=codes[k]
    values=parse(code,get(fred+code))
    points=dict(old['points'])
    new={t:derive(k,t,values) for t in values if k!='dff' or date.fromisoformat(t).weekday()<5}
    if any(v is not None and new.get(t) is None for t,v in points.items()):
        raise ValueError('history truncated')
    changed=sum(v is not None and abs(new[t]-v)>0.00001 for t,v in points.items())
    if changed>max(12,old['count']*.35):raise ValueError('large revisions require review')
    points.update(new)
    days=sorted(t for t,v in points.items() if v is not None)
    if days[-1]<old['end']:raise ValueError('regression')
    if code in ('EFFR','SOFR'):
        path='unsecured/effr' if code=='EFFR' else 'secured/sofr'
        rates=json.loads(get(ny+path+'/last/5.json'))['refRates']
        if not rates or any(r['type']!=code or points.get(r['effectiveDate'])!=r['percentRate'] for r in rates):
            raise ValueError('NY Fed mismatch')
    if k=='unrate' and not 0<=points[days[-1]]<=100:raise ValueError('unemployment range')
    meta={a:b for a,b in old.items() if a not in ('points','extension_source','extended_from','upstream_ok')}
    meta.update(source=fred+code,start=days[0],end=days[-1],count=len(days),missing=len(points)-len(days))
    return dict(**meta,points=sorted(points.items())),changed
