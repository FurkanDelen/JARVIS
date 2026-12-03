"""
JARVIS CORE — Native Code Engine (Phase 5)
Ollama tabanli tam otonom gelistirme dongusu.
Cline / Roo / VS Code entegrasyonu gerekmez.
REBUILD: clean file
"""
import json, re, subprocess, time, uuid
from pathlib import Path
from datetime import datetime
from core.logger import log
from core.jarvis_paths import WORKSPACE_DIR
from core.security_patterns import normalize_input, check_input_length, check_injection
from core.ai_bridge import generate as ai_generate, generate_code as ai_generate_code, check_status as ai_status
from core.env_manager import (
    prepare_test_environment, build_pytest_command,
    detect_test_files, detect_project_dependencies,
)

MAX_ITERATIONS    = 20
MAX_FILE_SIZE     = 200_000
MAX_FILES         = 50
TEST_TIMEOUT      = 180
MAX_CONTEXT_CHARS = 6000

class Action:
    READ_FILE="read_file"; WRITE_FILE="write_file"; MODIFY_FILE="modify_file"
    DELETE_FILE="delete_file"; LIST_FILES="list_files"; RUN_TESTS="run_tests"
    RUN_COMMAND="run_command"; SEARCH_CODE="search_code"; FINISH="finish"

class NCEState:
    IDLE="IDLE"; ANALYZING="ANALYZING"; PLANNING="PLANNING"
    IMPLEMENTING="IMPLEMENTING"; TESTING="TESTING"; REVIEWING="REVIEWING"
    FIXING="FIXING"; VALIDATING="VALIDATING"; COMPLETED="COMPLETED"
    FAILED="FAILED"; CANCELLED="CANCELLED"

def _safe_project_path(project_dir: Path, rel_path: str) -> tuple:
    """Model'in verdigi relative path'i validate et."""
    if not rel_path or not isinstance(rel_path, str):
        return None, "Gecersiz path"
    # Null byte check on RAW input before normalize strips it
    if "\x00" in rel_path:
        return None, "Null byte tespit edildi"
    rel_path = normalize_input(rel_path).strip()
    injected, reason = check_injection(rel_path)
    if injected:
        return None, f"Path injection: {reason}"
    forbidden = ("..", "~", "%", "$", "//", "\\\\")
    for f in forbidden:
        if f in rel_path:
            return None, f"Yasak pattern: {repr(f)}"
    try:
        full = (project_dir / rel_path).resolve()
        if not str(full).startswith(str(project_dir.resolve())):
            return None, f"Path traversal: {full}"
        return full, ""
    except Exception as e:
        return None, f"Path resolve hatasi: {e}"

def _sanitize_json_str(raw: str) -> str:
    """
    AI'nin JSON string'lerindeki gecersiz kontrol karakterlerini escape et.
    Ozellikle content alanlari icindeki gercek newline (0x0A) ve tab (0x09)
    karakterleri json.loads'u patlatir — bunlari \\n / \\t ile degistir.

    Strateji: JSON string literal sinirlarini bulmak yerine, string icinde
    gecen gercek kontrol karakterlerini (0x00-0x1F, 0x7F hariç izin verilenler)
    escape et. JSON'da string icinde izin verilen kontrol karkteri yok.
    """
    result = []
    in_string = False
    escape_next = False
    for ch in raw:
        if escape_next:
            result.append(ch)
            escape_next = False
            continue
        if ch == '\\' and in_string:
            result.append(ch)
            escape_next = True
            continue
        if ch == '"':
            in_string = not in_string
            result.append(ch)
            continue
        if in_string:
            cp = ord(ch)
            if cp == 0x0A:   # newline
                result.append('\\n')
            elif cp == 0x0D: # carriage return
                result.append('\\r')
            elif cp == 0x09: # tab
                result.append('\\t')
            elif cp < 0x20 or cp == 0x7F:  # diger kontrol karakterleri
                result.append(f'\\u{cp:04x}')
            else:
                result.append(ch)
        else:
            result.append(ch)
    return ''.join(result)


