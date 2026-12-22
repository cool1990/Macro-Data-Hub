"""Independent public-source collector. No paid credentials or private notes."""
import concurrent.futures as futures
from datetime import date,datetime
from email.utils import parsedate_to_datetime
from html import unescape
import json,re,subprocess
from pathlib import Path
from urllib.parse import urljoin,urlsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
DEST=ROOT.parent/'api/v1/fed/officials.json'
FED='https://www.federalreserve.gov'
ETZ=ZoneInfo('America/New_York')
sources={
 '理事会演讲':FED+'/feeds/speeches.xml',
 '国会证词':FED+'/feeds/testimony.xml',
 '理事会声明':FED+'/feeds/press_all.xml',
 '央行讲话库':'https://www.bis.org/doclist/cbspeeches.rss',
 'CNBC':'https://feeds.simplecast.com/VHAcgaw_',
 '纽约联储':'https://www.newyorkfed.org/',
 '达拉斯联储':'https://www.dallasfed.org/news/speeches/logan',
 '克利夫兰联储':'https://www.clevelandfed.org/president-and-ceo',
 '圣路易斯联储':'https://www.stlouisfed.org/from-the-president',
}
regional={
 '纽约联储':('John Williams',r'/newsevents/speeches/20\d\d/wil(\d{6})'),
 '达拉斯联储':('Lorie Logan',r'/news/speeches/logan/20\d\d/lkl(\d{6})'),
 '克利夫兰联储':('Beth Hammack',r'/collections/speeches/20\d\d/sp-20(\d{6})-[\w-]+'),
 '圣路易斯联储':('Alberto Musalem',r'/from-the-president/remarks/20\d\d/[\w-]+-([a-z]{3}-\d\d?-20\d\d)'),
}
def get(url):
 return subprocess.check_output(['curl','-fsSL','--retry','1','--max-time','20','--proto','=https',url],timeout=46).decode('utf-8-sig')
def clean(s):
 return ' '.join(unescape(re.sub('<[^>]+>',' ',s)).split())
def row(t,n,title,u,src,kind):
 date.fromisoformat(t[:10])
 if not n or not title or not u.startswith('https://') or urlsplit(u).hostname not in {urlsplit(sources[src]).hostname,'www.cnbc.com'}: raise ValueError('invalid article')
 return dict(time=t,name=n,title=title,url=u,source=src,kind=kind)
def collect(src):
 base=sources[src]; raw=get(base)
 if src in regional:
  name,pattern=regional[src]
  links=dict.fromkeys(re.findall('href="('+pattern+')"',raw))
  for link,stamp in list(links)[:6]:
   day=datetime.strptime(stamp,'%y%m%d' if stamp.isdigit() else '%b-%d-%Y').date()
   url=urljoin(base,link)
   article=get(url)
   if name.split()[-1] not in article:continue
   title=re.search(r'<title[^>]*>(.*?)</title>',article,re.S|re.I)
   if title:yield row(str(day),name,clean(title[1]),url,src,'采访' if 'interview' in link else '演讲')
 elif src=='CNBC':
  for item in re.findall(r'<item>(.*?)</item>',raw,re.S)[:100]:
   title=unescape(re.search('<title>(.*?)</title>',item,re.S)[1])
   name=re.search(r'(?:Fed (?:President|Governor|Chair) |Fed.s )([A-Z][a-z]+(?: [A-Z][a-z]+)?)',title)
   if not name:continue
   day=parsedate_to_datetime(re.search('<pubDate>(.*?)</pubDate>',item)[1]).astimezone(ETZ)
   for link in re.findall('href="(https://www.cnbc.com/[^"]+)"',item):
    if day.strftime('/%Y/%m/%d/') in link and name[1].split()[-1].lower() in link:
     yield row(str(day.date()),name[1],title,link,src,'采访');break
 else:
  for item in ET.fromstring(raw).iterfind('.//{*}item'):
   field=lambda k:item.findtext('{*}'+k) or ''
   u=field('link');title=field('title')
   if src=='央行讲话库':
    desc=field('description')
    if 'Federal Reserve Bank of' not in desc:continue
    day=re.search(r'(\d{1,2} [A-Z][a-z]+ 20\d\d)\.?$',desc)
    if day:yield row(str(datetime.strptime(day[1],'%d %B %Y').date()),field('creator'),title,u,src,'演讲')
    continue
   t=parsedate_to_datetime(field('pubDate')).astimezone(ETZ).strftime('%Y-%m-%d %H:%M')
   if src=='理事会声明':
    if not re.fullmatch(re.escape(FED)+r'/newsevents/pressreleases/(?:bcreg|other|monetary)\d{8}[a-z]\.htm',u):continue
    for path,n in re.findall(r'href="(/newsevents/pressreleases/\w+\.htm)">(?:<[^>]+>)*Statement by ([^<]+)',get(u)):
     if path.startswith(u[len(FED):-4]):yield row(t,clean(n),title,FED+path,src,'声明')
   elif u.startswith(FED+'/newsevents/'+('speech/' if src=='理事会演讲' else 'testimony/')):
    yield row(t,title.split(',')[0],title,u,src,'演讲' if src=='理事会演讲' else '证词')

def refresh():
 data=json.loads(DEST.read_text()) if DEST.exists() else {'items':[],'status':{}}
 rows={r['url']:r for r in data['items']}
 with futures.ThreadPoolExecutor(6) as pool:
  jobs={pool.submit(lambda s:list(collect(s)),s):s for s in sources}
  for job in futures.as_completed(jobs):
   src=jobs[job]
   try:
    batch=job.result()
    if not batch:raise ValueError('no matching items')
    rows.update({r['url']:r for r in batch})
    data['status'][src]='正常'
    print(src,len(batch))
   except Exception as e:
    print('::warning::',src,str(e)[:150]);data['status'][src]='未获取新记录，保留历史'
 direct={(r['time'][:10],r['name'].split()[-1]) for r in rows.values() if r['source'] in regional and r['kind']=='演讲'}
 data['items']=sorted([r for r in rows.values() if r['source']!='央行讲话库' or (r['time'][:10],r['name'].split()[-1]) not in direct],key=lambda r:(r['time'],r['url']),reverse=True)
 if len(data['items'])<12:raise ValueError('incomplete archive')
 tmp=DEST.with_suffix('.tmp')
 tmp.write_text(json.dumps(data,ensure_ascii=False,sort_keys=True,indent=2)+'\n')
 tmp.replace(DEST)
if __name__=='__main__':refresh()
