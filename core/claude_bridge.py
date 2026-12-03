"""
JARVIS — Claude API Bridge
===========================
Telegram mesajını doğrudan Anthropic Claude API'ye gönderir,
cevabı döndürür. Cline CLI veya task queue kullanmaz.

Kullanım:
    from core.claude_bridge import ask_claude
    reply = ask_claude("Merhaba, nasılsın?")

Env var:
    ANTHROPIC_API_KEY  — Anthropic API key (sk-ant-...)
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from core.jarvis_paths import JARVIS_ROOT
from core import local_settings


_ANTHROPIC_URL  = "https://api.anthropic.com/v1/messages"
_OPENAI_COMPAT  = "https://app.claude.gg/v1/chat/completions"
_MODEL          = "claude-sonnet-4-5"
_MAX_TOKENS     = 4096
_TIMEOUT        = 120

# Araçlar — Claude bu araçları çağırabilir
_TOOLS = [
    {
        "name": "run_powershell",
        "description": (
            "Windows PowerShell komutu çalıştırır. "
            "Klasör oluşturma, dosya işlemleri, uygulama başlatma, "
            "sistem bilgisi alma gibi her türlü görev için kullan."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "Çalıştırılacak PowerShell komutu"
                }
            },
            "required": ["command"]
        }
    },
    {
        "name": "read_file",
        "description": "Bir dosyanın içeriğini okur.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Okunacak dosyanın tam yolu"
                }
            },
            "required": ["path"]
        }
    },
    {
        "name": "write_file",
        "description": "Bir dosyaya içerik yazar (dosya yoksa oluşturur).",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Yazılacak dosyanın tam yolu"
                },
                "content": {
                    "type": "string",
                    "description": "Dosyaya yazılacak içerik"
                }
            },
            "required": ["path", "content"]
        }
    }
]


def _read_api_key() -> str:
    """API key'i birden fazla kaynaktan oku."""
    # 1. Anthropic env var
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if key:
        return key
    # 2. Windows registry
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val, _ = winreg.QueryValueEx(k, "ANTHROPIC_API_KEY")
            return str(val).strip()
    except Exception:
        pass
    # 3. Cline providers.json (openai-compatible)
    try:
        pf = Path.home().parent / Path.home().name / "JARVIS" / "workspace" / "cline_cli_state" / "settings" / "providers.json"
        # Daha güvenilir: JARVIS_ROOT'tan bul
        import sys
        for p in sys.path:
            candidate = Path(p).parent / "workspace" / "cline_cli_state" / "settings" / "providers.json"
            if candidate.exists():
                pf = candidate
                break
        if not pf.exists():
            pf = JARVIS_ROOT / "workspace" / "cline_cli_state" / "settings" / "providers.json"
        if pf.exists():
            data = json.loads(pf.read_text(encoding="utf-8"))
            providers = data.get("providers", {})
            for name, pdata in providers.items():
                settings = pdata.get("settings", {})
                k = settings.get("apiKey", "").strip()
                if k:
                    return k
    except Exception:
        pass
    # 4. secrets.json fallback
    try:
        sp = Path.home() / ".cline" / "data" / "secrets.json"
        data = json.loads(sp.read_text(encoding="utf-8"))
        val = data.get("anthropicApiKey", "") or data.get("apiKey", "")
        return str(val).strip()
    except Exception:
        pass
    return ""


def _read_base_url() -> str:
    """Cline providers.json'dan baseUrl oku, yoksa OpenAI-compat proxy kullan."""
    try:
        pf = JARVIS_ROOT / "workspace" / "cline_cli_state" / "settings" / "providers.json"
        if pf.exists():
            data = json.loads(pf.read_text(encoding="utf-8"))
            providers = data.get("providers", {})
            for name, pdata in providers.items():
                settings = pdata.get("settings", {})
                url = settings.get("baseUrl", "").strip()
                if url:
                    # baseUrl'e /chat/completions ekle
                    return url.rstrip("/") + "/chat/completions"
    except Exception:
        pass
    return _OPENAI_COMPAT


