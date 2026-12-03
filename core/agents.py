"""
JARVIS CORE v2.0 - Agent Registry
Tüm ajanların tanımlandığı merkezi kayıt sistemi.
Şimdilik ajanlar gerçek işlem yapmaz; sadece registry üzerinden tanımlanır.
"""

from dataclasses import dataclass, field
from enum import Enum
from core.logger import log


class AgentStatus(Enum):
    PLANNED = "PLANNED"
    STUB = "STUB"
    ACTIVE = "ACTIVE"


@dataclass
class Agent:
    name: str
    description: str
    category: str
    status: AgentStatus
    capabilities: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def can_handle(self, task_category: str) -> bool:
        return task_category.upper() == self.category.upper()

    def run(self, command: str, context: dict = None) -> dict:
        """Ajan görevi çalıştır. Şimdilik stub."""
        if self.status == AgentStatus.PLANNED:
            msg = f"{self.name} henüz uygulanmadı (PLANNED)."
            log(action=f"agent.run: {self.name}", category=self.category,
                risk="LOW", result="STUB", detail=msg)
            return {"success": False, "message": msg, "agent": self.name}
        msg = f"{self.name} stub modunda çalıştı. Komut: {command}"
        log(action=f"agent.run: {self.name}", category=self.category,
            risk="LOW", result="STUB", detail=msg)
        return {"success": True, "message": msg, "agent": self.name,
                "status": "STUB - gerçek işlem yapılmadı"}


AGENT_REGISTRY: dict[str, Agent] = {

    "CodingAgent": Agent(
        name="CodingAgent",
        description="Kod yazma, düzeltme, refactoring ve analiz görevleri.",
        category="CODE", status=AgentStatus.STUB,
        capabilities=["Python, JS, Dart, MQL5 dosyalarını okur", "Hata tespiti yapar", "Kod yazar ve düzenler"],
        limitations=["Secret içeren dosyaları okumaz", "Büyük refactor için onay ister"],
    ),

    "FileAgent": Agent(
        name="FileAgent",
        description="Dosya sistemi işlemleri — okuma, oluşturma, düzenleme.",
        category="FILE", status=AgentStatus.STUB,
        capabilities=["Dosya ve klasör oluşturur", "Dosya içeriğini okur", "Klasör yapısını listeler"],
        limitations=["Silme için kullanıcı onayı ister", "Hassas dosyaları içerik bazında okumaz"],
    ),

    "ResearchAgent": Agent(
        name="ResearchAgent",
        description="Bilgi araştırma, dökümantasyon okuma ve açıklama.",
        category="RESEARCH", status=AgentStatus.STUB,
        capabilities=["Web araması yapar", "URL içeriği okur ve özetler"],
        limitations=["Telif hakkı korumalı içeriği kopyalamaz"],
    ),

    "SystemAgent": Agent(
        name="SystemAgent",
        description="Windows sistem işlemleri ve ortam yönetimi.",
        category="SYSTEM", status=AgentStatus.STUB,
        capabilities=["PowerShell komutları çalıştırır", "Sistem bilgisi toplar"],
        limitations=["Execution Policy değişikliği için onay ister", "UAC işlemlerini doğrudan yapamaz"],
    ),

    "GitAgent": Agent(
        name="GitAgent",
        description="Git ve GitHub işlemleri.",
        category="GIT", status=AgentStatus.STUB,
        capabilities=["git status/log/diff sorgular", "git add/commit çalıştırır", ".gitignore oluşturur"],
        limitations=["git push için onay ister", "git push --force yasak"],
    ),

    "LocalAIAgent": Agent(
        name="LocalAIAgent",
        description="Yerel AI model entegrasyonu (Ollama, RAG, embedding).",
        category="AI", status=AgentStatus.PLANNED,
        capabilities=["Ollama üzerinden local model çağırır", "RAG sorgusu yapar"],
        limitations=["Ollama çalışmadan kullanılamaz", "Henüz uygulanmadı (v3.0 hedefi)"],
    ),

    "MemoryAgent": Agent(
        name="MemoryAgent",
        description="Oturumlar arası bağlam ve hafıza yönetimi.",
        category="MEMORY", status=AgentStatus.STUB,
        capabilities=["Hafızaya değer kaydeder", "Hafızadan değer okur"],
        limitations=["Secret hafızaya almaz", "Hafıza dosyalarını onaysız silmez"],
    ),
}


def get_agent(name: str) -> Agent | None:
    return AGENT_REGISTRY.get(name)


def get_agent_for_category(category: str) -> Agent | None:
    for agent in AGENT_REGISTRY.values():
        if agent.can_handle(category):
            return agent
    return None


def list_agents() -> list[dict]:
    return [
        {"name": a.name, "description": a.description,
         "category": a.category, "status": a.status.value}
        for a in AGENT_REGISTRY.values()
    ]


# ─── v2.1 GERCEK AGENT DISPATCH ─────────────────────────────────────

def dispatch_file(operation: str, **kwargs) -> dict:
    """
    FileAgent dispatch — v2.1 gercek implementasyon.
    operations: list | read | search | info
    """
    from core.file_agent import list_directory, read_file, search_files, file_info
    from core.policy import check, PolicyResult

    op_policy_map = {
        "list": "file_read",
        "read": "file_read",
        "search": "file_read",
        "info": "file_read",
    }
    policy_key = op_policy_map.get(operation, "file_read")
    decision = check(policy_key)
    if decision.result == PolicyResult.BLOCKED:
        return {"success": False, "error": decision.reason, "blocked": True}

    if operation == "list":
        return list_directory(kwargs.get("path", "."))
    elif operation == "read":
        return read_file(kwargs.get("path", ""), kwargs.get("max_lines", 200))
    elif operation == "search":
        return search_files(kwargs.get("root", "."), kwargs.get("pattern", ""),
                            kwargs.get("extensions"), kwargs.get("max_results", 50))
    elif operation == "info":
        return file_info(kwargs.get("path", ""))
    else:
        return {"success": False, "error": f"Bilinmeyen file operation: {operation}"}


def dispatch_system(operation: str, **kwargs) -> dict:
    """
    SystemAgent dispatch — v2.1 gercek implementasyon.
    operations: python | node | git | disk | env | cwd | summary
    """
    from core.system_agent import (get_python_version, get_node_version,
                                    get_git_version, get_disk_info,
                                    get_env_var_names, get_cwd, get_system_summary)
    ops = {
        "python": get_python_version,
        "node": get_node_version,
        "git": get_git_version,
        "disk": get_disk_info,
        "env": get_env_var_names,
        "cwd": get_cwd,
        "summary": get_system_summary,
    }
    fn = ops.get(operation)
    if not fn:
        return {"success": False, "error": f"Bilinmeyen system operation: {operation}"}
    return fn()