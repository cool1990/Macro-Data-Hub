import re
from datetime import date
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree
from .data import get
base='https://www.federalreserve.gov'
calendar=base+'/monetarypolicy/fomccalendars.htm'

def events(html):
    html=re.sub('<!--.*?-->','',html,flags=re.S)
    result={}
    for path,kind,stamp in re.findall(r'href="(/(?:newsevents/pressreleases|monetarypolicy)/(monetary|fomcminutes|fomcpresconf|fomcpressconf|fomcprojtabl)(\d{8})a?\.htm)"',html):
        day=date.fromisoformat(stamp).isoformat()
        key='fomc-'+day
        typ={'monetary':'statement','fomcminutes':'minutes','fomcprojtabl':'sep'}.get(kind,'conference')
        result.setdefault(key,dict(id=key,date=day,organization='us.fomc',documents={}))['documents'][typ]=base+path
    return {k:v for k,v in result.items() if 'statement' in v['documents']}

def feed(kind,text):
    result={}
    for item in ElementTree.fromstring(text).findall('./channel/item'):
        url=item.findtext('link','')
        m=re.fullmatch(re.escape(base)+'/newsevents/'+kind+r'/([a-z]+)(\d{8})[a-z]\.htm',url)
        if not m:continue
        title=item.findtext('title')
        if not title:raise ValueError('empty title')
        key=kind+'-'+url.split('/')[-1][:-4]
        person=m[1]
        name=title.split(',')[0]
        if person not in name.lower():name=person.title()
        event=date.fromisoformat(m[2])
        stamp=parsedate_to_datetime(item.findtext('pubDate'))
        result[key]=dict(id=key,organization='us.frb',person='us.frb.'+person,name=name,
            title=title,url=url,event_date=date.fromisoformat(m[2]).isoformat(),
            published_at=stamp.isoformat() if abs((stamp.date()-event).days)<=7 else None)
    if not result:raise ValueError('empty feed')
    return result

def collect(kind):
    if kind=='meetings':
        items=events(get(calendar))
        if len(items)<8:raise ValueError('calendar incomplete')
        return items
    return feed(kind,get(base+'/feeds/'+('speeches' if kind=='speech' else 'testimony')+'.xml'))
