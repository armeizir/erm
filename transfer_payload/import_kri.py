EXPECTED_CODES = '9b4ec757aaccdd1cf000d7fe64a91eccae467fa27661ae4a6f490a9347a7cecc'
NOTE_KEYS = ['classification_note', 'example_achievement', 'example_only', 'example_score', 'example_status', 'example_threshold_achievement', 'example_weight', 'notes', 'original_cells', 'proposed_takeout', 'residual_target', 'source_document_status', 'source_formula_error', 'source_formula_weight', 'source_range', 'source_row', 'source_sheet', 'source_status_formula', 'source_tab_color', 'source_weight_raw', 'target', 'target_unit', 'weight_exact', 'weight_pct']
SOURCE_SHA = '34506dcd335f265df2666d54fea2a2435653b8f2fbb8c8b75970eb41af93d27e'
import os, sys, json, hashlib, getpass, platform, subprocess, sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

FIELDS = "code domain category indicator green yellow red frequency pic evidence source_notes review_notes source_sha256 source_file source_page revision proposer status".split()
GROUPS = {(3,"UB BES","BU"):27,(6,"UB KITRAN","BU"):27,(8,"UB INFRA","TI"):12,(8,"UB INFRA","OT"):13,(11,"UB KITRAN","BU"):26}
MAGIC=b"PRISMA-KRI-2027-v1\0"
def need(ok,msg):
    if not ok: raise RuntimeError("STOP: "+msg)
