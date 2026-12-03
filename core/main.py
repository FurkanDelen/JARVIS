"""
JARVIS CORE v2.0 - Main CLI
Calistir: cd JARVIS dizini, sonra: python -m core.main
"""

import sys
from pathlib import Path

# jarvis_paths ilk import — diger moduller buna bagimli
_CORE = Path(__file__).parent
_ROOT = _CORE.parent
sys.path.insert(0, str(_ROOT))

from core.jarvis_paths import JARVIS_ROOT, validate_startup, check_python_version
from core.logger import log, get_recent_logs, list_log_files
from core.policy import get_policy_summary
from core.memory import init_memory, remember, recall, forget, list_keys, get_memory_status
from core.agents import list_agents
from core.commands import format_help, log_command
from core.router import route
from core.project_manager import (
    list_projects, get_project, scan_desktop,
    format_project_list, format_project_detail
)

JARVIS_VERSION = "2.3-FINAL"
PYTHON_VERSION = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
BANNER = f"\n========================================\n        JARVIS CORE v{JARVIS_VERSION}\n========================================\n"


def print_status() -> None:
    policy = get_policy_summary()
    mem = get_memory_status()
    log_files = list_log_files()
    print(f"\n  Versiyon     : JARVIS CORE v{JARVIS_VERSION}")
    print(f"  Python       : {PYTHON_VERSION}")
    print(f"  JARVIS Root  : {JARVIS_ROOT}")
    print(f"  projects/    : {'OK' if (JARVIS_ROOT / 'projects').exists() else 'EKSIK'}")
    print(f"  Hafiza       : {'OK' if mem['exists'] else 'EKSIK'} ({mem['entry_count']} kayit)")
    print(f"  Policy       : {policy['security_level']} | {policy['total_rules']} kural")
    print(f"  Loglar       : {len(log_files)} dosya\n")


def _handle_memory_commands(cmd: str, args: list) -> None:
    if cmd == "/memory":
        log_command("/memory")
        keys = list_keys()
        status = get_memory_status()
        print(f"\n  Hafiza: {status['entry_count']} kayit | Anahtarlar: {', '.join(keys) if keys else 'Bos'}\n")
    elif cmd == "/remember":
        if len(args) < 2:
            print("  Kullanim: /remember <anahtar> <deger>")
        else:
            result = remember(args[0], " ".join(args[1:]))
            print(f"\n  {'OK' if result['success'] else 'HATA'}: {result['message']}\n")
    elif cmd == "/forget":
        if not args:
            print("  Kullanim: /forget <anahtar>")
        else:
            c = input(f"  '{args[0]}' silinecek. Onay? (evet/hayir): ").strip().lower()
            if c in ("evet", "e", "yes", "y"):
                result = forget(args[0])
                print(f"\n  {'OK' if result['success'] else 'HATA'}: {result['message']}\n")
            else:
                print("  Iptal.\n")
    elif cmd == "/recall":
        if not args:
            print("  Kullanim: /recall <anahtar>")
        else:
            result = recall(args[0])
            if result["success"]:
                print(f"\n  {args[0]} = {result['value']}  ({result.get('updated','?')})\n")
            else:
                print(f"\n  {result['message']}\n")


from core.project_runner import ProjectRunner as _PR
_runner = _PR()
_PR_instance = _runner

