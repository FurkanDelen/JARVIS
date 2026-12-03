"""
JARVIS CORE v2.3-FINAL — AI Bridge
Yerel Ollama ile baglanti saglar.
Provider durumu: AVAILABLE / PARTIAL / NOT_AVAILABLE
Hicbir API key, secret veya credential iceremez.
"""
import urllib.request
import urllib.error
import json
import socket
import sys
from pathlib import Path
from core.logger import log, log_blocked
from core.security_patterns import check_input_length, check_ai_prompt_length

# ── CONFIG ───────────────────────────────────────────────────────────
OLLAMA_BASE_URL  = "http://127.0.0.1:11434"
OLLAMA_TIMEOUT   = 5       # health check timeout (saniye)
GENERATE_TIMEOUT = int(__import__("os").environ.get("OLLAMA_GENERATE_TIMEOUT", "300"))
MAX_PROMPT_LEN   = 8000    # karakter

# ── PROVIDER STATUS ──────────────────────────────────────────────────
class ProviderStatus:
    AVAILABLE     = "AVAILABLE"
    PARTIAL       = "PARTIAL"       # Sunucu ayakta ama model yok
    NOT_AVAILABLE = "NOT_AVAILABLE" # Sunucu kapalı


def _ollama_get(path: str, timeout: int = OLLAMA_TIMEOUT) -> dict:
    """Ollama HTTP GET — stdlib urllib ile, external dep yok."""
    url = f"{OLLAMA_BASE_URL}{path}"
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as e:
        raise ConnectionError(f"Ollama ulasilamaz: {e.reason}") from e
    except Exception as e:
        raise ConnectionError(f"Ollama hata: {e}") from e


def _ollama_post(path: str, payload: dict, timeout: int = 0) -> dict:
    """Ollama HTTP POST — stdlib urllib ile.
    stream=True payload varsa: satirlari okur, done=True satiri bulunca dondurur.
    stream=False payload varsa: tek seferde okur.
    Her iki modda da GENERATE_TIMEOUT saniye icinde tamamlanmasi gerekir.
    """
    import os, time
    if timeout == 0:
        timeout = int(os.environ.get("OLLAMA_GENERATE_TIMEOUT", str(GENERATE_TIMEOUT)))
    url = f"{OLLAMA_BASE_URL}{path}"

    # stream mode: payload'da stream:true varsa satir satir oku
    use_stream = payload.get("stream", False)
    if use_stream:
        # stream icin payload'u oldugu gibi gonder
        data = json.dumps(payload).encode("utf-8")
    else:
        # stream=False: model tum cevabi uretince gonderir — yavash
        # stream=True'ya forcela: cevabi kendimiz birlestiririz
        modified = dict(payload, stream=True)
        data = json.dumps(modified).encode("utf-8")
        use_stream = True

    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    try:
        deadline = time.time() + timeout
        # urlopen timeout: toplam sure (connection + ilk byte icin)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            full_response = ""
            last_obj = None
            while True:
                if time.time() > deadline:
                    raise ConnectionError(f"OLLAMA_TIMEOUT: timed out after {timeout}s")
                line = resp.readline()
                if not line:
                    break
                try:
                    obj = json.loads(line.decode("utf-8").strip())
                    full_response += obj.get("response", "")
                    last_obj = obj
                    if obj.get("done", False):
                        break
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
            if last_obj is None:
                raise ConnectionError("OLLAMA_EMPTY_STREAM: no data received")
            # Geri donecek objeyi orijinal stream=False formatina donustur
            result = dict(last_obj)
            result["response"] = full_response
            return result
    except urllib.error.URLError as e:
        raise ConnectionError(f"OLLAMA_UNAVAILABLE: {e.reason}") from e
    except (TimeoutError, socket.timeout) as e:
        raise ConnectionError(f"OLLAMA_TIMEOUT: timed out after {timeout}s") from e
    except ConnectionError:
        raise
    except Exception as e:
        raise ConnectionError(f"OLLAMA_POST_ERROR: {e}") from e


def check_status() -> dict:
    """
    Ollama durumunu kontrol et.
    Donus: {status, reachable, models, active_model, model_available}
    """
    try:
        data   = _ollama_get("/api/tags", timeout=OLLAMA_TIMEOUT)
        models = [m["name"] for m in data.get("models", [])]
        # Aktif modeli config'den al (secret degil)
        active = _get_default_model()
        avail  = any(active in m for m in models)
        status = ProviderStatus.AVAILABLE if avail else ProviderStatus.PARTIAL
        return {
            "status":          status,
            "reachable":       True,
            "models":          models,
            "active_model":    active,
            "model_available": avail,
            "error":           None,
        }
    except ConnectionError as e:
        return {
            "status":          ProviderStatus.NOT_AVAILABLE,
            "reachable":       False,
            "models":          [],
            "active_model":    _get_default_model(),
            "model_available": False,
            "error":           str(e),
        }


def _get_default_model() -> str:
    """
    Model ismini environment variable'dan al (secret degil).
    Fallback: bilinen default.
    """
    import os
    return os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct-q4_K_M")


