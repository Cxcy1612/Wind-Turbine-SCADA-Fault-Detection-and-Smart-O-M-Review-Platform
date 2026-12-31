"""申请人本机确认。仅在版本绑定且同一身份授权的短事务内创建本地工单。"""
from base64 import b64encode,b64decode
from time import time
from uuid import uuid4
import json
from .. import agent
from langgraph.graph import StateGraph, START,END
from langgraph.types import interrupt,Command
from langgraph.checkpoint.memory import InMemorySaver
from langsmith import tracing_context
from .storage import one,many,missing
from .jobs import conflict,encode
from .readers import digest

def uid():return uuid4().hex


def checkpoint(binding,snapshot=None,decision=None):
    # 只保存本图单线程检查点。使用序列化器输出的类型和字节，不反序列化外部请求。
    saver=InMemorySaver()
    cfg={"configurable":{"thread_id":binding}}
    def enc(x):return [x[0],b64encode(x[1]).decode()]
    def dec(x):return x[0],b64decode(x[1])
    if snapshot:
        rows,blobs,writes=json.loads(snapshot)
        for k,a,b,c in rows:saver.storage[binding][""][k]=(dec(a),dec(b),c)
        for k,x in blobs:saver.blobs[tuple(k)]=dec(x)
        for k,j,t,ch,x,path in writes:saver.writes[tuple(k)][tuple(j)]=(t,ch,dec(x),path)
    def wait(state):
        choice=interrupt({"binding":state["binding"]})
        if choice["binding"]!=state["binding"]:raise conflict()
        return dict(binding=state["binding"],decision=choice["decision"])
    g=StateGraph(dict)
    g.add_node("human_review",wait)
    g.add_edge(START,"human_review")
    g.add_edge("human_review",END)
    with tracing_context(enabled=False):
        graph=g.compile(checkpointer=saver)
        result=graph.invoke(Command(resume=dict(binding=binding,decision=decision)) if snapshot else
                            dict(binding=binding),config=cfg)
        if snapshot:
            if result.get("decision")!=decision:raise conflict()
            return decision
        if not graph.get_state(cfg).next:raise conflict()
    return encode([[[k,enc(a),enc(b),c] for k,(a,b,c) in saver.storage[binding][""].items()],
      [[k,enc(x)] for k,x in saver.blobs.items()],
      [[k,j,t,ch,enc(x),path] for k,d in saver.writes.items() for j,(t,ch,x,path) in d.items()]])


def audit(db,user,id,action,v,detail):
    db.exec_driver_sql("INSERT INTO review_audit(application,action,actor,created,version,detail) VALUES(?,?,?,?,?,?)",
        (id,action,user,time(),v,detail))


def get_review_status(db,owner,id):
    r=one(db,"""SELECT a.*,o.id AS order_id,o.version AS order_version,o.status AS order_status
       FROM applications a JOIN agent_sessions s ON s.thread_id=a.thread
       LEFT JOIN review_orders o ON o.application=a.id WHERE a.id=? AND a.thread=? AND s.user_id=?""",(id,owner[1],owner[0]))
    if not r:raise missing()
    return dict({k:v for k,v in r.items() if k not in ("checkpoint","request_key","thread")},
        audit=[dict(v) for v in many(db,"SELECT action,version,created,detail FROM review_audit WHERE application=? ORDER BY seq",(id,))])


def list_review_orders(db,owner):
    return [get_review_status(db,owner,r["id"]) for r in many(db,
        "SELECT id FROM applications WHERE thread=? ORDER BY rowid DESC",(owner[1],))]


def draft_review(db,owner,row,key,note):
    thread=owner[1]
    existing=one(db,"SELECT * FROM applications WHERE thread=? AND request_key=?",(thread,key))
    if existing:
        if (existing["task"],existing["content"])!=(row["task"],note):raise conflict()
        return get_review_status(db,owner,existing["id"])
    id,approval=uid(),uid()
    exp=time()+86400
    bind=digest([owner,id,approval,row["task"],row["run"],row["seal"],note,1,exp])
    db.exec_driver_sql("INSERT INTO applications VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
      (id,thread,row["task"],key,approval,1,row["seal"],note,bind,exp,"pending",checkpoint(bind)))
    audit(db,owner[0],id,"draft_review",1,approval)
    return get_review_status(db,owner,id)


def create_review_order(db,r):
    # 仅允许业务事务内已落库的同版本批准，重复请求由唯一键收敛。
    if not one(db,"SELECT 1 FROM approvals WHERE application=? AND approval=? AND binding=? AND decision='approve'",
               (r["id"],r["approval"],r["binding"])):raise conflict()
    db.exec_driver_sql("INSERT INTO review_orders VALUES(?,?,?,'open',1,?) ON CONFLICT(application) DO NOTHING",
                       (uid(),r["id"],r["approval"],time()))


def decide(db,owner,id,body,row):
    user,thread=owner
    r=get_review_status(db,owner,id)
    decision=body.action
    if r["approval"]!=body.approval or body.binding!=r["binding"]:raise conflict("审批内容有变化，请重新确认。")
    expected=digest([owner,id,r["approval"],r["task"],row["run"],r["seal"],r["content"],
                     r["version"]-int(r["status"]=="returned"),r["expires"]])
    if expected!=r["binding"]:raise conflict("申请存档与签审版本不同，请重新申请。")
    if r["version"]!=body.version or r["status"] not in ("pending","returned"):raise conflict()
    if decision=="revise":
        a=uid()
        exp=time()+86400
        b=digest([owner,id,a,row["task"],row["run"],row["seal"],body.note,r["version"]+1,exp])
        db.exec_driver_sql("""UPDATE applications SET status='pending',version=version+1,approval=?,content=?,
          expires=?,binding=?,checkpoint=?,seal=? WHERE id=? AND version=?""",
          (a,body.note,exp,b,checkpoint(b),row["seal"],id,r["version"]))
    else:
        if r["status"]!="pending" or time()>r["expires"] or row["seal"]!=r["seal"]:
            raise conflict("草稿已失效或被退回，请补充并重新确认。")
        if decision not in ("approve","reject","return"):raise conflict()
        snap=one(db,"SELECT checkpoint FROM applications WHERE id=?",(id,))["checkpoint"]
        checkpoint(r["binding"],snap,decision)
        db.exec_driver_sql("INSERT INTO approvals VALUES(?,?,?,?,?,?,?)",
                       (r["approval"],id,user,r["binding"],r["version"],decision,time()))
        if decision=="approve":create_review_order(db,r)
        status={"approve":"approved","reject":"rejected","return":"returned"}[decision]
        if not db.exec_driver_sql("UPDATE applications SET status=?,version=version+1 WHERE id=? AND version=?",
                                   (status,id,r["version"])).rowcount:raise conflict()
    audit(db,user,id,decision,r["version"],encode([r["approval"],r["content"],body.note]))
    return get_review_status(db,owner,id)
