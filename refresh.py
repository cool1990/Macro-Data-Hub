from pathlib import Path
from datetime import datetime,timezone,date
from concurrent.futures import ThreadPoolExecutor
import json,sys
from collectors import alfred,content,data
from hub import read,write,valid

root=Path('api/v1')
def save(path,obj):
    temp=path.with_suffix('.tmp')
    write(temp,obj)
    temp.replace(path)

def task(key):
    if key.startswith('content/'):
        kind=key.split('/')[1]
        path=root/(key+'.json')
        old=read(path) if path.exists() else {}
        batch=content.collect(kind)
        if kind=='meetings':
            if old and max(batch)<max(old):raise ValueError('calendar regression')
            for k,v in batch.items():
                v['documents']={**old.get(k,{}).get('documents',{}),**v['documents']}
        old.update(batch)
        save(path,dict(sorted(old.items())))
        return dict(count=len(old),received=len(batch))
    if key.startswith('vintages/'):
        path=root/(key+'.json')
        name=key.split('/')[1]
        rows=alfred.download(data.codes[name])
        valid([(r['cutoff'],r['value']) for r in rows])
        new={r['cutoff']:r for r in rows}
        if any(r['cutoff'] not in new or (r['value'] is not None and new[r['cutoff']]['value'] is None) for r in read(path)):
            raise ValueError('lost vintage')
        save(path,rows)
        return dict(count=len(rows),end=rows[-1]['cutoff'])
    path=root/'series'/(key+'.json')
    obj,n=data.update(read(path))
    valid(obj['points'])
    save(path,obj)
    return dict(count=obj['count'],end=obj['end'],revised=n)

def run(key):
    try:
        result=task(key)
        return dict(status='ok',**result)
    except Exception as exc:
        print('::warning::',key,type(exc).__name__,str(exc)[:100])
        return dict(status='retained',error=type(exc).__name__)

def main():
    keys=list(data.codes)+['content/'+k for k in ('meetings','speech','testimony')]
    keys+=['vintages/'+k for k in ('payems_diff','pce_core_yoy','cpi_core_yoy','unrate')]
    light = '--content' in sys.argv
    if light: keys=[k for k in keys if k.startswith('content/')]
    with ThreadPoolExecutor(4) as pool:results=dict(zip(keys,pool.map(run,keys)))
    if light:
        results={**read(root/'status.json')['sources'],**results}
    catalog=read(root/'catalog.json')
    for key in data.codes:
        item=read(root/'series'/(key+'.json'))
        del item['points']
        catalog[key]=item
    save(root/'catalog.json',catalog)
    people={r['person']:r['name'] for k in ('speech','testimony') for r in read(root/'content'/(k+'.json')).values()}
    save(root/'content/entities.json',dict(organizations={'us.frb':'Federal Reserve Board','us.fomc':'Federal Open Market Committee'},people=people))
    now=datetime.now(timezone.utc).isoformat(timespec='seconds')
    report=dict(checked_at=now,sources=results,manual={'effr_expectations':read(root/'expectations.json')[-1]['date']})
    save(root/'status.json',report)
    print(json.dumps(report))
    if not any(v['status']=='ok' for v in results.values()):sys.exit(1)
if __name__=='__main__':main()
