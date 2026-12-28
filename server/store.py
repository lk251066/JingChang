from contextlib import contextmanager
import sqlite3
from pathlib import Path
import json, os, time, uuid


BASE = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("JINGCHANG_DATA", BASE / "data")).resolve()
SOURCE = DATA / "projects"
DB = DATA / "jingchang.sqlite"
CACHE = DATA/"preview"

def uid():
    return uuid.uuid4().hex

def js(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

@contextmanager
def db():
    con = sqlite3.connect(DB, timeout=12)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()

def all_rows(sql,*args):
    with db() as c:
        return [dict(i) for i in c.execute(sql,args)]

def one(sql,*args):
    with db() as c:
        data=c.execute(sql,args).fetchone()
        if not data:
            raise ValueError("找不到对应的项目、任务或素材")
        return dict(data)

def project(pid):
    return one("select * from projects where id=?",pid)

def asset(aid,pid=None):
    r=one("select * from assets where id=?",aid)
    if pid and r['project']!=pid:
        raise ValueError("素材不属于当前项目")
    path=Path(r["path"]).resolve()
    if not path.is_file() or not path.is_relative_to(DATA.resolve()):
        raise ValueError("本地原文件已移动或不可用")
    return r

def public(r):
    i=r['id']
    return {**{k:v for k,v in r.items() if k not in ('path','project','rank')},
            'url':f'/media/{i}', 'thumb':f'/thumb/{i}'}

def add_file(pid,path,name,category,source='',focus=0,aid=None,rank=0):
    from .media import inspect_file
    path=Path(path).resolve(strict=True)
    if not path.is_relative_to(DATA.resolve()):
        raise ValueError("文件不在项目目录内")
    m=inspect_file(path)
    aid=aid or uid()
    with db() as c:
        c.execute('insert or ignore into assets values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (aid,pid,str(path),name,m['kind'],category,m['width'],m['height'],m['duration'],m['fps'],source,time.time(),focus,rank))
    return public(asset(aid))

def list_assets(pid):
    return [public(a) for a in all_rows('select * from assets where project=? order by rank,created desc',pid)]

def init():
    CACHE.mkdir(parents=True,exist_ok=True)
    with db() as c:
        c.executescript("""
        pragma journal_mode=WAL;
        create table if not exists projects(id text primary key,name text,created real);
        create table if not exists prefs(key text primary key,val text);
        create table if not exists assets(id text primary key,project text,path text,name text,kind text,category text,width int,height int,duration real,fps real,source text,created real,focus real,rank int);
        create table if not exists prompts(project text,id text,title text,text text,category text,updated real,primary key(project,id));
        create table if not exists jobs(id text primary key,project text,provider text,label text,spec text,status text,progress int,message text,price real,receipt text,results text,created real,updated real);
        create index if not exists job_project on jobs(project,created desc);
        """)
    if not all_rows("select id from projects"):
        with db() as c:
            c.execute("insert into projects values(?,?,?)",('default','我的第一部短片',time.time()))
