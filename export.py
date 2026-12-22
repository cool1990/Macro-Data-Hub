"""Build a reusable subset. Never publish local notes or full third-party price histories."""
from hub import Path,read,write,valid
import shutil

def export():
    base=Path('bundle')
    api=Path('.cache/legacy-preview')
    metadata=read(base/'catalog.json')
    ids='pce_core_yoy cpi_core_yoy unrate payems_diff payems_ma3 dgs2 dgs10 t10y2y dff fedfunds fred_effr fred_walcl fred_wdtgal fred_rrpontsyd fred_wrbwfrbl fred_sofr fred_iorb effr_next effr_year_end effr_next_year_end'.split()
    if any(r['source']=='Obsidian' for r in read(base/'expectations/quotes.json')):
        raise ValueError('Use a public-source build for API exports')
    index={}
    for k in ids:
        data=read(base/'series'/(k+'.json'))
        if k in ('dgs2','dgs10','t10y2y'):
            extra=read(base/'series'/('fred_'+k+'.json'))
            add=[r for r in extra['points'] if r[0]>data['end']]
            if add:
                data['points']+=add
                data['extended_from']=add[0][0]
                data['extension_source']=extra['source']
                data.update(end=add[-1][0],count=data['count']+len(add))
        valid(data['points'])
        path=api/'series'/(k+'.json')
        if path.exists() and read(path)['end']>data['end']:raise ValueError(k+' regressed')
        write(path,data)
        index[k]={a:b for a,b in data.items() if a!='points'}
    for p in (base/'vintages').glob('*.json'):
        write(api/'vintages'/p.name,read(p))
    write(api/'catalog.json',index)
    write(api/'expectations.json',read(base/'expectations/quotes.json'))

if __name__=='__main__':export()