def _try_parse_json(raw: str):
    """JSON parse — once direkt, basarisiz olursa sanitize edip tekrar dene."""
    raw = raw.strip()
    # 1. Direkt parse
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # 2. Control char sanitization
    try:
        return json.loads(_sanitize_json_str(raw))
    except json.JSONDecodeError:
        pass
    # 3. Trailing comma temizle: [..,] -> [..] ve {..,} -> {..}
    cleaned = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    # 4. Her ikisi birden
    try:
        return json.loads(_sanitize_json_str(cleaned))
    except json.JSONDecodeError:
        return None


def _parse_ai_actions(text: str) -> list:
    """AI ciktisindaki JSON action bloklarini parse et."""
    actions = []
    pattern = re.compile(r"```json\s*([\s\S]*?)\s*```", re.IGNORECASE)
    for m in pattern.finditer(text):
        obj = _try_parse_json(m.group(1))
        if obj is None:
            continue
        if isinstance(obj, list):
            actions.extend(obj)
        elif isinstance(obj, dict):
            actions.append(obj)
    if not actions:
        obj = _try_parse_json(text)
        if obj is not None:
            if isinstance(obj, list):
                actions = obj
            elif isinstance(obj, dict):
                actions = [obj]
    return actions

def _validate_action(act: dict) -> tuple:
    if not isinstance(act, dict):
        return False, "Action dict degil"
    action_type = act.get("action", "")
    if not action_type:
        return False, "action alani eksik"
    valid = {Action.WRITE_FILE, Action.MODIFY_FILE, Action.READ_FILE,
             Action.DELETE_FILE, Action.LIST_FILES, Action.RUN_TESTS,
             Action.RUN_COMMAND, Action.SEARCH_CODE, Action.FINISH}
    if action_type not in valid:
        return False, f"Gecersiz action: {action_type}"
    if action_type in (Action.WRITE_FILE, Action.MODIFY_FILE):
        if not act.get("path"): return False, "path eksik"
        if "content" not in act: return False, "content eksik"
        if len(act.get("content","")) > MAX_FILE_SIZE:
            return False, f"content cok buyuk (max {MAX_FILE_SIZE})"
    return True, ""

def _detect_test_command(project_dir: Path) -> list | None:
    """
    Proje turune gore test komutunu tespit et.
    env_manager.prepare_test_environment() delegasyonu — geriye donuk uyumluluk icin tutuldu.
    """
    # package.json → npm test (env_manager kapsaminda degil)
    if (project_dir / "package.json").exists():
        return ["npm", "test"]

    env = prepare_test_environment(project_dir)
    if not env["test_info"]["needs_pytest"]:
        return None
    if not env["ready"]:
        # Structured marker: error_type bilgisini tasir
        return ["ENV_NOT_READY", env.get("error_type", "UNKNOWN"), env.get("error", "")]
    return build_pytest_command(env["python"], project_dir)


