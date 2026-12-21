import os, sqlite3, json, secrets, re, io, time
from pathlib import Path
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row
from functools import wraps
from xml.sax.saxutils import escape
from flask import Flask, request, session, jsonify, render_template, send_file, abort
from flask.sessions import SecureCookieSessionInterface
from werkzeug.security import generate_password_hash, check_password_hash
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, HRFlowable, KeepTogether
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT

app = Flask(__name__)

def portal_role():
    return "admin" if request.path.startswith("/admin/") or request.path == "/admin" else "customer"

class PortalSessionInterface(SecureCookieSessionInterface):
    def get_cookie_name(self, app):
        return "rf_admin_session" if portal_role()=="admin" else "rf_customer_session"
    def get_cookie_path(self, app):
        return "/admin" if portal_role()=="admin" else "/"

app.session_interface = PortalSessionInterface()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if os.getenv("REQUIRE_POSTGRES") == "1" and (not DATABASE_URL or not os.getenv("SECRET_KEY")):
    raise RuntimeError("Configure DATABASE_URL and SECRET_KEY before deployment")
data_dir = Path(os.getenv("DATA_DIR", "./data"))
data_dir.mkdir(parents=True, exist_ok=True)
secret_path = data_dir / ".session-secret"
if not os.getenv("SECRET_KEY") and not secret_path.exists():
    try:
        fd = os.open(secret_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f: f.write(secrets.token_hex(32))
    except FileExistsError: pass
app.secret_key = os.getenv("SECRET_KEY") or secret_path.read_text().strip()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                  SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE", "0") == "1",
                  MAX_CONTENT_LENGTH=256*1024)
DB = data_dir / "resume.sqlite3"
FAMILIES = ["Precision","Impact","Scholar","Executive","Momentum","Blueprint","Editorial","Focus","Summit","Signal"]
PALETTES = ["#182B49","#185B55","#304D70","#653B55","#36552D","#493B7A","#82412F","#294E63","#30343B","#105B79"]
PALETTE_NAMES = ["Navy","Teal","Steel","Plum","Forest","Indigo","Rust","Ocean","Graphite","Azure"]
FONTS = ["Helvetica","Times-Roman","Courier","Helvetica","Times-Roman"]
FONT_NAMES = ["Modern","Classic","Mono","Compact","Airy"]
SECTIONS = ["summary","skills","experience","projects","education","certifications","achievements"]
ORDERS = [
 SECTIONS, ["summary","experience","skills","projects","education","certifications","achievements"],
 ["education","skills","projects","experience","summary","certifications","achievements"],
 ["summary","experience","achievements","skills","education","projects","certifications"],
 ["summary","projects","skills","experience","education","achievements","certifications"],
 ["skills","experience","projects","summary","education","certifications","achievements"],
 ["summary","experience","education","projects","skills","achievements","certifications"],
 ["summary","skills","projects","education","experience","certifications","achievements"],
 ["summary","achievements","experience","projects","skills","education","certifications"],
 ["skills","projects","experience","education","summary","certifications","achievements"]]
FIELDS = ["name","role","email","phone","location","links"] + SECTIONS
# New designs keep the text flow single-column; old saved snapshots retain v1.
DESIGN_FAMILIES = [
    ("Classic ATS","Fresher / general","rule","uppercase"),
    ("Impact Center","Software engineers","banner","underline"),
    ("Academic Ledger","Students / researchers","double","numbered"),
    ("Executive Edge","Senior professionals","side","filled"),
    ("Project Spotlight","Developers / portfolio","frame","label"),
    ("Technical Blueprint","Engineering / IT","mono","dotted"),
    ("Editorial Profile","Experienced professionals","soft","serif"),
    ("Compact Focus","One-page / general","plain","compact"),
    ("Leadership Summit","Managers / leadership","right","reverse"),
    ("Skill Signal","Career switchers","accent","spaced"),
]
def design_config(f,p,v):
    label,category,header,section=DESIGN_FAMILIES[f]
    return {"version":2,"label":label,"category":category,"header":header,"section":section,
            "density": ["balanced","classic","technical","compact","airy"][v],
            "margin":[42,36,48,38,44,36,49,30,40,43][f],
            "size":[10,10.5,9,9,11][v],
            "leading":[1.3,1.35,1.25,1.15,1.45][v],
            "alignment":["left","center","left","right","center","left","center","left","right","left"][f]}