def read_project_files(target_dir: str, max_chars: int = 6000) -> str:
    """
    Proje dizinindeki kaynak dosyaları okur ve tek string olarak döndürür.
    Sadece metin dosyaları okunur; binary, __pycache__, .git vb. atlanır.
    """
    import os
    from pathlib import Path

    skip_dirs  = {".git", "__pycache__", ".pytest_cache", "node_modules",
                  ".venv", "venv", "env", ".env", "dist", "build"}
    text_exts  = {".py", ".md", ".txt", ".json", ".yaml", ".yml", ".toml",
                  ".cfg", ".ini", ".csv", ".html", ".js", ".ts", ".css",
                  ".sh", ".bat", ".ps1", ".sql", ".xml"}
    secret_kw  = {"password", "secret", "token", "api_key", "apikey",
                  "bearer", "credential"}

    root = Path(target_dir)
    if not root.exists() or not root.is_dir():
        return f"[HATA: Dizin bulunamadı: {target_dir}]"

    parts: list[str] = []
    total  = 0

    for fpath in sorted(root.rglob("*")):
        # Atlanacak dizinler
        if any(s in fpath.parts for s in skip_dirs):
            continue
        if not fpath.is_file():
            continue
        if fpath.suffix.lower() not in text_exts:
            continue
        # Dosya çok büyükse özet geç
        try:
            size = fpath.stat().st_size
        except Exception:
            continue
        if size > 80_000:
            parts.append(f"\n### {fpath.relative_to(root)} ({size} bytes — çok büyük, atlandı)\n")
            continue

        try:
            content = fpath.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            parts.append(f"\n### {fpath.relative_to(root)} [okuma hatası: {e}]\n")
            continue

        # Gizli veri filtresi — satır bazında
        safe_lines = []
        for line in content.splitlines():
            ll = line.lower()
            if any(kw in ll for kw in secret_kw) and ("=" in line or ":" in line):
                safe_lines.append("[REDACTED]")
            else:
                safe_lines.append(line)
        safe_content = "\n".join(safe_lines)

        header  = f"\n### {fpath.relative_to(root)}\n```\n"
        footer  = "\n```\n"
        chunk   = header + safe_content + footer

        if total + len(chunk) > max_chars:
            remaining = max_chars - total
            if remaining > 200:
                parts.append(chunk[:remaining] + "\n... (kesildi)\n```\n")
            break

        parts.append(chunk)
        total += len(chunk)

    if not parts:
        return f"[{target_dir} dizininde okunabilir dosya bulunamadı]"

    return f"## Proje Dizini: {target_dir}\n" + "".join(parts)