def run_tests(project_dir: Path) -> dict:
    """
    Gercek test calistir — env_manager ile environment hazirla, sonra pytest calistir.
    """
    # package.json → npm test (hizli yol)
    if (project_dir / "package.json").exists():
        cmd = ["npm", "test"]
        cmd_str = "npm test"
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                timeout=TEST_TIMEOUT, cwd=str(project_dir),
                encoding="utf-8", errors="replace")
            output = (r.stdout + r.stderr).strip()
            return {"success": r.returncode == 0, "output": output[:3000],
                    "tests_detected": True, "command": cmd_str,
                    "passed": 0, "failed": 0, "errors": [], "returncode": r.returncode}
        except Exception as e:
            return {"success": False, "output": str(e),
                    "tests_detected": True, "command": cmd_str,
                    "passed": 0, "failed": 0, "errors": [str(e)]}

    # Python test environment hazirla
    env = prepare_test_environment(project_dir)

    if not env["test_info"]["needs_pytest"]:
        return {
            "success": None,
            "output": "TEST_DISCOVERY_FAILED",
            "tests_detected": False,
            "command": None,
            "passed": 0, "failed": 0,
            "errors": ["no_test_files_found"],
            "error_type": "NO_TEST_FILES",
        }

    if not env["ready"]:
        error_type = env.get("error_type", "TEST_DEPENDENCY_MISSING")
        dep_info   = env.get("dep_info", {})
        py_info_str = env.get("python", "unknown")
        return {
            "success": None,
            "output": error_type,
            "tests_detected": True,
            "command": "pytest",
            "passed": 0, "failed": 0,
            "errors": [env.get("error", error_type)],
            "error_type": error_type,
            "dependency": "pytest",
            "python_exe": py_info_str,
            "env_source": env.get("env_source"),
            "install_log": env.get("install_log", ""),
        }

    cmd = build_pytest_command(env["python"], project_dir)
    cmd_str = " ".join(cmd)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
            timeout=TEST_TIMEOUT, cwd=str(project_dir),
            encoding="utf-8", errors="replace")

        stdout = r.stdout or ""
        stderr = r.stderr or ""
        combined = (stdout + stderr).strip()

        # ── Pytest returncode anlamları ──────────────────────────────────
        # 0: all passed, 1: some failed, 2: interrupted/collection error,
        # 3: internal error, 4: cli usage error, 5: no tests collected
        rc = r.returncode

        p_count = sum(int(x) for x in re.findall(r"(\d+) passed",  combined))
        f_count = sum(int(x) for x in re.findall(r"(\d+) failed",  combined))
        e_count = sum(int(x) for x in re.findall(r"(\d+) error",   combined))
        errors  = re.findall(r"FAILED (.+)", combined)

        # ── Collection / import error tespiti ───────────────────────────
        # rc=2 veya "collected 0 items / N error" veya "ERROR collecting"
        is_collection_error = (
            rc == 2 or
            bool(re.search(r"collected\s+0\s+items\s*/\s*\d+\s+err", combined)) or
            bool(re.search(r"ERROR\s+collecting", combined)) or
            bool(re.search(r"ImportError|ModuleNotFoundError|SyntaxError", combined))
        )

        # ── Diagnostics: traceback'i tam yakala ─────────────────────────
        # Onccelik: stderr (traceback genellikle burada), sonra stdout sonu
        diagnostics = _extract_pytest_diagnostics(stdout, stderr, combined)

        if is_collection_error:
            return {
                "success": False,
                "output": combined[-2000:],   # son 2000 char (ozet icin)
                "diagnostics": diagnostics,   # tam traceback AI'ya
                "tests_detected": True,
                "command": cmd_str,
                "passed": 0, "failed": 0,
                "errors": errors[:10] or [diagnostics[:200]],
                "returncode": rc,
                "error_type": "COLLECTION_ERROR",
                "env_source": env.get("env_source"),
                "venv_path": env.get("venv_path"),
            }

        return {
            "success": rc == 0,
            "output": combined[-2000:],
            "diagnostics": diagnostics if rc != 0 else "",
            "tests_detected": True,
            "command": cmd_str,
            "passed": p_count, "failed": f_count,
            "errors": errors[:10],
            "returncode": rc,
            "error_type": None,
            "env_source": env.get("env_source"),
            "venv_path": env.get("venv_path"),
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "output": f"Timeout ({TEST_TIMEOUT}s)",
                "diagnostics": "", "tests_detected": True, "command": cmd_str,
                "passed": 0, "failed": 0, "errors": ["timeout"], "error_type": "TIMEOUT"}
    except Exception as e:
        return {"success": False, "output": str(e),
                "diagnostics": str(e), "tests_detected": True, "command": cmd_str,
                "passed": 0, "failed": 0, "errors": [str(e)], "error_type": "EXCEPTION"}


