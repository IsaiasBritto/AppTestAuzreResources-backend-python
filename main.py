import os
import time
import base64
from typing import TYPE_CHECKING, List
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

# Carrega variáveis do arquivo .env (apenas em dev/local)
try:
    from dotenv import load_dotenv  # type: ignore
    load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env", override=False)
except Exception:
    # ok não ter python-dotenv em produção
    pass

app = FastAPI(title="FastAPI Auth + Azure AI")

# Prefer python-jose; fallback para PyJWT
try:
    from jose import jwt  # type: ignore
except Exception:
    try:
        import jwt  # type: ignore
    except Exception as e:
        raise ImportError("Missing JWT library: install 'python-jose' or 'PyJWT'") from e

if TYPE_CHECKING:
    # Imports só para análise estática (não executados)
    from google.oauth2 import id_token  # type: ignore
    from google.auth.transport import requests as grequests  # type: ignore


# ---------------------- Util ----------------------
def env(*names: str, default: str | None = None) -> str | None:
    """Retorna o primeiro valor de env que existir entre os nomes informados."""
    for n in names:
        v = os.getenv(n)
        if v not in (None, ""):
            return v
    return default


# ---------------------- Config / Segredos ----------------------
APP_SECRET = env("APP_JWT_SECRET")
GOOGLE_CLIENT_ID = env(
    "GOOGLE_CLIENT_ID",
    default="256051774317-t96ugs2mr2g79uur3qn07d780q692j1b.apps.googleusercontent.com",
)

# Azure OpenAI
AZ_OPENAI_ENDPOINT = env("AZURE_OPENAI_ENDPOINT", "AZ_OPENAI_ENDPOINT")
AZ_OPENAI_KEY = env("AZURE_OPENAI_KEY", "AZ_OPENAI_KEY")
AZ_OPENAI_DEPLOYMENT = env("AZURE_OPENAI_DEPLOYMENT", default="gpt-4o-mini")
AZ_OPENAI_API_VERSION = env("AZURE_OPENAI_API_VERSION", default="2024-08-01-preview")

# Computer Vision
AZ_VISION_ENDPOINT = env("AZURE_VISION_ENDPOINT", "AZ_VISION_ENDPOINT")
AZ_VISION_KEY = env("AZURE_VISION_KEY", "AZ_VISION_KEY")

# Face
AZ_FACE_ENDPOINT = env("AZURE_FACE_ENDPOINT", "AZ_FACE_ENDPOINT")
AZ_FACE_KEY = env("AZURE_FACE_KEY", "AZ_FACE_KEY")

# Speech (use a região REAL do recurso)
AZ_SPEECH_REGION = env("AZURE_SPEECH_REGION", default="brazilsouth")
AZ_SPEECH_KEY = env("AZURE_SPEECH_KEY", "AZ_SPEECH_KEY")

# Document Intelligence
AZ_DI_ENDPOINT = env("AZURE_DOCINTEL_ENDPOINT", "AZ_DI_ENDPOINT")  # ex.: https://di-dev-IS-001.cognitiveservices.azure.com
AZ_DI_KEY = env("AZURE_DOCINTEL_KEY", "AZ_DI_KEY")

# Validação mínima (falha cedo em prod)
REQUIRED = {
    "APP_JWT_SECRET": APP_SECRET,
    "GOOGLE_CLIENT_ID": GOOGLE_CLIENT_ID,
    "AZURE_OPENAI_ENDPOINT": AZ_OPENAI_ENDPOINT,
    "AZURE_OPENAI_KEY": AZ_OPENAI_KEY,
    "AZURE_VISION_ENDPOINT": AZ_VISION_ENDPOINT,
    "AZURE_VISION_KEY": AZ_VISION_KEY,
    "AZURE_FACE_ENDPOINT": AZ_FACE_ENDPOINT,
    "AZURE_FACE_KEY": AZ_FACE_KEY,
    "AZURE_SPEECH_REGION": AZ_SPEECH_REGION,
    "AZURE_SPEECH_KEY": AZ_SPEECH_KEY,
    "AZURE_DOCINTEL_ENDPOINT": AZ_DI_ENDPOINT,
    "AZURE_DOCINTEL_KEY": AZ_DI_KEY,
}
_missing = [k for k, v in REQUIRED.items() if not v]
if _missing:
    # Em dev/local você pode comentar esse raise. Em produção é melhor falhar cedo.
    raise RuntimeError(f"Variáveis de ambiente faltando: {', '.join(_missing)}")