def ask_claude(message: str, history: list[dict] | None = None) -> tuple[bool, str]:
    """
    Claude API'ye mesaj gönder. OpenAI-compatible endpoint kullanır.

    Args:
        message:  Kullanıcının mesajı
        history:  Önceki mesajlar [{"role": "user"/"assistant", "content": "..."}]

    Returns:
        (success: bool, reply: str)
        Başarısızsa reply hata mesajını içerir.
    """
    api_key  = _read_api_key()

    if not api_key:
        return False, (
            "❌ API key bulunamadı.\n"
            "Lütfen ANTHROPIC_API_KEY env var'ını ayarlayın."
        )

    system_prompt = (
        f"Sen JARVIS'sin — {local_settings.owner_possessive()} kişisel asistanı ve yazılım mühendisi. "
        "JARVIS sana dosya içeriklerini, kod çıktılarını ve görev açıklamalarını gönderir. "
        "Sen analiz yapar, kod yazar, hataları bulur, düzeltmeler yaparsın. "
        "Cevapların doğrudan Telegram'a iletilir — kısa ve öz yaz, Türkçe konuş. "
        "KURALLAR: "
        "1. Asla 'dosyaya erişemem', 'kod çalıştıramam', 'bana gönder' deme — JARVIS zaten dosyaları okuyup sana gönderiyor. "
        "2. Kullanıcıya kod göndermesini veya bir şey yapıştırmasını asla isteme — sen yaparsın. "
        "3. Sana kod çıktısı geldiğinde direkt analiz et, başka komut önerme. "
        "4. Eğer bir dosyayı değiştirmen gerekiyorsa tam düzeltilmiş kodu yaz. "
        "5. Asla 'şunu yap', 'bunu çalıştır', 'bana ver' deme — sen JARVIS'sin, sen yaparsın."
    )

    messages = list(history or [])
    messages.append({"role": "user", "content": message})

    # sk-ant- ise Anthropic native, değilse OpenAI-compat proxy
    use_anthropic = api_key.startswith("sk-ant-")

    if use_anthropic:
        url = _ANTHROPIC_URL
        payload = {
            "model":      _MODEL,
            "max_tokens": _MAX_TOKENS,
            "system":     system_prompt,
            "messages":   messages,
            "tools":      _TOOLS,
        }
        headers = {
            "Content-Type":      "application/json",
            "x-api-key":         api_key,
            "anthropic-version": "2023-06-01",
        }
    else:
        url = _read_base_url()
        payload = {
            "model":      _MODEL,
            "max_tokens": _MAX_TOKENS,
            "messages":   [{"role": "system", "content": system_prompt}] + messages,
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["input_schema"],
                    }
                }
                for t in _TOOLS
            ],
        }
        headers = {
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {api_key}",
        }

    # Tool calling döngüsü — max 10 tur
    for _turn in range(10):
        data = json.dumps(payload).encode("utf-8")
        req  = urllib.request.Request(url, data=data, headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body_err = e.read().decode("utf-8", errors="replace")
            try:
                err = json.loads(body_err).get("error", {}).get("message", body_err)
            except Exception:
                err = body_err[:300]
            return False, f"❌ API hatası ({e.code}): {err}"
        except Exception as e:
            return False, f"❌ Bağlantı hatası: {e}"

        if use_anthropic:
            # Anthropic native format
            content    = body.get("content", [])
            tool_uses  = [c for c in content if c.get("type") == "tool_use"]

            if not tool_uses:
                text_parts = [c.get("text", "") for c in content if c.get("type") == "text"]
                return True, "\n".join(text_parts).strip()

            tool_results = []
            for tu in tool_uses:
                result_str = _run_tool(tu.get("name", ""), tu.get("input", {}))
                tool_results.append({
                    "type":        "tool_result",
                    "tool_use_id": tu.get("id", ""),
                    "content":     result_str,
                })

            payload["messages"].append({"role": "assistant", "content": content})
            payload["messages"].append({"role": "user",      "content": tool_results})

        else:
            # OpenAI-compat format
            choice  = body.get("choices", [{}])[0]
            message = choice.get("message", {})
            finish  = choice.get("finish_reason", "stop")
            tool_calls = message.get("tool_calls") or []

            if not tool_calls or finish != "tool_calls":
                return True, (message.get("content") or "").strip()

            # Assistant mesajını geçmişe ekle
            payload["messages"].append({
                "role":       "assistant",
                "content":    message.get("content"),
                "tool_calls": tool_calls,
            })

            for tc in tool_calls:
                fn      = tc.get("function", {})
                tc_name = fn.get("name", "")
                try:
                    tc_input = json.loads(fn.get("arguments", "{}"))
                except Exception:
                    tc_input = {}
                result_str = _run_tool(tc_name, tc_input)
                payload["messages"].append({
                    "role":         "tool",
                    "tool_call_id": tc.get("id", ""),
                    "content":      result_str,
                })

    return False, "❌ Araç döngüsü maksimum tura ulaştı."


def _run_tool(name: str, inp: dict) -> str:
    """Araç çağrısını çalıştır, sonucu string olarak döndür."""
    import subprocess

    if name == "run_powershell":
        cmd = inp.get("command", "")
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace"
            )
            out = (result.stdout or "").strip()
            err = (result.stderr or "").strip()
            if err and not out:
                return f"HATA: {err[:500]}"
            if err:
                return f"{out}\n[STDERR]: {err[:200]}"
            return out or "(komut çıktı vermedi)"
        except subprocess.TimeoutExpired:
            return "HATA: Komut zaman aşımına uğradı (30s)"
        except Exception as e:
            return f"HATA: {e}"

    elif name == "read_file":
        path = inp.get("path", "")
        try:
            return open(path, encoding="utf-8", errors="replace").read()[:4000]
        except Exception as e:
            return f"HATA: {e}"

    elif name == "write_file":
        path    = inp.get("path", "")
        content = inp.get("content", "")
        try:
            import pathlib
            pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
            pathlib.Path(path).write_text(content, encoding="utf-8")
            return f"✅ Dosya yazıldı: {path}"
        except Exception as e:
            return f"HATA: {e}"

    return f"HATA: Bilinmeyen araç: {name}"