def generate_code(prompt: str, system: str = "", model: str = "",
                  max_tokens: int = 600) -> dict:
    """
    Kod uretimi icin optimize edilmis Ollama cagrisi.
    Daha fazla token, dusuk temperature.

    Her durumda structured dict dondurur — sessiz failure yok.
    Basarili: {"success": True,  "response": "...", "model": "...", "error": None}
    Basarisiz: {"success": False, "response": "",   "model": "...", "error": "OLLAMA_..."}
    """
    import os as _os

    # ── 1. Input validation (AI prompt limiti — user input degil) ────────
    too_long, reason = check_ai_prompt_length(prompt)
    if too_long:
        log_blocked("ai_bridge.generate_code", reason)
        return {"success": False, "response": "", "model": "", "error": reason}
    if not prompt or not prompt.strip():
        return {"success": False, "response": "", "model": "", "error": "EMPTY_PROMPT"}

    # ── 2. Model ve timeout ───────────────────────────────────────────────
    active_model = model or _get_default_model()
    _timeout = int(_os.environ.get("OLLAMA_GENERATE_TIMEOUT", str(GENERATE_TIMEOUT)))

    # ── 3. Payload ────────────────────────────────────────────────────────
    payload = {
        "model":  active_model,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": 0.1,
            "num_predict": max_tokens,
            "num_ctx": 2048,
            "num_gpu": 0,
        },
    }
    if system:
        payload["system"] = system

    # ── 4. HTTP call — dogrudan, thread yok ──────────────────────────────
    log(action=f"ai_bridge.generate_code: {len(prompt)}ch max_tokens={max_tokens}",
        category="CODE", risk="LOW", result="RUNNING")
    try:
        data = _ollama_post("/api/generate", payload, timeout=_timeout)
    except ConnectionError as e:
        err = str(e)
        log(action="ai_bridge.generate_code.error", category="CODE",
            risk="HIGH", result="ERROR", detail=err[:80])
        return {"success": False, "response": "", "model": active_model, "error": err}
    except Exception as e:
        err = f"OLLAMA_UNEXPECTED: {e}"
        log(action="ai_bridge.generate_code.error", category="CODE",
            risk="HIGH", result="ERROR", detail=err[:80])
        return {"success": False, "response": "", "model": active_model, "error": err}

    # ── 5. Response validation ────────────────────────────────────────────
    if not isinstance(data, dict):
        err = f"OLLAMA_INVALID_RESPONSE: expected dict, got {type(data).__name__}"
        log(action="ai_bridge.generate_code.error", category="CODE",
            risk="HIGH", result="ERROR", detail=err[:80])
        return {"success": False, "response": "", "model": active_model, "error": err}

    response = data.get("response", "")
    if not isinstance(response, str):
        err = f"OLLAMA_INVALID_RESPONSE: response field type={type(response).__name__}"
        return {"success": False, "response": "", "model": active_model, "error": err}

    response = response.strip()
    if not response:
        err = "OLLAMA_EMPTY_RESPONSE"
        log(action="ai_bridge.generate_code.empty", category="CODE",
            risk="HIGH", result="ERROR", detail=err)
        return {"success": False, "response": "", "model": active_model, "error": err}

    log(action=f"ai_bridge.generate_code.ok: {len(response)}ch",
        category="CODE", risk="LOW", result="OK")
    return {"success": True, "response": response, "model": active_model, "error": None}


def generate(prompt: str, system: str = "", model: str = "") -> dict:
    """
    Ollama'ya prompt gonder, yanit al.
    Donus: {success, response, model, error}
    Secret loglama yapilmaz.
    """
    # 1. Input uzunluk kontrolu (AI prompt limiti)
    too_long, reason = check_ai_prompt_length(prompt)
    if too_long:
        log_blocked("ai_bridge.generate", reason)
        return {"success": False, "response": "", "model": "", "error": reason}

    # 2. Prompt bos mu?
    if not prompt.strip():
        return {"success": False, "response": "", "model": "", "error": "Bos prompt"}

    active_model = model or _get_default_model()
    payload = {
        "model":   active_model,
        "prompt":  prompt,
        "stream":  False,
        "options": {"temperature": 0.7, "num_predict": 256, "num_ctx": 2048, "num_gpu": 0},
    }
    if system:
        payload["system"] = system

    try:
        log(action=f"ai_bridge.generate: {len(prompt)} chars",
            category="GENERAL", risk="LOW", result="RUNNING")
        data     = _ollama_post("/api/generate", payload, timeout=GENERATE_TIMEOUT)
        response = data.get("response", "").strip()
        log(action=f"ai_bridge.done: {len(response)} chars",
            category="GENERAL", risk="LOW", result="OK")
        return {"success": True, "response": response, "model": active_model, "error": None}
    except ConnectionError as e:
        log(action="ai_bridge.error", category="GENERAL", risk="HIGH",
            result="ERROR", detail=str(e)[:80])
        return {"success": False, "response": "", "model": active_model, "error": str(e)}
    except Exception as e:
        log(action="ai_bridge.error", category="GENERAL", risk="HIGH",
            result="ERROR", detail=str(e)[:80])
        return {"success": False, "response": "", "model": active_model, "error": str(e)}


def is_available() -> bool:
    """Hizli erisilabilirlik kontrolu."""
    return check_status()["status"] != ProviderStatus.NOT_AVAILABLE


# ── Compatibility alias ───────────────────────────────────────────────
class AIBridge:
    """Compatibility wrapper — generate() ve generate_code() proxy."""
    @staticmethod
    def generate(prompt: str, system: str = "", model: str = "") -> dict:
        return generate(prompt, system=system, model=model)

    @staticmethod
    def generate_code(prompt: str, system: str = "", model: str = "",
                      max_tokens: int = 1024) -> dict:
        return generate_code(prompt, system=system, model=model,
                             max_tokens=max_tokens)

    @staticmethod
    def check_status() -> dict:
        return check_status()

    @staticmethod
    def is_available() -> bool:
        return is_available()