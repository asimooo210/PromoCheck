import asyncio
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlparse
from pathlib import Path

import aiohttp
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE = Path(__file__).parent
URL_RE = re.compile(r"https?://promos\.discord\.gg/[A-Za-z0-9_-]+", re.I)
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
API = "https://discord.com/api/v10/entitlements/gift-codes/"
MAX_LINKS = 1000
CONCURRENCY = 4
TIMEOUT = aiohttp.ClientTimeout(total=18, connect=8)

app = FastAPI(title="Discord Promo Checker")

class CheckRequest(BaseModel):
    text: str = Field(default="", max_length=2_000_000)

def extract_links(text: str):
    found = []
    seen = set()
    for match in URL_RE.findall(text or ""):
        link = match.rstrip(".,;:!?)]}>\"'")
        parsed = urlparse(link)
        if parsed.scheme != "https" or parsed.hostname != "promos.discord.gg":
            continue
        if link not in seen:
            seen.add(link)
            found.append(link)
        if len(found) >= MAX_LINKS:
            break
    return found

def classify_payload(data):
    if not isinstance(data, dict):
        return "unknown", "Réponse Discord inattendue."
    now = datetime.now(timezone.utc)
    expiry = data.get("expires_at")
    if expiry:
        try:
            exp = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
            if exp <= now:
                return "invalid", "Promotion expirée."
        except (ValueError, TypeError):
            return "unknown", "Date d’expiration illisible."
    uses = data.get("uses")
    max_uses = data.get("max_uses")
    if isinstance(uses, int) and isinstance(max_uses, int) and max_uses > 0 and uses >= max_uses:
        return "invalid", "Code entièrement utilisé."
    if data.get("redeemed") is True:
        return "invalid", "Déjà utilisé sur le compte qui effectue la vérification."
    # A 200 response with a structured code object is the strongest public signal available.
    if data.get("code"):
        return "valid", "Discord a reconnu le code et aucun épuisement/expiration n’a été signalé. L’éligibilité du compte n’est pas garantie."
    return "unknown", "Discord n’a pas fourni assez d’informations pour confirmer la validité."

async def check_one(session, link, sem):
    code = link.rstrip("/").split("/")[-1]
    if not CODE_RE.fullmatch(code):
        return {"url": link, "status": "invalid", "detail": "Format de code incorrect."}
    async with sem:
        try:
            # First resolve the official promotion URL; do not treat a redirect alone as proof.
            async with session.get(link, allow_redirects=True) as landing:
                final_host = urlparse(str(landing.url)).hostname
                if final_host not in {"discord.com", "www.discord.com"}:
                    return {"url": link, "status": "unknown", "detail": "Redirection inhabituelle : vérification impossible."}
                if landing.status in (403, 429, 500, 502, 503, 504):
                    return {"url": link, "status": "unknown", "detail": f"Page promotion bloquée ou indisponible (HTTP {landing.status})."}
                if landing.status == 404:
                    return {"url": link, "status": "invalid", "detail": "Page promotion introuvable (HTTP 404)."}
                # Consume only a small portion of the page; never execute scripts or redeem.
                await landing.content.read(2048)

            endpoint = API + code + "?with_application=false&with_subscription_plan=true"
            async with session.get(endpoint) as response:
                if response.status == 404:
                    return {"url": link, "status": "invalid", "detail": "Discord indique que ce code est introuvable ou invalide (HTTP 404)."}
                if response.status == 429:
                    retry = response.headers.get("Retry-After", "")
                    return {"url": link, "status": "unknown", "detail": f"Limite de requêtes Discord (HTTP 429). {('Réessayer après ' + retry + ' s.') if retry else ''}"}
                if response.status in (401, 403):
                    return {"url": link, "status": "unknown", "detail": f"Discord refuse la vérification automatisée (HTTP {response.status})."}
                if response.status != 200:
                    return {"url": link, "status": "unknown", "detail": f"Réponse Discord non concluante (HTTP {response.status})."}
                try:
                    data = await response.json(content_type=None)
                except Exception:
                    return {"url": link, "status": "unknown", "detail": "Réponse Discord non lisible."}
                status, detail = classify_payload(data)
                return {"url": link, "status": status, "detail": detail}
        except asyncio.TimeoutError:
            return {"url": link, "status": "unknown", "detail": "Délai dépassé : vérification impossible."}
        except aiohttp.ClientError as exc:
            return {"url": link, "status": "unknown", "detail": f"Erreur réseau : {type(exc).__name__}."}
        except Exception:
            return {"url": link, "status": "unknown", "detail": "Erreur inattendue pendant la vérification."}

@app.get("/")
async def home():
    return FileResponse(BASE / "static" / "index.html")

@app.post("/api/check")
async def check(req: CheckRequest):
    links = extract_links(req.text)
    async def stream():
        yield json.dumps({"type": "start", "total": len(links)}, ensure_ascii=False) + "\n"
        if not links:
            yield json.dumps({"type": "done", "total": 0}, ensure_ascii=False) + "\n"
            return
        sem = asyncio.Semaphore(CONCURRENCY)
        connector = aiohttp.TCPConnector(limit=CONCURRENCY, ttl_dns_cache=300)
        headers = {"User-Agent": "PromoLinkVerifier/1.0 (manual user-submitted link checker)"}
        async with aiohttp.ClientSession(timeout=TIMEOUT, connector=connector, headers=headers) as session:
            tasks = [asyncio.create_task(check_one(session, link, sem)) for link in links]
            completed = 0
            for task in asyncio.as_completed(tasks):
                result = await task
                completed += 1
                yield json.dumps({"type": "result", "result": result, "completed": completed, "total": len(links)}, ensure_ascii=False) + "\n"
        yield json.dumps({"type": "done", "total": len(links)}, ensure_ascii=False) + "\n"
    return StreamingResponse(stream(), media_type="application/x-ndjson")

@app.post("/api/extract-file")
async def extract_file(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".txt"):
        raise HTTPException(400, "Importe un fichier .txt.")
    raw = await file.read(2_000_000)
    try:
        text = raw.decode("utf-8-sig", errors="replace")
    except Exception:
        text = raw.decode(errors="replace")
    return {"text": text[:2_000_000], "count": len(extract_links(text))}

app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