def _extract_pytest_diagnostics(stdout: str, stderr: str, combined: str) -> str:
    """
    Pytest ciktisinden tam traceback + exception bilgisini cıkar.
    AI'ya gonderilecek en kritik kisim: hata tipi, mesaji ve traceback.
    Output cok buyukse son bolumu koru (exception genellikle sonda).
    """
    MAX_DIAG = 3000  # AI context'e gidecek max diagnostics

    # 1. stderr bos degilse once onu dene (traceback genellikle buradadir)
    if stderr.strip():
        diag = stderr.strip()
        if len(diag) > MAX_DIAG:
            # Sonu koru — exception type + message en sonda
            diag = "[...truncated...]\n" + diag[-MAX_DIAG:]
        return diag

    # 2. stdout'tan traceback bloklarini cıkar
    # "ERROR collecting", "ImportError", "Traceback" iceren bolumler
    traceback_patterns = [
        r"(ERROR\s+collecting[\s\S]{0,2000}?)(?=\n={3,}|\Z)",
        r"(Traceback \(most recent call last\)[\s\S]{0,2000}?)(?=\n[A-Z]|\Z)",
        r"((?:ImportError|ModuleNotFoundError|SyntaxError|AttributeError|NameError)"
        r"[\s\S]{0,500}?)(?=\n\n|\Z)",
    ]
    found_parts = []
    for pat in traceback_patterns:
        matches = re.findall(pat, combined, re.MULTILINE)
        found_parts.extend(matches)

    if found_parts:
        diag = "\n---\n".join(found_parts[:3])
        if len(diag) > MAX_DIAG:
            diag = "[...truncated...]\n" + diag[-MAX_DIAG:]
        return diag

    # 3. Hicbir pattern bulunmadiysa combined'in sonunu dondur
    if len(combined) > MAX_DIAG:
        return "[...truncated...]\n" + combined[-MAX_DIAG:]
    return combined

def _build_context(project_dir: Path, requirements: str,
                   test_result: dict | None, iteration: int) -> str:
    """AI'ya gonderilecek context'i hazirla."""
    parts = [f"# Project: {project_dir.name}", f"# Iteration: {iteration}",
             f"\n## Requirements\n{requirements[:1000]}"]
    files = list(project_dir.glob("**/*.py"))[:8]
    files += list(project_dir.glob("**/*.js"))[:3]
    if files:
        parts.append("\n## Current Files")
        for f in files:
            try:
                rel = f.relative_to(project_dir)
                content = f.read_text("utf-8", errors="replace")[:400]
                parts.append(f"\n### {rel}\n```\n{content}\n```")
            except Exception:
                pass
    if test_result:
        parts.append(f"\n## Last Test Result")
        error_type = test_result.get("error_type")
        if error_type == "TEST_DEPENDENCY_MISSING":
            parts.append(
                f"ERROR_TYPE=TEST_DEPENDENCY_MISSING\n"
                f"dependency={test_result.get('dependency','pytest')}\n"
                f"python={test_result.get('python_exe','unknown')}\n"
                f"install_log={test_result.get('install_log','')[:200]}\n"
                f"ACTION_REQUIRED: Do NOT run_tests again. Write/fix code files only."
            )
        elif error_type == "NO_TEST_FILES":
            parts.append(
                f"ERROR_TYPE=NO_TEST_FILES\n"
                f"ACTION_REQUIRED: Write test files (test_*.py) then run_tests."
            )
        elif error_type == "VENV_CREATION_FAILED":
            parts.append(
                f"ERROR_TYPE=VENV_CREATION_FAILED\n"
                f"error={test_result.get('errors',[''])[:1]}\n"
                f"ACTION_REQUIRED: Ensure project files are correct."
            )
        elif error_type == "COLLECTION_ERROR":
            diag = test_result.get("diagnostics", "") or test_result.get("output", "")
            parts.append(
                f"ERROR_TYPE=COLLECTION_ERROR\n"
                f"returncode={test_result.get('returncode','?')}\n"
                f"ACTION_REQUIRED: Fix the import/syntax error shown below, then run_tests.\n"
                f"DIAGNOSTICS:\n```\n{diag[-1500:]}\n```"
            )
        else:
            parts.append(f"success={test_result.get('success')} "
                         f"passed={test_result.get('passed')} "
                         f"failed={test_result.get('failed')}")
            out = test_result.get("output", "")
            diag = test_result.get("diagnostics", "")
            # diagnostics varsa onu tercih et (daha temiz traceback)
            feedback = diag if diag else out
            if feedback:
                parts.append(f"```\n{feedback[-1200:]}\n```")
    ctx = "\n".join(parts)
    if len(ctx) > MAX_CONTEXT_CHARS:
        ctx = ctx[:MAX_CONTEXT_CHARS] + "\n[...truncated...]"
    return ctx

