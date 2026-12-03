"""
JARVIS CORE v2.0 - Command System
JARVIS CLI komutlarının tanımları ve işleyicileri.
"""

from dataclasses import dataclass
from core.logger import log


@dataclass
class Command:
    name: str
    description: str
    category: str
    risk_level: str          # LOW | MEDIUM | HIGH | FORBIDDEN
    requires_confirmation: bool
    usage: str = ""


# ─── KOMUT TANIMI ────────────────────────────────────────────────────

COMMAND_REGISTRY: dict[str, Command] = {
    "/help": Command(
        name="/help",
        description="Tüm JARVIS komutlarını listeler.",
        category="GENERAL",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/help",
    ),
    "/status": Command(
        name="/status",
        description="JARVIS sistem durumunu gösterir.",
        category="GENERAL",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/status",
    ),
    "/projects": Command(
        name="/projects",
        description="Keşfedilen tüm projeleri listeler.",
        category="PROJECT",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/projects",
    ),
    "/project": Command(
        name="/project",
        description="Belirtilen projenin detaylı bilgisini gösterir.",
        category="PROJECT",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/project <proje_adı>",
    ),
    "/memory": Command(
        name="/memory",
        description="Hafızadaki tüm kayıtları listeler.",
        category="MEMORY",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/memory",
    ),
    "/remember": Command(
        name="/remember",
        description="Hafızaya yeni bir değer kaydeder.",
        category="MEMORY",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/remember <anahtar> <değer>",
    ),
    "/forget": Command(
        name="/forget",
        description="Hafızadan bir değeri siler.",
        category="MEMORY",
        risk_level="MEDIUM",
        requires_confirmation=True,
        usage="/forget <anahtar>",
    ),
    "/logs": Command(
        name="/logs",
        description="Son log kayıtlarını gösterir.",
        category="GENERAL",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/logs [n]",
    ),
    "/agents": Command(
        name="/agents",
        description="Kayıtlı tüm JARVIS ajanlarını listeler.",
        category="GENERAL",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/agents",
    ),
    "/policy": Command(
        name="/policy",
        description="Aktif güvenlik politikasını gösterir.",
        category="GENERAL",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/policy",
    ),
    "/scan": Command(
        name="/scan",
        description="Desktop altındaki projeleri yeniden tarar.",
        category="PROJECT",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/scan",
    ),
    "/exit": Command(
        name="/exit",
        description="JARVIS'i kapatır.",
        category="GENERAL",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/exit",
    ),
    # v2.1 komutları
    "/file": Command(
        name="/file",
        description="Dosya işlemleri: list, read, search, info.",
        category="FILE",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/file list <yol> | /file read <yol> | /file search <yol> <pattern> | /file info <yol>",
    ),
    "/system": Command(
        name="/system",
        description="Sistem bilgisi: python, node, git, disk, env, cwd, summary.",
        category="SYSTEM",
        risk_level="LOW",
        requires_confirmation=False,
        usage="/system <python|node|git|disk|env|cwd|summary>",
    ),
    "/exec": Command(
        name="/exec",
        description="Allowlist komutu çalıştır (kısıtlı).",
        category="SYSTEM",
        risk_level="MEDIUM",
        requires_confirmation=False,
        usage="/exec <allowlist_komutu>",
    ),
}


def get_command(name: str) -> Command | None:
    """Komut adına göre Command döndür."""
    return COMMAND_REGISTRY.get(name)


def list_commands() -> list[Command]:
    """Tüm komutları liste olarak döndür."""
    return list(COMMAND_REGISTRY.values())


def format_help() -> str:
    """Tüm komutların yardım metnini formatla."""
    lines = [
        "╔══════════════════════════════════════════════════════╗",
        "║              JARVIS CORE — Komut Listesi             ║",
        "╚══════════════════════════════════════════════════════╝",
        "",
    ]
    categories: dict[str, list[Command]] = {}
    for cmd in COMMAND_REGISTRY.values():
        categories.setdefault(cmd.category, []).append(cmd)

    for cat, cmds in sorted(categories.items()):
        lines.append(f"  [{cat}]")
        for cmd in cmds:
            confirm_tag = " ⚠️ onay" if cmd.requires_confirmation else ""
            lines.append(f"    {cmd.name:<14} — {cmd.description}{confirm_tag}")
            if cmd.usage:
                lines.append(f"    {'':14}   Kullanım: {cmd.usage}")
        lines.append("")

    return "\n".join(lines)


def log_command(cmd_name: str, args: list[str] = None) -> None:
    """Çalıştırılan komutu logla."""
    args_str = " ".join(args) if args else ""
    log(action=f"command: {cmd_name} {args_str}".strip(),
        category="GENERAL", risk="LOW", result="OK")