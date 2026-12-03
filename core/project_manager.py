"""
JARVIS CORE v2.0 - Project Manager
projects\PROJECT_INDEX.md ve metadata dosyalarını okur.
Secret içeriklerini asla göstermez.
"""

from pathlib import Path
from core.logger import log
from core.policy import is_sensitive_file
from core.jarvis_paths import JARVIS_ROOT, PROJECTS_DIR, USER_DESKTOP

DESKTOP_ROOT = USER_DESKTOP

HIDDEN_FIELDS = {"secret", "password", "token", "api_key", "credential",
                 "auth", "private_key", "bearer"}


def _read_md(filepath: Path) -> str | None:
    """Markdown dosyasını güvenli oku."""
    if is_sensitive_file(str(filepath)):
        log(action=f"blocked sensitive: {filepath.name}",
            category="PROJECT", risk="FORBIDDEN", result="BLOCKED")
        return None
    if not filepath.exists():
        return None
    with open(filepath, "r", encoding="utf-8") as f:
        return f.read()


def _parse_table_rows(md_text: str) -> list[dict]:
    """Markdown tablosundan satırları ayrıştır."""
    rows = []
    headers = []
    for line in md_text.splitlines():
        line = line.strip()
        if line.startswith("|") and "---" not in line:
            cells = [c.strip() for c in line.split("|")[1:-1]]
            if not headers:
                headers = [h.lower().replace(" ", "_").replace("**", "")
                           for h in cells]
            else:
                if len(cells) == len(headers):
                    rows.append(dict(zip(headers, cells)))
    return rows


def list_projects() -> list[dict]:
    """PROJECT_INDEX.md'den proje listesini oku."""
    index_file = PROJECTS_DIR / "PROJECT_INDEX.md"
    content = _read_md(index_file)
    if not content:
        return []
    rows = _parse_table_rows(content)
    projects = [r for r in rows if r.get("proje") and not r.get("proje", "").isdigit()]
    log(action=f"list_projects: {len(projects)} proje",
        category="PROJECT", risk="LOW", result="OK")
    return projects


def get_project(name: str) -> dict | None:
    """Proje adına göre metadata dosyasını oku. Secret alanları göstermez."""
    candidates = [
        name.lower().replace(" ", "-") + ".md",
        name.lower().replace("_", "-") + ".md",
        name.lower() + ".md",
    ]
    content = None
    found_file = None
    for candidate in candidates:
        fp = PROJECTS_DIR / candidate
        if fp.exists():
            content = _read_md(fp)
            found_file = candidate
            break
    if not content:
        log(action=f"get_project: '{name}' bulunamadı",
            category="PROJECT", risk="LOW", result="WARN")
        return None

    result = {"name": name, "source_file": found_file, "raw_sections": {}}
    for row in _parse_table_rows(content):
        alan = row.get("alan", "").lower().strip("*").strip()
        deger = row.get("değer", row.get("deger", "")).strip("*").strip()
        if alan and deger:
            if any(h in alan for h in HIDDEN_FIELDS):
                deger = "[GİZLİ - gösterilmez]"
            if is_sensitive_file(deger):
                deger = f"{deger} [İÇERİK GİZLİ]"
            result[alan] = deger

    current_section = None
    section_lines = []
    for line in content.splitlines():
        if line.startswith("## "):
            if current_section:
                result["raw_sections"][current_section] = "\n".join(section_lines).strip()
            current_section = line[3:].strip()
            section_lines = []
        elif current_section:
            section_lines.append(line)
    if current_section:
        result["raw_sections"][current_section] = "\n".join(section_lines).strip()

    log(action=f"get_project: '{name}' yüklendi",
        category="PROJECT", risk="LOW", result="OK")
    return result


def scan_desktop() -> list[dict]:
    """Desktop altındaki proje klasörlerini tara."""
    if not DESKTOP_ROOT.exists():
        return []
    results = []
    for item in sorted(DESKTOP_ROOT.iterdir()):
        if item.is_dir():
            git_exists = (item / ".git").exists()
            results.append({
                "name": item.name,
                "path": str(item),
                "git": "✅ Evet" if git_exists else "❌ Hayır",
            })
    log(action=f"scan_desktop: {len(results)} klasör",
        category="PROJECT", risk="LOW", result="OK")
    return results


def format_project_list(projects: list[dict]) -> str:
    """Proje listesini konsol çıktısı için formatla."""
    if not projects:
        return "  Hiç proje bulunamadı."
    lines = [f"  {'#':<4} {'Proje':<25} {'Teknoloji':<25} {'Git':<6} {'Durum'}"]
    lines.append("  " + "─" * 72)
    for i, p in enumerate(projects, 1):
        name  = p.get("proje", p.get("name", "?"))[:24]
        tech  = p.get("teknoloji", "?")[:24]
        git   = p.get("git", "?")[:5]
        status = p.get("durum", "?")[:15]
        lines.append(f"  {i:<4} {name:<25} {tech:<25} {git:<6} {status}")
    return "\n".join(lines)


def format_project_detail(project: dict) -> str:
    """Proje detayını konsol çıktısı için formatla."""
    if not project:
        return "  Proje bulunamadı."
    lines = [
        f"\n  ┌─ Proje       : {project.get('name', '?')}",
        f"  ├─ Kaynak      : {project.get('source_file', '?')}",
        f"  ├─ Yol         : {project.get('path', project.get('yol', '?'))}",
        f"  ├─ Teknoloji   : {project.get('detected_technology', project.get('teknoloji', '?'))}",
        f"  ├─ Tür         : {project.get('project_type', '?')}",
        f"  ├─ Git         : {project.get('git_repository', project.get('git', '?'))}",
        f"  ├─ Paket Yön.  : {project.get('package_manager', '?')}",
        f"  └─ Son Güncell : {project.get('last_modified', '?')}",
    ]
    sections = project.get("raw_sections", {})
    for sec in ["Giriş Noktaları (entry_points)", "Önemli Dosyalar", "JARVIS Notları"]:
        if sec in sections and sections[sec]:
            lines.append(f"\n  [{sec}]")
            for ln in sections[sec].splitlines()[:8]:
                lines.append(f"    {ln}")
    return "\n".join(lines)