SYSTEM_PROMPT = """You are JARVIS Native Code Engine, an autonomous software developer.
Analyze requirements, write code, run tests, fix errors, complete projects.

RESPONSE FORMAT: Always respond with a single JSON code block.

Available actions:
- write_file: {"action":"write_file","path":"relative/file.py","content":"..."}
- modify_file: {"action":"modify_file","path":"relative/file.py","content":"..."}
- read_file: {"action":"read_file","path":"relative/file.py"}
- list_files: {"action":"list_files","path":"."}
- run_tests: {"action":"run_tests"}
- finish: {"action":"finish","reason":"All requirements met, tests pass"}

RULES:
1. Use ONLY relative paths within project directory.
2. NEVER use .., ~, absolute paths, or UNC paths.
3. After writing files, always include run_tests.
4. If tests fail, read DIAGNOSTICS carefully and fix the EXACT error shown.
5. Only call finish when ALL tests pass.
6. Respond with EXACTLY ONE JSON code block containing a list of actions.
7. For Flask apps: ALWAYS define app = Flask(__name__) in app.py and export it.
8. For Flask tests: ONLY import names that are actually defined in app.py.
9. If DIAGNOSTICS shows ImportError: fix the import to match what the module exports.
10. If DIAGNOSTICS shows ModuleNotFoundError: fix the import path or create missing file.
11. NEVER import a name from a module unless that name is defined there.
"""