def canonical(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
def normalize(s): return " ".join(s.casefold().split())
def pwd(confirm=False):
    p=getpass.getpass("Password transfer (min 16 karakter, jangan kirim ke chat): ")
    need(len(p)>=16,"Password terlalu pendek")
    if confirm:need(p==getpass.getpass("Ulangi password: "),"Password berbeda")
    return p
def key(p,salt):
    return hashlib.pbkdf2_hmac("sha256",p.encode(),salt,600000,dklen=32)
def seal(data,p):
    salt=os.urandom(16);nonce=os.urandom(12)
    head=MAGIC+salt+nonce
    return head+AESGCM(key(p,salt)).encrypt(nonce,canonical(data),head)
def unseal(raw,p):
    need(raw.startswith(MAGIC) and len(raw)<5_000_000,"Format payload tidak valid")
    i=len(MAGIC);salt=raw[i:i+16];nonce=raw[i+16:i+28];head=raw[:i+28]
    return json.loads(AESGCM(key(p,salt)).decrypt(nonce,raw[i+28:],head))
def validate(data):
    need(data.get("version")==1 and data.get("year")==2027 and data.get("company")=="PLNBTM","Manifest tidak sesuai")
    rows=data["rows"]
    need(len(rows)==105,"Total bukan 105")
    pairs=[]; groups=Counter();takeouts=0
    for row in rows:
        need(set(row)=={"risk_no","risk_title","values"},"Field payload tidak sesuai")
        v=row["values"]
        need(set(v)==set(FIELDS),"Field KRI tidak sesuai")
        need(v["status"]=="draft" and v["revision"]=="R1" and v["source_sha256"]==SOURCE_SHA,"Status/revisi/sumber berbeda: "+v["code"])
        n=v["source_notes"]
        need(isinstance(n,dict) and set(n)<=set(NOTE_KEYS),"Metadata lokal tambahan; review dulu: "+v["code"])
        need(n.get("example_only") is True,"Realisasi contoh tidak ditandai: "+v["code"])
        groups[(row["risk_no"],v["proposer"],v["domain"])]+=1
        pairs.append((row["risk_no"],v["code"]))
        takeouts+=bool(n.get("proposed_takeout"))
    need(groups==GROUPS,"Distribusi 105 KRI berbeda")
    need(hashlib.sha256(json.dumps(sorted(pairs),separators=(",",":")).encode()).hexdigest()==EXPECTED_CODES,"Daftar kode tidak sama dengan sumber")
    need(takeouts==6,"Jumlah takeout berbeda")
    for (risk,bpo,domain),count in sorted(groups.items()):
        print(f"R{risk:02d} | {bpo} | {domain} | {count}")
    print("TOTAL: 105 draft | usul takeout: 6")
    return rows
def setup(mode):
    local=mode=="export"
    root=Path.home()/"risk_app/riskproject" if local else Path("/home/adminsvr/erm")
    need(platform.system()=="Darwin" if local else platform.node().split(".")[0]=="svrerm","Host salah")
    need((root/"manage.py").is_file(),"Project tidak ditemukan")
    if not local:
        actual=subprocess.check_output(["git","-C",str(root),"rev-parse","--short","HEAD"],text=True).strip()
        need(actual=="23cb61f","HEAD production berbeda; review")
    os.chdir(root);sys.path.insert(0,str(root))
    os.environ["DJANGO_SETTINGS_MODULE"]="riskproject.settings.dev" if local else "riskproject.settings.prod"
    from django.conf import settings
    db=root/"db.sqlite3"
    need(set(settings.DATABASES)=={"default"} and settings.DATABASES["default"]["ENGINE"]=="django.db.backends.sqlite3" and Path(settings.DATABASES["default"]["NAME"]).resolve()==db.resolve() and db.is_file(),"Database tidak sesuai")
    import django;django.setup()
    from django.apps import apps
    from django.db import connection
    if mode!="apply":connection.cursor().execute("PRAGMA query_only=ON")
    S=apps.get_model("risk","ProfilRisikoKorporatSummary")
    I=apps.get_model("risk","ProfilRisikoKorporatItem")
    D=apps.get_model("corporate_risk","CorporateKRIDraft")
    summary=S.objects.get(tahun=2027,kode_perusahaan="PLNBTM",status="draft")
    print("PROFIL:",summary,"| ID:",summary.pk)
    return db,apps,S,I,D,summary
def export(path,D,s):
    data=dict(version=1,year=2027,company="PLNBTM",summary=str(s),rows=[
        dict(risk_no=int(r.risk.no_risiko),risk_title=r.risk.peristiwa_risiko,values={k:getattr(r,k) for k in FIELDS})
        for r in D.objects.filter(risk__summary=s).select_related("risk").order_by("risk__no_risiko","code")
    ])
    validate(data)
    raw=seal(data,pwd(True))
    with path.open("xb") as f:f.write(raw)
    print("SHA256 encrypted:",hashlib.sha256(raw).hexdigest())
    print("[PASS] Export terenkripsi:",path)
def prepare(data,I,D,s):
    rows=validate(data);targets=[]
    for row in rows:
        r=I.objects.get(summary=s,no_risiko=row["risk_no"])
        need(normalize(r.peristiwa_risiko)==normalize(row["risk_title"]),"Judul risiko berbeda: R"+str(row["risk_no"]))
        v=row["values"]
        q=D.objects.filter(risk=r,code__iexact=v["code"])
        if q.exists():
            obj=q.get()
            need(all(getattr(obj,k)==val for k,val in v.items()),"Record existing berbeda: "+v["code"])
        else:
            obj=D(risk=r,**v);obj.full_clean();targets.append(obj)
    count=D.objects.filter(risk__summary=s).count()
    need(count in (0,105) and len(targets) in (0,105),"Target tidak kosong atau sudah parsial; jangan timpa data")
    need(count+len(targets)==105,"Jumlah target berbeda")
    print("Existing:",count,"| Baru:",len(targets))
    return targets
def safety_counts(apps):
    D=apps.get_model
    return {label:D(*label.split(".")).objects.count() for label in [
        "corporate_risk.KRIAgreement","corporate_risk.KRIAgreementItem","corporate_risk.KRIAgreementEvidence",
        "corporate_risk.KRIReviewWorkflow","corporate_risk.KRIReviewEvent",
        "corporate_risk.KRIMonitorSetup","corporate_risk.KRIRealization","risk.EWSRule","risk.EWSAlert","risk.EWSEvent",
        "risk.ProfilRisikoKorporatItem","risk.ProfilRisikoKorporatPenyebab"]}
def backup(db):
    dest=Path.home()/"PRISMA_Backup"/("KRI_2027_IMPORT_"+datetime.now().strftime("%Y%m%d_%H%M%S_%f"))
    dest.mkdir(parents=True)
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as src,sqlite3.connect(dest/"db.sqlite3") as dst:
        src.backup(dst)
        need(dst.execute("PRAGMA quick_check").fetchall()==[("ok",)],"Backup gagal")
    print("BACKUP:",dest)
def main():
    os.umask(0o077)
    need(len(sys.argv)==3 and sys.argv[1] in ("export","plan","apply"),"Usage: run.py export|plan|apply payload.enc")
    mode=sys.argv[1];path=Path(sys.argv[2]).expanduser().resolve()
    db,apps,S,I,D,s=setup(mode)
    if mode=="export":return export(path,D,s)
    raw=path.read_bytes()
    print("SHA256 encrypted:",hashlib.sha256(raw).hexdigest())
    data=unseal(raw,pwd())
    targets=prepare(data,I,D,s)
    if mode=="plan":print("[PASS] PLAN read-only; tidak ada perubahan database");return
    if not targets:print("[PASS] Sudah lengkap; tidak ada perubahan");return
    need(input("Ketik IMPORT_105_KRI_2027: ")=="IMPORT_105_KRI_2027","Dibatalkan")
    need(subprocess.run(["systemctl","is-active","--quiet","erm.service"]).returncode==3,"Stop erm.service dulu")
    backup(db)
    from django.db import transaction
    with transaction.atomic():
        before=safety_counts(apps);old=list(D.objects.order_by("pk").values())
        targets=prepare(data,I,D,s)
        need(len(targets)==105,"Data berubah sejak plan")
        D.objects.bulk_create(targets)
        need(not prepare(data,I,D,s),"Verifikasi import gagal")
        after={r["id"]:r for r in D.objects.order_by("pk").values()}
        need(len(after)==len(old)+105 and all(after.get(r["id"])==r for r in old),"Record lama berubah")
        need(safety_counts(apps)==before,"Data selain draft KRI berubah")
    print("[PASS] 105 draft committed; BA, workflow, realisasi, EWS dan profil tidak diubah")
if __name__=="__main__":
    try:main()
    except Exception as e:
        print(type(e).__name__,str(e) or "Password/payload tidak valid",file=sys.stderr)
        sys.exit(1)
