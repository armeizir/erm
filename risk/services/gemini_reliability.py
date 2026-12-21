"""Bounded Gemini REST diagnostics. No secrets, prompt or response body in logs."""
import json
import logging
import http.client
import os
import re
import socket
import time
import random
from urllib import request, error
from urllib.parse import quote, urlencode

LOG = logging.getLogger("prisma.gemini")
BASES = ("https://generativelanguage.googleapis.com/v1beta", "https://generativelanguage.googleapis.com/v1")
MODEL = re.compile(r"[A-Za-z0-9._-]{1,80}")
SAFE_MODULES = {"test", "models", "kri_review", "kri_takeout"}
TRANSIENT = {502, 503, 504}
MAX_BYTES = 131072

class GeminiError(ValueError):
    def __init__(self, code, message, retry=False):
        self.code, self.retry = code, retry
        super().__init__(message)

def _number(name, default, minimum, maximum):
    try: return max(minimum,min(maximum,int(os.environ.get(name,default))))
    except (ValueError,TypeError): return default

def policy():
    return {"timeout":_number("PRISMA_GEMINI_TIMEOUT",30,5,90),
            "retries":_number("PRISMA_GEMINI_RETRIES",1,0,2)}

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        raise GeminiError("REDIRECT","Redirect endpoint Gemini ditolak.")

def settings_for(config, *, require_model=True):
    if not config or not config.ai_aktif or config.ai_provider!="gemini":
        raise GeminiError("DISABLED","Gemini belum aktif atau provider bukan Gemini.")
    base=(config.ai_base_url or BASES[0]).strip().rstrip("/")
    if base not in BASES:
        raise GeminiError("ENDPOINT","Base URL Gemini tidak didukung. Gunakan endpoint resmi.")
    model=(config.ai_model or "").strip()
    if require_model and not MODEL.fullmatch(model):
        raise GeminiError("MODEL","Nama model Gemini tidak valid.")
    try:key=config.runtime_ai_api_key
    except Exception:raise GeminiError("SECRET","API Key tidak dapat didekripsi. Periksa konfigurasi enkripsi.") from None
    if not isinstance(key,str) or not key.strip():
        raise GeminiError("KEY_EMPTY","API Key Gemini belum tersedia.")
    return base,model,key.strip()

def status_error(status):
    messages={400:"Permintaan tidak valid atau konfigurasi API Key bermasalah.",
              401:"Autentikasi API gagal.",403:"Akses API ditolak. Periksa izin atau pembatasan key.",
              404:"Model/endpoint tidak ditemukan atau layanan tidak dapat melayani model ini.",
              429:"Batas penggunaan/kuota tercapai. Periksa kuota atau coba nanti.",
              500:"Kesalahan internal layanan Gemini.",502:"Gateway Gemini gagal sementara.",
              503:"Layanan Gemini sementara tidak tersedia.",504:"Gateway Gemini melewati batas waktu."}
    return GeminiError("HTTP_"+str(status),"HTTP "+str(status)+" — "+messages.get(status,"Layanan Gemini gagal."),status in TRANSIENT)

def _open(url,key,body,timeout):
    headers={"x-goog-api-key":key,"Content-Type":"application/json"}
    req=request.Request(url,data=None if body is None else json.dumps(body).encode(),
                        headers=headers,method="GET" if body is None else "POST")
    try:
        with request.build_opener(request.ProxyHandler({}),NoRedirect()).open(req,timeout=timeout) as resp:
            raw=resp.read(MAX_BYTES+1)
    except error.HTTPError as exc:
        status=exc.code;exc.close()
        raise status_error(status) from None
    except (TimeoutError,socket.timeout):raise GeminiError("TIMEOUT","Permintaan Gemini melewati batas waktu.") from None
    except error.URLError as exc:
        if isinstance(exc.reason,(TimeoutError,socket.timeout)):
            raise GeminiError("TIMEOUT","Permintaan Gemini melewati batas waktu.") from None
        raise GeminiError("NETWORK","Koneksi Gemini gagal (DNS, TLS atau jaringan).") from None
    except http.client.HTTPException:raise GeminiError("HTTP_PROTOCOL","Respons HTTP Gemini tidak lengkap atau tidak valid.") from None
    except OSError:raise GeminiError("NETWORK","Koneksi Gemini gagal.") from None
    except (ValueError,UnicodeError):raise GeminiError("REQUEST_INVALID","Konfigurasi permintaan Gemini tidak valid.") from None
    if len(raw)>MAX_BYTES:raise GeminiError("RESPONSE_SIZE","Respons Gemini terlalu besar.")
    try: data=json.loads(raw)
    except (ValueError,UnicodeError):raise GeminiError("RESPONSE_JSON","Respons Gemini bukan JSON yang valid.") from None
    if not isinstance(data,dict):raise GeminiError("RESPONSE_SHAPE","Struktur respons Gemini tidak valid.")
    return data