# ---------------------- Models ----------------------
class ExchangeRequest(BaseModel):
    idToken: str

class ChatMessage(BaseModel):
    role: str
    content: str

class ChatBody(BaseModel):
    messages: List[ChatMessage]


# ---------------------- Endpoints ----------------------
@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/auth/google")
def exchange(req: ExchangeRequest):
    try:
        # lazy import para evitar erro de editor se pacote faltar
        from google.oauth2 import id_token
        from google.auth.transport import requests as grequests
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Missing 'google-auth' package; pip install google-auth",
        )

    try:
        payload = id_token.verify_oauth2_token(
            req.idToken, grequests.Request(), GOOGLE_CLIENT_ID
        )
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid Google ID Token")

    sub = payload["sub"]
    email = payload.get("email")
    now = int(time.time())

    access = jwt.encode(
        {"sub": sub, "email": email, "iat": now, "exp": now + 3600},
        APP_SECRET,
        algorithm="HS256",
    )
    refresh = jwt.encode(
        {"sub": sub, "iat": now, "exp": now + 60 * 60 * 24 * 30},
        APP_SECRET,
        algorithm="HS256",
    )
    return {"accessToken": access, "refreshToken": refresh, "expiresIn": 3600}


@app.post("/ai/chat")
async def ai_chat(b: ChatBody):
    url = (
        f"{AZ_OPENAI_ENDPOINT}/openai/deployments/"
        f"{AZ_OPENAI_DEPLOYMENT}/chat/completions?api-version={AZ_OPENAI_API_VERSION}"
    )
    payload = {
        "messages": [m.model_dump() for m in b.messages],
        "temperature": 0.2,
        "max_tokens": 400,
    }
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(url, headers={"api-key": AZ_OPENAI_KEY}, json=payload)
        # Retorna detalhes se a Azure responder erro
        if r.status_code >= 400:
            return {"error": r.status_code, "details": r.text}
        return r.json()


@app.post("/ai/vision/analyze")
async def vision_analyze(body: dict):
    url = (
        f"{AZ_VISION_ENDPOINT}/computervision/imageanalysis:analyze"
        f"?api-version=2024-02-01&features=read,caption,objects,tags"
    )
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            url,
            headers={"Ocp-Apim-Subscription-Key": AZ_VISION_KEY},
            json={"url": body.get("url")},
        )
        if r.status_code >= 400:
            return {"error": r.status_code, "details": r.text}
        return r.json()


@app.post("/ai/face/detect")
async def face_detect(body: dict):
    url = (
        f"{AZ_FACE_ENDPOINT}/face/v1.0/detect"
        f"?returnFaceAttributes=age,gender,smile,facialHair,glasses,emotion"
    )
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            url,
            headers={
                "Ocp-Apim-Subscription-Key": AZ_FACE_KEY,
                "Content-Type": "application/json",
            },
            json={"url": body.get("url")},
        )
        if r.status_code >= 400:
            return {"error": r.status_code, "details": r.text}
        return r.json()


@app.post("/ai/speech/tts")
async def speech_tts(body: dict):
    text = body.get("text", "Olá mundo da Azure Speech!")
    voice = body.get("voice", "pt-BR-FranciscaNeural")
    ssml = f"<speak version='1.0' xml:lang='pt-BR'><voice name='{voice}'>{text}</voice></speak>"
    url = f"https://{AZ_SPEECH_REGION}.tts.speech.microsoft.com/cognitiveservices/v1"
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            url,
            headers={
                "Ocp-Apim-Subscription-Key": AZ_SPEECH_KEY,
                "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm",
                "Content-Type": "application/ssml+xml",
            },
            content=ssml,
        )
        if r.status_code >= 400:
            return {"error": r.status_code, "details": r.text}
        # Retorna áudio como Base64 (mais padrão que hex)
        audio_b64 = base64.b64encode(r.content).decode("ascii")
        return {"audio_base64": audio_b64}


@app.post("/ai/doc/analyze")
async def doc_analyze(body: dict):
    url = (
        f"{AZ_DI_ENDPOINT}/formrecognizer/documentModels/"
        f"prebuilt-document:analyze?api-version=2024-02-29-preview"
    )
    async with httpx.AsyncClient(timeout=90) as client:
        r = await client.post(
            url,
            headers={
                "Ocp-Apim-Subscription-Key": AZ_DI_KEY,
                "Content-Type": "application/json",
            },
            json={"urlSource": body.get("url")},
        )
        if r.status_code >= 400:
            return {"error": r.status_code, "details": r.text}
        return r.json()
