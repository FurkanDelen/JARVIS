"""
JARVIS CORE — Project Workspace Manager
========================================
Varsayilan proje dizinini yonetir.

VS Code aktif workspace algılama: BU MIMARIDE GUVENLIR DEGIL.
VS Code IPC/process okuma Windows'ta tutarsiz. Konfigürasyon tabanli
varsayilan kullanilir.

Konfigürasyon onceligi (ilk bulunan kazanir):
  1. Env var: JARVIS_DEFAULT_PROJECT_DIR
  2. Windows registry HKCU\\Environment (bot ile ayni mekanizma)
  3. config/workspace.json > default_project_dir

Explicit Telegram mesaji her zaman config'den once gelir.
None dondugunde bot kullaniciya hedef dizin sormali.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from core.jarvis_paths import JARVIS_ROOT

_CONFIG_FILE = JARVIS_ROOT / "config" / "workspace.json"
_ENV_KEY     = "JARVIS_DEFAULT_PROJECT_DIR"


# ── Okuma ────────────────────────────────────────────────────────────────────

def _read_registry_fallback(key: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            val, _ = winreg.QueryValueEx(k, key)
            return str(val).strip()
    except Exception:
        return ""


def _read_from_config_file() -> str:
    try:
        if _CONFIG_FILE.exists():
            data = json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
            return str(data.get("default_project_dir", "")).strip()
    except Exception:
        pass
    return ""


def _is_subpath(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _validate_project_dir(raw: str) -> Optional[Path]:
    """
    Dizin yolunu dogrula:
      - Mutlak yol olmali
      - JARVIS_ROOT olmamali
      - Dizin olmali; yoksa ve ebeveyni varsa olusturulur
      - Null byte / UNC olmamali
    """
    if not raw or not raw.strip():
        return None
    raw = raw.strip().strip('"\'')
    if "\x00" in raw:
        return None
    if raw.startswith("\\\\"):
        return None
    if not os.path.isabs(raw):
        return None
    try:
        p = Path(raw).resolve()
    except Exception:
        return None
    # JARVIS deposu proje dizini olamaz
    jarvis = JARVIS_ROOT.resolve()
    if p == jarvis or _is_subpath(p, jarvis):
        return None
    # Dizin yoksa ama ebeveyni varsa oluşturulabilir — izin ver
    if not p.exists():
        if p.parent.exists():
            try:
                p.mkdir(parents=True, exist_ok=True)
            except Exception:
                return None
        else:
            return None
    if not p.is_dir():
        return None
    return p


def get_default_project_dir() -> Optional[Path]:
    """
    Varsayilan proje dizinini dogrulayarak dondur.
    JARVIS_ROOT kesinlikle dondurulmaz.
    """
    raw = (
        os.environ.get(_ENV_KEY, "").strip()
        or _read_registry_fallback(_ENV_KEY)
        or _read_from_config_file()
    )
    if not raw:
        return None
    return _validate_project_dir(raw)


# ── Yazma ────────────────────────────────────────────────────────────────────

def set_default_project_dir(path: str) -> tuple[bool, str]:
    """
    Varsayilan proje dizinini config/workspace.json'a kaydet.
    Returns: (True, dizin_yolu) veya (False, hata_mesaji)
    """
    validated = _validate_project_dir(path)
    if validated is None:
        raw = path.strip() if path else ""
        if not raw:
            return False, "Dizin yolu bos olamaz."
        if not os.path.isabs(raw):
            return False, f"Mutlak yol gerekli: {raw[:80]}"
        try:
            p = Path(raw).resolve()
        except Exception:
            return False, f"Yol cozumlenemedi: {raw[:80]}"
        jarvis = JARVIS_ROOT.resolve()
        if p == jarvis or _is_subpath(p, jarvis):
            return False, "JARVIS deposu proje dizini olarak ayarlanamaz."
        if not p.exists():
            return False, f"Dizin bulunamadi: {raw[:80]}"
        return False, f"Gecersiz proje dizini: {raw[:80]}"
    try:
        _CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        data: dict = {}
        if _CONFIG_FILE.exists():
            try:
                data = json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        data["default_project_dir"] = str(validated)
        tmp = _CONFIG_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(_CONFIG_FILE)
        return True, str(validated)
    except Exception as exc:
        return False, f"Yazilamadi: {type(exc).__name__}: {str(exc)[:80]}"


def clear_default_project_dir() -> bool:
    """Varsayilan proje dizinini config'den sil."""
    try:
        if _CONFIG_FILE.exists():
            data = json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
            data.pop("default_project_dir", None)
            tmp = _CONFIG_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            tmp.replace(_CONFIG_FILE)
        return True
    except Exception:
        return False


# ── Durum raporu ─────────────────────────────────────────────────────────────

def workspace_status() -> dict:
    """Mevcut workspace yapilandirmasini raporla. Gizli veri icermez."""
    from_env  = bool(os.environ.get(_ENV_KEY, "").strip())
    from_reg  = bool(_read_registry_fallback(_ENV_KEY))
    from_file = bool(_read_from_config_file())
    resolved  = get_default_project_dir()
    return {
        "default_project_dir": str(resolved) if resolved else None,
        "source": (
            "env_var"     if from_env  else
            "registry"    if from_reg  else
            "config_file" if from_file else
            "none"
        ),
        "vs_code_detection": "not_implemented",
        "vs_code_detection_note": (
            "VS Code aktif workspace algılamasi bu mimaride guvenilir degil. "
            "JARVIS_DEFAULT_PROJECT_DIR env var veya config/workspace.json kullanin."
        ),
        "config_file": str(_CONFIG_FILE),
    }


# ── cwd secim yardimcisi ──────────────────────────────────────────────────────

def resolve_run_dir(explicit_target: Optional[Path],
                    req_hash: str) -> tuple[Optional[Path], str]:
    """
    Cline'a verilecek cwd'yi belirle.

    Oncelik:
      1. explicit_target — Telegram mesajindan parse edildi
      2. get_default_project_dir() — env/registry/config
      3. None — bot kullaniciya geri bildirim vermeli

    Returns:
        (path_or_None, kaynak)
        kaynak: "explicit" | "default_config" | "none"

    NOT: req_hash bazli JARVIS workspace fallback artik kullanilmiyor.
    """
    if explicit_target is not None:
        return explicit_target, "explicit"
    default = get_default_project_dir()
    if default is not None:
        return default, "default_config"
    return None, "none"