class PostgresAdapter:
    def __init__(self, conn):
        self.conn = conn
    def execute(self, sql, params=()):
        return self.conn.execute(sql.replace("?", "%s"), params)

@contextmanager
def db():
    if DATABASE_URL:
        with psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=10, sslmode=os.getenv("DB_SSLMODE", "require")) as conn:
            yield PostgresAdapter(conn)
    else:
        conn=sqlite3.connect(DB,timeout=15)
        conn.row_factory=sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

def init():
    with db() as c:
        if DATABASE_URL:
            c.execute("SELECT pg_advisory_xact_lock(784501)")
            c.execute("CREATE TABLE IF NOT EXISTS users(id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,role TEXT NOT NULL DEFAULT 'customer',created TEXT DEFAULT to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'))")
            c.execute("CREATE TABLE IF NOT EXISTS templates(id INTEGER GENERATED BY DEFAULT AS IDENTITY (START WITH 501) PRIMARY KEY,name TEXT NOT NULL,family INTEGER NOT NULL,palette INTEGER NOT NULL,font INTEGER NOT NULL,active INTEGER NOT NULL DEFAULT 1)")
            c.execute("CREATE TABLE IF NOT EXISTS resumes(id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),title TEXT NOT NULL,template TEXT NOT NULL,content TEXT NOT NULL,consent INTEGER NOT NULL DEFAULT 0,created TEXT DEFAULT to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),downloads INTEGER DEFAULT 0)")
            c.execute("CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY,count INTEGER NOT NULL,expires BIGINT NOT NULL)")
        else:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript("""
            CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,email TEXT UNIQUE COLLATE NOCASE NOT NULL,password TEXT NOT NULL,role TEXT NOT NULL DEFAULT 'customer',created TEXT DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS templates(id INTEGER PRIMARY KEY,name TEXT NOT NULL,family INTEGER NOT NULL,palette INTEGER NOT NULL,font INTEGER NOT NULL,active INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS resumes(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL REFERENCES users(id),title TEXT NOT NULL,template TEXT NOT NULL,content TEXT NOT NULL,consent INTEGER NOT NULL DEFAULT 0,created TEXT DEFAULT CURRENT_TIMESTAMP,downloads INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY,count INTEGER NOT NULL,expires INTEGER NOT NULL);
            """)
        c.execute("CREATE INDEX IF NOT EXISTS resumes_user_idx ON resumes(user_id,id)")
        c.execute("CREATE INDEX IF NOT EXISTS attempts_expires_idx ON attempts(expires)")
        for f in range(10):
            for p in range(10):
                for t in range(5):
                    i=f*50+p*5+t+1
                    c.execute("INSERT INTO templates(id,name,family,palette,font,active) VALUES(?,?,?,?,?,1) ON CONFLICT(id) DO NOTHING",(i,f"{FAMILIES[f]} / {PALETTE_NAMES[p]} / {FONT_NAMES[t]}",f,p,t))
        email=os.getenv("ADMIN_EMAIL","").strip().lower()
        pw=os.getenv("ADMIN_PASSWORD","")
        if not email:
            app.logger.warning("Admin setup skipped: ADMIN_EMAIL is missing")
        elif len(pw)<12:
            app.logger.warning("Admin setup skipped: ADMIN_PASSWORD must have at least 12 characters")
        else:
            c.execute("INSERT INTO users(email,password,role) VALUES(?,?,'admin') ON CONFLICT(email) DO NOTHING",(email,generate_password_hash(pw)))
            admin_row=c.execute("SELECT role FROM users WHERE email=?",(email,)).fetchone()
            if admin_row and admin_row["role"]=="admin":
                app.logger.warning("Admin setup: configured admin account exists; existing passwords are unchanged")
            else:
                app.logger.warning("Admin setup skipped: ADMIN_EMAIL belongs to an existing customer; use a distinct email")
