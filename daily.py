"""Run from a trusted local checkout. Never execute scripts from the download."""
import os, subprocess, tempfile
import sync_quotes

def run(*args):
    subprocess.run(args,check=True,timeout=1800)

def publish(paths,message):
    run('git','add','--',*paths)
    if subprocess.run(['git','diff','--cached','--quiet']).returncode==1:
        run('git','-c','user.name=cool1990','-c','user.email=131864254+cool1990@users.noreply.github.com','commit','-qm',message)
        run('git','push','origin','HEAD:main')

def daily():
    run('git','clone','-q','--depth=1','-b','main','git@github.com:cool1990/Macro-Data-Hub.git','hub')
    os.chdir('hub')
    sync_quotes.sync()
    publish(['api/v1/'+p+'.json' for p in ['catalog','expectations','dxy_observations','series/effr_next','series/effr_year_end','series/effr_next_year_end']],'同步公开利率预期与美元指数')

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        daily()