def handle_command(user_input: str) -> bool:
    raw = user_input.strip()
    if not raw:
        return True
    parts = raw.split()
    cmd = parts[0].lower()
    args = parts[1:]

    if cmd == "/exit":
        log(action="JARVIS session ended", category="GENERAL", risk="LOW", result="OK")
        print("\n  JARVIS kapaniyor.\n")
        return False
    elif cmd == "/help":
        print(format_help())
    elif cmd == "/status":
        print_status()
    elif cmd == "/projects":
        log_command("/projects")
        projects = list_projects()
        if projects:
            print(f"\n  {len(projects)} proje:\n")
            print(format_project_list(projects))
        else:
            print("\n  Desktop taranıyor...\n")
            for f in scan_desktop():
                print(f"  {f['name']:<30} {f['git']}")
        print()
    elif cmd == "/project":
        if not args:
            print("  Kullanim: /project start <istek> | status | pause | resume | cancel | <proje_adi>")
        elif args[0].lower() == "start":
            prompt = " ".join(args[1:]).strip().strip('"').strip("'")
            if not prompt:
                print("  [JARVIS] Hata: Bos prompt kabul edilmez.")
            else:
                log_command("/project start", [prompt[:40]])
                result = _PR_instance.start(prompt)
                print(f"  [JARVIS] {result}")
        elif args[0].lower() == "status":
            log_command("/project status")
            st = _PR_instance.status()
            print(f"\n  [JARVIS PROJECT STATUS]")
            for k, v in st.items():
                print(f"  {k}: {v}")
        elif args[0].lower() == "pause":
            log_command("/project pause")
            print(f"  [JARVIS] {_PR_instance.pause()}")
        elif args[0].lower() == "resume":
            log_command("/project resume")
            print(f"  [JARVIS] {_PR_instance.resume()}")
        elif args[0].lower() == "cancel":
            log_command("/project cancel")
            print(f"  [JARVIS] {_PR_instance.cancel()}")
        else:
            log_command("/project", args)
            print(format_project_detail(get_project(" ".join(args))))
        print()
    elif cmd in ("/memory", "/remember", "/forget", "/recall"):
        _handle_memory_commands(cmd, args)
    elif cmd == "/logs":
        log_command("/logs")
        n = int(args[0]) if args and args[0].isdigit() else 15
        entries = get_recent_logs(n)
        files = list_log_files()
        print(f"\n  Dosyalar: {', '.join(files) if files else 'Yok'}")
        print(f"  Son {n} kayit:\n")
        for e in entries:
            print(f"  {e['timestamp']}  {e['category']:<9} {e['risk']:<8} {e['action'][:34]:<35} {e['result']}")
        if not entries:
            print("  Henuz kayit yok.")
        print()
    elif cmd == "/agents":
        log_command("/agents")
        agents = list_agents()
        print(f"\n  Ajanlar ({len(agents)}):\n")
        for a in agents:
            print(f"  [{a['status']:<7}] {a['name']:<18} {a['category']:<10} {a['description']}")
        print()
    elif cmd == "/policy":
        log_command("/policy")
        print()
        for k, v in get_policy_summary().items():
            print(f"  {k:<30}: {v}")
        print()
    elif cmd == "/scan":
        log_command("/scan")
        folders = scan_desktop()
        print(f"\n  {'Klasor':<35} Git")
        print("  " + "-" * 44)
        for f in folders:
            print(f"  {f['name']:<35} {f['git']}")
        print(f"\n  Toplam: {len(folders)} klasor\n")
    elif cmd == "/file":
        if not args:
            print("  Kullanim: /file <list|read|search|info> <yol> [pattern]")
        else:
            from core.agents import dispatch_file
            op = args[0].lower()
            if op == "list":
                path = " ".join(args[1:]) if len(args) > 1 else "."
                r = dispatch_file("list", path=path)
                if r["success"]:
                    print(f"\n  {r['path']} — {r['count']} item:")
                    for item in r["items"]:
                        sens = " [HASSAS]" if item["sensitive"] else ""
                        sz = f"  {item['size']}b" if item["size"] else ""
                        print(f"  {'[D]' if item['type']=='dir' else '[F]'} {item['name']}{sz}{sens}")
                else:
                    print(f"\n  HATA: {r['error']}")
            elif op == "read":
                path = " ".join(args[1:]) if len(args) > 1 else ""
                r = dispatch_file("read", path=path)
                if r["success"]:
                    print(f"\n  {r['path']} ({r['lines']} satir):\n")
                    print(r["content"][:2000])
                    if r.get("truncated"):
                        print(f"\n  ... (gosterilen: {r['shown_lines']}/{r['lines']} satir)")
                else:
                    print(f"\n  HATA: {r['error']}")
            elif op == "search":
                root = args[1] if len(args) > 1 else "."
                pattern = args[2] if len(args) > 2 else ""
                r = dispatch_file("search", root=root, pattern=pattern)
                if r["success"]:
                    print(f"\n  '{pattern}' icin {r['count']} eslesme:")
                    for m in r["matches"][:20]:
                        print(f"  {m['path']}")
                else:
                    print(f"\n  HATA: {r['error']}")
            elif op == "info":
                path = " ".join(args[1:]) if len(args) > 1 else "."
                r = dispatch_file("info", path=path)
                if r["success"]:
                    for k, v in r.items():
                        if k != "success":
                            print(f"  {k:<15}: {v}")
                else:
                    print(f"\n  HATA: {r['error']}")
            else:
                print(f"  Bilinmeyen file komutu: {op}. list|read|search|info kullanin.")
        print()

    elif cmd == "/system":
        from core.agents import dispatch_system
        op = args[0].lower() if args else "summary"
        r = dispatch_system(op)
        if isinstance(r, dict):
            if "error" in r and not r.get("success", True):
                print(f"\n  HATA: {r['error']}")
            else:
                print(f"\n  [system/{op}]")
                for k, v in r.items():
                    if k == "success":
                        continue
                    if isinstance(v, dict):
                        print(f"  {k}:")
                        for kk, vv in v.items():
                            print(f"    {kk}: {vv}")
                    elif isinstance(v, list):
                        print(f"  {k} ({len(v)}): {', '.join(str(x) for x in v[:10])}")
                    else:
                        print(f"  {k:<20}: {v}")
        print()

    elif cmd == "/exec":
        if not args:
            print("  Kullanim: /exec <allowlist_komutu>")
        else:
            from core.executor import run_allowed
            command = " ".join(args)
            r = run_allowed(command)
            if r.get("blocked"):
                print(f"\n  BLOCKED: {r['reason']}")
            elif r["success"]:
                print(f"\n  Cikti:\n{r['stdout']}")
            else:
                print(f"\n  Hata (exit={r['exit_code']}): {r['stderr']}")
        print()

    else:
        # Dogal dil isleme — v2.3 TaskEngine
        from core.task_engine import run_task
        from core.natural_router import Intent
        task = run_task(raw)

        if task.blocked:
            print(f"\n  BLOCKED: {task.block_reason}\n")
            return True

        if not task.success and task.error:
            if "anlasilamadi" in task.error or "anlaşılamadı" in task.error:
                print(f"\n  Anlayamadim. /help ile komutlari gorebilirsiniz.\n")
            else:
                print(f"\n  Hata: {task.error}\n")
            return True

        # Adım özetini göster
        if task.total_steps > 1:
            print(f"\n  [TaskEngine] {task.total_steps} adım | {task.completed_steps} tamamlandı")
            for step in task.steps:
                status = "✓" if step.success else "✗"
                print(f"  {status} Adım {step.step_index}: {step.agent} / {step.action} ({step.duration_ms:.0f}ms)")

        # Final output formatla
        final = task.final_output
        nr_intent = task.steps[-1].agent if task.steps else ""
        nr = analyze(raw)

        if nr.matched_rule == "slash_command_passthrough":
            r = route(raw)
            print(f"\n  [Router] {r.category} | {r.confidence}")
            print(f"  Henuz islenemiyor. /help yazin.\n")
            return True

        if nr.blocked:
            print(f"\n  BLOCKED: {nr.block_reason}\n")
            return True

        if nr.intent == Intent.CONFIRMATION_REQ:
            print(f"\n  Bu islem onay gerektiriyor.")
            print(f"  Silme/kaldir islemi icin ilgili komutu kullanin.\n")
            return True

        if nr.intent == Intent.UNKNOWN:
            print(f"\n  Anlayamadim. /help ile komutlari gorebilirsiniz.\n")
            return True

        print(f"\n  [NaturalRouter] {nr.intent} | {nr.confidence} | agent:{nr.agent}")
        if nr.path:
            print(f"  Path: {nr.path}")

        result = execute_natural(nr)

        if not result.get("success", False):
            if result.get("blocked"):
                print(f"  BLOCKED: {result.get('reason','')}")
            else:
                print(f"  Sonuc: {result.get('message', result.get('error','Hata'))}")
        else:
            # Intent'e gore cikti formatla
            if nr.intent == Intent.FILE_LIST:
                items = result.get("items", [])
                print(f"  {result.get('path','')} — {result.get('count',0)} item:")
                for item in items[:20]:
                    sens = " [HASSAS]" if item.get("sensitive") else ""
                    sz = f" ({item['size']}b)" if item.get("size") else ""
                    print(f"  {'[D]' if item['type']=='dir' else '[F]'} {item['name']}{sz}{sens}")
            elif nr.intent == Intent.FILE_READ:
                print(f"  {result.get('path','')} ({result.get('lines',0)} satir):\n")
                print(result.get("content","")[:1500])
                if result.get("truncated"):
                    print(f"\n  ... (gosterilen: {result['shown_lines']}/{result['lines']})")
            elif nr.intent == Intent.FILE_SEARCH:
                matches = result.get("matches", [])
                print(f"  {result.get('count',0)} eslesme:")
                for m in matches[:15]:
                    print(f"  {m['path']}")
            elif nr.intent == Intent.FILE_INFO:
                for k, v in result.items():
                    if k != "success":
                        print(f"  {k:<15}: {v}")
            elif nr.intent == Intent.SYSTEM_INFO:
                for k, v in result.items():
                    if k == "success":
                        continue
                    if isinstance(v, dict):
                        print(f"  {k}: {v.get('version_info', v.get('version', str(v)))}")
                    elif isinstance(v, list):
                        print(f"  {k}: {len(v)} item")
                    else:
                        print(f"  {k:<20}: {v}")
            elif nr.intent == Intent.EXECUTE_ALLOWED:
                print(f"  Cikti: {result.get('stdout','')}")
            elif nr.intent == Intent.PROJECT_INFO:
                p = result.get("project", {})
                print(f"  Proje: {p.get('name','?')}")
                print(f"  Kaynak: {p.get('source_file','?')}")
            elif nr.intent == Intent.MEMORY:
                print(f"  {result.get('message','')}")
                if result.get("keys"):
                    print(f"  Anahtarlar: {', '.join(result['keys'])}")
            else:
                print(f"  {result}")
        print()
    return True


def main() -> None:
    print(BANNER)
    print("  Baslatiliyor...")

    # ── Startup Validation ────────────────────────────────────────────
    try:
        result = validate_startup()
    except Exception as e:
        print(f"\n  [KRITIK] Startup validation hatasi: {e}")
        sys.exit(1)

    if result["errors"]:
        for err in result["errors"]:
            print(f"  [HATA] {err}")
        print("\n  JARVIS baslatılamadi. Hatalari giderin.\n")
        sys.exit(1)

    if result["created_dirs"]:
        for d in result["created_dirs"]:
            print(f"  [INIT] Dizin olusturuldu: {d}")

    if result["warnings"]:
        for w in result["warnings"]:
            print(f"  [UYARI] {w}")

    init_memory()
    log(action="JARVIS session started", category="GENERAL",
        risk="LOW", result="OK",
        detail=f"v{JARVIS_VERSION} | {result['python']}")
    print("  JARVIS hazir. /help ile baslayin.\n")

    while True:
        try:
            user_input = input("jarvis> ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n\n  Cikis (Ctrl+C).\n")
            log(action="JARVIS session interrupted", category="GENERAL",
                risk="LOW", result="OK")
            break
        if not handle_command(user_input):
            break


if __name__ == "__main__":
    main()