class NativeCodeEngine:
    def __init__(self, project_name: str = "", project_dir=None):
        self.project_id   = str(uuid.uuid4())[:8]
        self.project_name = project_name or f"project_{self.project_id}"
        if project_dir is not None:
            import pathlib; self.project_dir = pathlib.Path(project_dir)
        else:
            self.project_dir = WORKSPACE_DIR / self.project_name
        self.state        = NCEState.IDLE
        self.iteration    = 0
        self.history      = []
        self.test_result  = None
        self.requirements = ""
        self.state_file   = WORKSPACE_DIR / f"nce_{self.project_id}.json"
        self.project_dir.mkdir(parents=True, exist_ok=True)

    def _save(self):
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "project_id": self.project_id, "project_name": self.project_name,
            "project_dir": str(self.project_dir), "state": self.state,
            "iteration": self.iteration, "requirements": self.requirements,
            "history": self.history[-30:],
            "saved_at": datetime.now().isoformat(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def _record(self, action: str, detail: str = "", success: bool = True):
        self.history.append({"iteration": self.iteration, "state": self.state,
            "action": action[:200], "detail": detail[:200],
            "success": success, "ts": datetime.now().isoformat()})
        self._save()
        log(action=f"nce.{action}", category="CODE", risk="LOW",
            result="OK" if success else "ERROR", detail=detail[:80])

    def _transition(self, new_state: str):
        old = self.state; self.state = new_state
        self._record(f"transition:{old}->{new_state}")

    def _execute_action(self, act: dict) -> dict:
        valid, err = _validate_action(act)
        if not valid:
            return {"success": False, "error": err}
        atype = act["action"]
        if atype in (Action.WRITE_FILE, Action.MODIFY_FILE):
            full, err = _safe_project_path(self.project_dir, act["path"])
            if not full:
                log(action=f"nce.{atype}_blocked", category="SECURITY",
                    risk="HIGH", result="BLOCKED", detail=err[:80])
                return {"success": False, "error": err}
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(act["content"], encoding="utf-8")
            self._record(f"{atype}:{act['path']}", f"{len(act['content'])} chars")
            return {"success": True, "path": str(full)}
        if atype == Action.READ_FILE:
            full, err = _safe_project_path(self.project_dir, act.get("path",""))
            if not full: return {"success": False, "error": err}
            if not full.exists(): return {"success": False, "error": "Dosya yok"}
            return {"success": True, "content": full.read_text("utf-8","replace")[:3000]}
        if atype == Action.LIST_FILES:
            items = [str(f.relative_to(self.project_dir))
                     for f in self.project_dir.rglob("*") if f.is_file()][:50]
            return {"success": True, "files": items}
        if atype == Action.RUN_TESTS:
            self.test_result = run_tests(self.project_dir)
            self._record("run_tests",
                f"pass={self.test_result['passed']} fail={self.test_result['failed']}",
                self.test_result.get("success", False))
            return self.test_result
        if atype == Action.FINISH:
            return {"success": True, "finish": True, "reason": act.get("reason","")}
        return {"success": False, "error": f"Handler yok: {atype}"}

    def _check_completion(self) -> dict:
        tr = self.test_result or {}
        files = list(self.project_dir.glob("**/*.py"))
        return {
            "requirements_complete":         bool(self.requirements),
            "source_files_valid":            len(files) > 0,
            "tests_pass":                    tr.get("success") is True,
            "critical_errors_zero":          tr.get("failed", 1) == 0,
            "requested_features_implemented": tr.get("success") is True,
        }

    def _all_criteria_met(self) -> bool:
        return all(self._check_completion().values())

    def cancel(self):
        self._transition(NCEState.CANCELLED)

    def get_status(self) -> dict:
        return {"project_id": self.project_id, "state": self.state,
                "iteration": self.iteration, "project_dir": str(self.project_dir),
                "criteria": self._check_completion()}

    def load_state(self) -> bool:
        if not self.state_file.exists(): return False
        try:
            d = json.loads(self.state_file.read_text("utf-8"))
            self.state = d.get("state", NCEState.IDLE)
            self.iteration = d.get("iteration", 0)
            self.requirements = d.get("requirements", "")
            self.history = d.get("history", [])
            return True
        except Exception:
            return False

    def run(self, requirements: str = "", user_request: str = "",
            max_iterations: int = MAX_ITERATIONS,
            pause_event=None, cancel_event=None, progress_cb=None) -> dict:
        """Ana otonom gelistirme dongusu."""
        too_long, reason = check_input_length(requirements)
        if too_long:
            return {"success": False, "error": reason}
        self.requirements = requirements
        self._transition(NCEState.ANALYZING)

        ai_info = ai_status()
        if ai_info["status"] == "NOT_AVAILABLE":
            self._transition(NCEState.FAILED)
            return {"success": False, "error": "Ollama erisimde degil",
                    "state": NCEState.FAILED, "iterations": 0,
                    "project_dir": str(self.project_dir),
                    "test_result": None, "criteria": self._check_completion()}

        self._transition(NCEState.PLANNING)
        final_result = None

        for i in range(MAX_ITERATIONS):
            self.iteration = i + 1
            if cancel_event and cancel_event.is_set():
                self._transition(NCEState.CANCELLED)
            if pause_event: pause_event.wait()
            if self.state == NCEState.CANCELLED:
                break

            # State sec
            if self.test_result and not self.test_result.get("success"):
                self._transition(NCEState.FIXING)
            elif self.iteration == 1:
                self._transition(NCEState.IMPLEMENTING)
            else:
                self._transition(NCEState.REVIEWING)

            ctx = _build_context(self.project_dir, requirements,
                                 self.test_result, self.iteration)
            state_hint = {
                NCEState.IMPLEMENTING: "Implement the requirements. Write all needed files then run_tests.",
                NCEState.REVIEWING: "Review state. If tests pass call finish. Otherwise continue.",
                NCEState.FIXING: "Tests failed. Fix the code then run_tests again.",
            }.get(self.state, "Continue implementation.")

            prompt = (f"{ctx}\n\n## Task\n{state_hint}\n\n"
                      "Respond with ONE JSON code block: a list of actions.")

            ai_resp = ai_generate_code(prompt, system=SYSTEM_PROMPT,
                                       model="qwen2.5:7b-instruct-q4_K_M", max_tokens=1200)
            if not ai_resp["success"]:
                ai_err = ai_resp.get("error") or "OLLAMA_UNKNOWN_ERROR"
                self._record("ai_error", ai_err[:120], False)
                # Ollama ulasilamaz ise hemen bitir — beklemenin anlami yok
                if "UNAVAILABLE" in ai_err or "TIMEOUT" in ai_err:
                    self._transition(NCEState.FAILED)
                    return {"success": False, "error": ai_err,
                            "state": NCEState.FAILED, "iterations": self.iteration,
                            "project_dir": str(self.project_dir),
                            "test_result": self.test_result,
                            "criteria": self._check_completion()}
                # Bos response / parse hatasi: iterasyon limitine kadar dene
                if self.iteration >= 3:
                    self._transition(NCEState.FAILED)
                    return {"success": False, "error": ai_err,
                            "state": NCEState.FAILED, "iterations": self.iteration,
                            "project_dir": str(self.project_dir),
                            "test_result": self.test_result,
                            "criteria": self._check_completion()}
                continue

            actions = _parse_ai_actions(ai_resp["response"])
            if not actions:
                resp_preview = ai_resp["response"][:200].replace("\n", "\\n")
                self._record("no_actions", f"resp={resp_preview}", False)
                log(action=f"nce.no_actions: resp_len={len(ai_resp['response'])} preview={resp_preview[:80]}",
                    category="CODE", risk="LOW", result="WARN")
                continue

            finish_called = False
            self._transition(NCEState.IMPLEMENTING)
            for act in actions:
                result = self._execute_action(act)
                if act.get("action") == Action.FINISH and result.get("finish"):
                    finish_called = True; break

            # Her iterasyonda test calistir
            if not finish_called:
                self._transition(NCEState.TESTING)
                self.test_result = run_tests(self.project_dir)
                self._record("auto_test",
                    f"pass={self.test_result['passed']} fail={self.test_result['failed']}",
                    self.test_result.get("success", False))

            if progress_cb:
                tr = self.test_result or {}
                keep = progress_cb(self.iteration, "TESTING",
                    "PASS" if tr.get("success") else "FAIL",
                    tr.get("output","")[:200])
                if not keep:
                    self._transition(NCEState.CANCELLED); break
            self._transition(NCEState.VALIDATING)
            if self._all_criteria_met():
                self._transition(NCEState.COMPLETED)
                final_result = {
                    "success": True, "state": NCEState.COMPLETED,
                    "iterations": self.iteration,
                    "project_dir": str(self.project_dir),
                    "test_result": self.test_result,
                    "criteria": self._check_completion(),
                    "files": [str(f.relative_to(self.project_dir))
                              for f in self.project_dir.glob("**/*.py")],
                }
                break

        if not final_result:
            if self.state == NCEState.CANCELLED:
                final_result = {
                    "success": False, "state": NCEState.CANCELLED,
                    "iterations": self.iteration,
                    "project_dir": str(self.project_dir),
                    "test_result": self.test_result,
                    "criteria": self._check_completion(),
                    "error": "Cancelled by user",
                }
            else:
                self._transition(NCEState.FAILED)
                final_result = {
                    "success": False, "state": NCEState.FAILED,
                    "iterations": self.iteration,
                    "project_dir": str(self.project_dir),
                    "test_result": self.test_result,
                    "criteria": self._check_completion(),
                    "error": "MAX_ITERATIONS asimi veya completion gate gecilmedi",
                }
        return final_result