init()
def public_template(row):
    d=dict(row); d.update(color=PALETTES[d["palette"]],font_name=FONT_NAMES[d["font"]],family_name=FAMILIES[d["family"]],order=ORDERS[d["family"]])
    d["design"]=design_config(d["family"],d["palette"],d["font"])
    return d
def fail(msg,code=400): return jsonify(error=msg),code
def auth(role=None):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args,**kwargs):
            if not session.get("uid"): return fail("Please sign in",401)
            with db() as c: u=c.execute("SELECT * FROM users WHERE id=?",(session["uid"],)).fetchone()
            if not u or u["role"]!=portal_role() or (role and u["role"]!=role): return fail("Access denied",403)
            return fn(*args,**kwargs)
        return wrapper
    return decorator
@app.before_request
def csrf_check():
    if request.method in ("POST","PUT","DELETE","PATCH"):
        token=session.get("csrf","")
        if not token or not secrets.compare_digest(token,request.headers.get("X-CSRF-Token","")): return fail("Session expired. Refresh the page.",403)
@app.after_request
def headers(resp):
    resp.headers["X-Content-Type-Options"]="nosniff"
    resp.headers["X-Frame-Options"]="DENY"
    resp.headers["Referrer-Policy"]="no-referrer"
    resp.headers["Cache-Control"]="no-store"
    return resp
@app.errorhandler(413)
def too_large(_): return fail("Request too large",413)
@app.get("/")
@app.get("/customer/login")
@app.get("/customer/register")
@app.get("/customer/dashboard")
@app.get("/admin/login")
@app.get("/admin/dashboard")
@app.get("/admin")
def home(): return render_template("index.html")
@app.get("/health")
def health():
    try:
        with db() as c: c.execute("SELECT 1").fetchone()
        return {"status":"ok","database":"postgresql" if DATABASE_URL else "sqlite"}
    except (sqlite3.Error, psycopg.Error):
        return {"status":"unavailable"},503
@app.get("/api/session")
@app.get("/admin/api/session")
def get_session():
    if "csrf" not in session: session["csrf"]=secrets.token_hex(24)
    with db() as c: u=c.execute("SELECT id,email,role FROM users WHERE id=?",(session.get("uid"),)).fetchone()
    return {"user":dict(u) if u else None,"csrf":session["csrf"]}
def body(): return request.get_json(silent=True) or {}
def limited(key,limit=12,window=900):
    now=int(time.time())
    with db() as c:
        c.execute("DELETE FROM attempts WHERE expires<=?",(now,))
        c.execute("INSERT INTO attempts(key,count,expires) VALUES(?,0,?) ON CONFLICT(key) DO NOTHING",(key,now+window))
        c.execute("UPDATE attempts SET count=count+1 WHERE key=?",(key,))
        return c.execute("SELECT count FROM attempts WHERE key=?",(key,)).fetchone()["count"]>limit
@app.post("/api/register")
def register():
    d=body(); email=str(d.get("email","")).strip().lower(); pw=str(d.get("password",""))
    if limited("register:"+str(request.remote_addr),20): return fail("Too many attempts. Try later.",429)
    if len(email)>254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email) or not 12<=len(pw)<=128: return fail("Use a valid email and password of 12–128 characters.")
    if email==os.getenv("ADMIN_EMAIL","").strip().lower(): return fail("Account unavailable.",409)
    try:
        with db() as c: c.execute("INSERT INTO users(email,password) VALUES(?,?)",(email,generate_password_hash(pw)))
    except (sqlite3.IntegrityError, psycopg.IntegrityError): return fail("Account unavailable.",409)
    return {"ok":True}
@app.post("/api/login")
@app.post("/admin/api/login")
def login():
    d=body(); email=str(d.get("email","")).strip().lower(); pw=str(d.get("password",""))
    if len(email)>254 or len(pw)>128: return fail("Invalid credentials",401)
    if limited("login:"+str(request.remote_addr),30) or limited("account:"+email): return fail("Too many attempts. Try later.",429)
    with db() as c: u=c.execute("SELECT * FROM users WHERE email=?",(email,)).fetchone()
    if not u or not check_password_hash(u["password"],pw): return fail("Invalid credentials",401)
    if u["role"] != portal_role(): return fail("Use the correct portal for this account.",403)
    session.clear(); session["uid"]=u["id"]; session["csrf"]=secrets.token_hex(24)
    return {"user":{"id":u["id"],"email":u["email"],"role":u["role"]},"csrf":session["csrf"]}