def _text(data):
    candidates=data.get("candidates")
    if not isinstance(candidates,list) or not candidates or not isinstance(candidates[0],dict):
        if data.get("promptFeedback"):raise GeminiError("BLOCKED","Gemini menolak atau memblokir permintaan.")
        raise GeminiError("NO_CANDIDATE","Gemini tidak menghasilkan kandidat respons.")
    c=candidates[0];reason=c.get("finishReason")
    if reason!="STOP":
        if reason=="MAX_TOKENS":raise GeminiError("MAX_TOKENS","Respons terpotong karena batas token. Coba cakupan lebih kecil.")
        if reason in ("SAFETY","RECITATION","BLOCKLIST","PROHIBITED_CONTENT","SPII"):
            raise GeminiError("BLOCKED","Respons dihentikan oleh kebijakan provider.")
        raise GeminiError("INCOMPLETE","Respons Gemini tidak selesai.")
    content=c.get("content")
    parts=content.get("parts") if isinstance(content,dict) else None
    if not isinstance(parts,list):raise GeminiError("RESPONSE_SHAPE","Struktur bagian respons tidak valid.")
    text="".join(p["text"] for p in parts if isinstance(p,dict) and not p.get("thought") and isinstance(p.get("text"),str))
    if not text.strip():raise GeminiError("EMPTY","Gemini tidak memberikan teks jawaban.")
    return text

def _log(module,code,elapsed,attempt):
    module=module if module in SAFE_MODULES else "unknown"
    LOG.log(logging.INFO if code=="OK" else logging.WARNING,
            "gemini module=%s status=%s duration_ms=%d attempt=%s",module,code,int(elapsed*1000),attempt)

def generate(config,body,module="test",*,diagnostic=False):
    start=time.monotonic()
    try: base,model,key=settings_for(config)
    except GeminiError as exc:
        _log(module,exc.code,time.monotonic()-start,0);raise
    p=policy()
    # Same wall-clock budget across retries, not per attempt. Socket timeout is not a hard process watchdog.
    budget=min(p["timeout"],15) if diagnostic else p["timeout"]
    retries=0 if diagnostic else p["retries"]
    url=base+"/models/"+quote(model,safe="")+":generateContent"
    for attempt in range(1,retries+2):
        remaining=budget-(time.monotonic()-start)
        if remaining<=0:raise GeminiError("TIMEOUT","Anggaran waktu Gemini habis.")
        try:
            text=_text(_open(url,key,body,remaining))
            _log(module,"OK",time.monotonic()-start,attempt)
            return text
        except GeminiError as exc:
            _log(module,exc.code,time.monotonic()-start,attempt)
            delay=0.5*2**(attempt-1)+random.uniform(0,0.2)
            # No retries on 429, timeout, parsing, credentials or rejected answers.
            if not exc.retry or attempt>retries or budget-(time.monotonic()-start)<=delay+2:raise
            time.sleep(delay)

def probe(config):
    start=time.monotonic()
    body={"contents":[{"parts":[{"text":'Kembalikan hanya JSON {"status":"OK"}.'}]}],
          "generationConfig":{"temperature":0.1,"maxOutputTokens":1024,"responseMimeType":"application/json"}}
    text=generate(config,body,diagnostic=True)
    try: value=json.loads(text)
    except ValueError:raise GeminiError("TEST_JSON","Koneksi berhasil, tetapi tes struktur JSON gagal.") from None
    if value!={"status":"OK"}:raise GeminiError("TEST_SCHEMA","Koneksi berhasil, tetapi jawaban tes tidak sesuai.")
    return round(time.monotonic()-start,2)

def list_models(config):
    start=time.monotonic()
    try:
        base,_,key=settings_for(config,require_model=False)
        result=set(); token=None; seen=set()
        # Cap pages and total budget; report truncation explicitly.
        for _ in range(5):
            remaining=15-(time.monotonic()-start)
            if remaining<=0:raise GeminiError("TIMEOUT","Batas waktu daftar model tercapai.")
            query=urlencode({"pageSize":20,**({"pageToken":token} if token else {})})
            data=_open(base+"/models?"+query,key,None,remaining)
            models=data.get("models")
            if not isinstance(models,list):raise GeminiError("RESPONSE_SHAPE","Daftar model tidak valid.")
            for m in models:
                if not isinstance(m,dict):continue
                name=m.get("name","")
                methods=m.get("supportedGenerationMethods")
                if isinstance(name,str) and name.startswith("models/") and MODEL.fullmatch(name[7:]) and isinstance(methods,list) and "generateContent" in methods:
                    result.add(name[7:])
            token=data.get("nextPageToken")
            if not token:break
            if not isinstance(token,str) or len(token)>2000 or token in seen:raise GeminiError("PAGINATION","Token daftar model tidak valid.")
            seen.add(token)
        _log("models","OK",time.monotonic()-start,1)
        return sorted(result),bool(token)
    except GeminiError as exc:
        _log("models",exc.code,time.monotonic()-start,1);raise
