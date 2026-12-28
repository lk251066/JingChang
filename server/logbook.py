"""项目进度与证据。每次操作保存独立快照，历史导入和实时操作分开标识。"""
from . import store as s
import json, time

STAGES=['策划','设定','分镜','生成','审片','剪辑','交付']
def paused(pid):
    return bool(s.all_rows("select 1 from prefs where key=? and val='1'", 'pause:'+pid))

def emit(pid,actor,stage,title,note='',inputs=(),outputs=(),text='',params=None,status='完成',job='',when=None,connection=None):
    if stage not in STAGES:
        raise ValueError('请选择有效阶段')
    payload=dict(inputs=list(inputs),outputs=list(outputs),text=text,params=params or {},status=status,job=job)
    args=(pid,actor,stage,title,note,s.js(payload),when or time.time())
    sql="insert into events(project,actor,stage,title,note,details,created) values(?,?,?,?,?,?,?)"
    if connection is not None:
        return connection.execute(sql,args).lastrowid
    with s.db() as c:
        return c.execute(sql,args).lastrowid

def list_events(pid):
    rows=s.all_rows("select * from events where project=? order by seq desc",pid)
    for r in rows:
        r.update(json.loads(r.pop('details')))
    return rows

def revision():
    return s.one("select version from revision")['version']

def init():
    with s.db() as c:
        c.executescript("""
          create table if not exists events(seq integer primary key autoincrement,project text,actor text,stage text,title text,note text,details text,created real);
          create index if not exists events_by_project on events(project,seq);
          create table if not exists docs(project text,key text,value text,rev integer,primary key(project,key));
          create table if not exists revision(version integer);
          insert into revision select 1 where not exists (select 1 from revision);
        """)
        for table in ['events','projects','assets','prompts','docs','jobs']:
            for action in ['insert','update','delete']:
                c.execute(f"""create trigger if not exists sync_{table}_{action} after {action} on {table}
                             begin update revision set version=version+1; end""")