@app.post("/api/logout")
@app.post("/admin/api/logout")
def logout():
    session.clear(); session["csrf"]=secrets.token_hex(24)
    return {"csrf":session["csrf"]}
@app.get("/api/templates")
def templates():
    with db() as c: return jsonify([public_template(r) for r in c.execute("SELECT * FROM templates WHERE active=1 ORDER BY id")])
@app.get("/api/resumes")
@auth("customer")
def resumes():
    with db() as c: return jsonify([dict(r) for r in c.execute("SELECT id,title,created,downloads,consent FROM resumes WHERE user_id=? ORDER BY id DESC",(session["uid"],))])
@app.post("/api/resumes")
@auth("customer")
def save():
    d=body(); src=d.get("content",{})
    if not isinstance(src,dict): return fail("Invalid content")
    content={k:str(src.get(k,"")).strip()[:12000 if k in SECTIONS else 300] for k in FIELDS}
    if not content["name"]: return fail("Full name is required.")
    try: tid=int(d.get("template_id"))
    except (ValueError,TypeError): return fail("Select a template.")
    with db() as c:
        t=c.execute("SELECT * FROM templates WHERE id=? AND active=1",(tid,)).fetchone()
        if not t: return fail("Template unavailable")
        cur=c.execute("INSERT INTO resumes(user_id,title,template,content,consent) VALUES(?,?,?,?,?) RETURNING id",(session["uid"],str(d.get("title") or content["name"]+" - "+content["role"])[:150],json.dumps(public_template(t)),json.dumps(content),int(d.get("consent") is True)))
        return {"id":cur.fetchone()["id"]}
def resume_row(i,admin=False):
    with db() as c:
        if admin: return c.execute("SELECT * FROM resumes WHERE id=? AND consent=1",(i,)).fetchone()
        return c.execute("SELECT * FROM resumes WHERE id=? AND user_id=?",(i,session["uid"])).fetchone()
@app.get("/api/resumes/<int:i>")
@auth("customer")
def detail(i):
    r=resume_row(i)
    if not r: return fail("Not found",404)
    return {"id":i,"title":r["title"],"template":json.loads(r["template"]),"content":json.loads(r["content"]),"consent":bool(r["consent"])}
@app.delete("/api/resumes/<int:i>")
@auth("customer")
def delete(i):
    with db() as c: c.execute("DELETE FROM resumes WHERE id=? AND user_id=?",(i,session["uid"]))
    return {"ok":True}
@app.patch("/api/resumes/<int:i>/consent")
@auth("customer")
def consent(i):
    with db() as c: c.execute("UPDATE resumes SET consent=? WHERE id=? AND user_id=?",(int(body().get("consent") is True),i,session["uid"]))
    return {"ok":True}
def make_pdf(content,t):
    if t.get("design",{}).get("version")==2:
        return make_pdf_v2(content,t)
    f,p,v=t["family"],t["palette"],t["font"]
    color=colors.HexColor(PALETTES[p]); font=FONTS[v]; bold={"Helvetica":"Helvetica-Bold","Times-Roman":"Times-Bold","Courier":"Courier-Bold"}[font]
    margin=[43,38,48,34,51,40,46,42,36,49][f]; size=[10,10.5,9,9,11][v]; align=[TA_LEFT,TA_CENTER,TA_LEFT,TA_RIGHT,TA_CENTER,TA_LEFT,TA_CENTER,TA_LEFT,TA_RIGHT,TA_LEFT][f]
    buf=io.BytesIO()
    doc=SimpleDocTemplate(buf,pagesize=(595.28,841.89),leftMargin=margin,rightMargin=margin,topMargin=margin,bottomMargin=margin,title=content["name"]+" Resume",author=content["name"])
    def style(name,**kw): return ParagraphStyle(name,fontName=font,fontSize=size,leading=size*1.32,textColor=colors.HexColor("#202734"),spaceAfter=4,**kw)
    normal=style("body")
    name=ParagraphStyle("name",fontName=bold,fontSize=[25,28,23,26,24,29,27,22,30,24][f],leading=34,textColor=color,alignment=align,spaceAfter=5)
    sub=ParagraphStyle("sub",fontName=font,fontSize=size+1,leading=size+4,alignment=align,textColor=colors.HexColor("#344054"),spaceAfter=4)
    section=ParagraphStyle("section",fontName=bold,fontSize=size+1,leading=size+4,textColor=color,spaceBefore=9,spaceAfter=4,keepWithNext=True)
    story=[Paragraph(escape(content["name"]),name)]
    if content["role"]: story.append(Paragraph(escape(content["role"]),sub))
    contacts=" | ".join(content[k] for k in ["email","phone","location","links"] if content[k])
    if contacts: story.append(Paragraph(escape(contacts),sub))
    story.append(HRFlowable(width="100%",thickness=1.4 if f%2 else .7,color=color,spaceBefore=6,spaceAfter=5))
    for k in ORDERS[f]:
        if not content.get(k): continue
        title=k.title()
        if f in (0,3,5,8): title=title.upper()
        if f in (2,6,9): title=title+" /"
        story.append(Paragraph(title,section))
        if f in (1,4,7): story.append(HRFlowable(width="100%",thickness=.5,color=color,spaceAfter=3))
        for line in content[k].splitlines():
            if line.strip(): story.append(Paragraph(escape(line.strip()),normal))
            else: story.append(Spacer(1,3))
    doc.build(story); buf.seek(0); return buf
def make_pdf_v2(content,t):
    f,p,v=t["family"],t["palette"],t["font"]
    cfg=t["design"]
    accent=colors.HexColor(PALETTES[p]); ink=colors.HexColor("#202734")
    soft=colors.Color(accent.red*.12+.88,accent.green*.12+.88,accent.blue*.12+.88)
    font=FONTS[v]; bold={"Helvetica":"Helvetica-Bold","Times-Roman":"Times-Bold","Courier":"Courier-Bold"}[font]
    sz=cfg["size"]; margin=cfg["margin"]; align={"left":TA_LEFT,"center":TA_CENTER,"right":TA_RIGHT}[cfg["alignment"]]
    buf=io.BytesIO()
    doc=SimpleDocTemplate(buf,pagesize=(595.28,841.89),leftMargin=margin,rightMargin=margin,topMargin=margin,bottomMargin=margin,title=content["name"]+" Resume",author=content["name"])
    def sty(label,**kw):
        args=dict(fontName=font,fontSize=sz,leading=sz*cfg["leading"],textColor=ink,spaceAfter=3 if v==3 else 5)
        args.update(kw)
        return ParagraphStyle(label,**args)
    normal=sty("body")
    header=cfg["header"]; section_kind=cfg["section"]
    head_color=colors.white if header=="banner" else accent
    name_args=dict(fontName=bold,fontSize=[26,30,24,28,27,24,32,22,30,26][f],leading=36,textColor=head_color,alignment=align,spaceAfter=6)
    if header=="banner": name_args.update(backColor=accent,borderPadding=8)
    elif header in ("frame","side"): name_args.update(borderColor=accent,borderWidth=1,borderPadding=7)
    elif header in ("soft","accent"): name_args.update(backColor=soft,borderPadding=7)
    story=[Paragraph(escape(content["name"]),sty("name",**name_args))]
    sub=sty("sub",fontName=bold if f in (0,5,8) else font,alignment=align,textColor=accent,fontSize=sz+1,leading=sz+4)
    contact_style=sty("contact",alignment=align,fontSize=sz-0.5)
    if content["role"]: story.append(Paragraph(escape(content["role"]),sub))
    contacts=" | ".join(content[k] for k in ["email","phone","location","links"] if content[k])
    if contacts: story.append(Paragraph(escape(contacts),contact_style))
    if header!="plain":
        story.append(HRFlowable(width="100%",thickness=2 if header in ("side","accent","right") else .8,color=accent,spaceBefore=3,spaceAfter=4))
        if header=="double": story.append(HRFlowable(width="100%",thickness=.5,color=accent,spaceAfter=4))
    for i,k in enumerate(t["order"]):
        if not content.get(k): continue
        title=k.title()
        if section_kind in ("uppercase","compact","reverse","spaced"): title=title.upper()
        if section_kind=="numbered": title=f"{i+1:02d}  {title}"
        if section_kind=="label": title=" / "+title
        args=dict(fontName=bold,fontSize=sz+1,leading=sz+4,textColor=accent,spaceBefore=7 if v==3 else 11,spaceAfter=4,keepWithNext=True)
        if section_kind=="filled": args.update(backColor=soft,borderPadding=3)
        elif section_kind=="reverse": args.update(backColor=accent,textColor=colors.white,borderPadding=3)
        elif section_kind=="label": args.update(borderWidth=.6,borderColor=accent,borderPadding=3)
        if section_kind=="serif": args.update(fontName="Times-Bold",fontSize=sz+2)
        story.append(Paragraph(escape(title),sty("section",**args)))
        if section_kind in ("underline","dotted","spaced"):
            story.append(HRFlowable(width="100%",thickness=.5,color=accent,spaceAfter=3,dash=(2,2) if section_kind=="dotted" else None))
        for line in content[k].splitlines():
            if line.strip(): story.append(Paragraph(escape(line.strip()),normal))
            else: story.append(Spacer(1,3))
    doc.build(story); buf.seek(0); return buf

@app.get("/api/resumes/<int:i>/pdf")
@auth("customer")
def pdf(i):
    r=resume_row(i)
    if not r: return fail("Not found",404)
    buf=make_pdf(json.loads(r["content"]),json.loads(r["template"]))
    with db() as c: c.execute("UPDATE resumes SET downloads=downloads+1 WHERE id=?",(i,))
    return send_file(buf,mimetype="application/pdf",as_attachment=True,download_name="Resume-"+str(i)+".pdf")
@app.get("/api/admin")
@app.get("/admin/api/admin")
@auth("admin")
def admin():
    with db() as c:
        users=c.execute("SELECT id,email,role,created FROM users ORDER BY id DESC").fetchall()
        rows=c.execute("SELECT r.id,r.title,r.created,r.downloads,r.consent,u.email FROM resumes r JOIN users u ON r.user_id=u.id ORDER BY r.id DESC").fetchall()
        ts=c.execute("SELECT * FROM templates ORDER BY id").fetchall()
    return {"users":[dict(r) for r in users],"resumes":[dict(r) for r in rows],"templates":[public_template(r) for r in ts]}
@app.get("/api/admin/resumes/<int:i>")
@app.get("/admin/api/admin/resumes/<int:i>")
@auth("admin")
def admin_resume(i):
    r=resume_row(i,True)
    if not r: return fail("Content not shared by customer",403)
    return {"content":json.loads(r["content"]),"title":r["title"]}
@app.post("/api/admin/templates")
@app.post("/admin/api/admin/templates")
@auth("admin")
def add_template():
    d=body()
    try: f,p,v=int(d["family"]),int(d["palette"]),int(d["font"])
    except (KeyError,ValueError,TypeError): return fail("Invalid configuration")
    name=str(d.get("name","")).strip()[:100]
    if not name or not(0<=f<10 and 0<=p<10 and 0<=v<5): return fail("Invalid configuration")
    with db() as c: cur=c.execute("INSERT INTO templates(name,family,palette,font) VALUES(?,?,?,?) RETURNING id",(name,f,p,v)); return {"id":cur.fetchone()["id"]}
@app.patch("/api/admin/templates/<int:i>")
@app.patch("/admin/api/admin/templates/<int:i>")
@auth("admin")
def toggle_template(i):
    with db() as c: c.execute("UPDATE templates SET active=? WHERE id=?",(int(body().get("active") is True),i))
    return {"ok":True}
if __name__=="__main__": app.run(host="0.0.0.0",port=int(os.getenv("PORT","8000")))
