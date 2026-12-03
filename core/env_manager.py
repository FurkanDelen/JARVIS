"""
JARVIS CORE — Project Environment Manager
Proje icin izole Python environment olusturur,
dependency tespiti ve guvenli pytest kurulumu saglar.

Guvenlik:
- Yalnizca manifest dosyalarindan gelen paket adlari islenir
- AI'nin urettigi arbitrary komutlar hicbir sekilde calistirilmaz
- Global Python environment'a dokunulmaz
- JARVIS'in kendi dependency'leri korunur
"""
import re
import subprocess
import sys
from pathlib import Path

# ── Guvenli paket whitelist ────────────────────────────────────────────────
SAFE_TEST_PACKAGES = frozenset([
    "pytest", "pytest-cov", "pytest-flask", "pytest-asyncio",
    "pytest-mock", "pytest-xdist", "pytest-html", "pytest-timeout",
    "coverage", "hypothesis", "faker", "factory-boy",
])

PYTEST_PATTERNS = re.compile(
    r"^\s*(pytest(?:-cov|-flask|-asyncio|-mock|-xdist|-html|-timeout)?)\s*(?:[>=<!,\[]|$)",
    re.IGNORECASE | re.MULTILINE,
)

# pyproject.toml / setup.cfg icin keyword arama (paket listesi degil config key)
PYTEST_KEYWORD_RE = re.compile(r"pytest", re.IGNORECASE)

_SAFE_PKG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$")


def _is_safe_package(name: str) -> bool:
    """Paket adinin guvenli whitelist'te oldugunu kontrol et."""
    if not name or not isinstance(name, str):
        return False
    name = name.strip().lower().split("[")[0]
    if not _SAFE_PKG_RE.match(name):
        return False
    return name in SAFE_TEST_PACKAGES


def _run(cmd: list, cwd: str | None = None, timeout: int = 60) -> tuple:
    """Komut calistir, (returncode, output) dondur."""
    try:
        r = subprocess.run(
            cmd, capture_output=True, text=True,
            cwd=cwd, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
        return r.returncode, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return -1, f"TIMEOUT {timeout}s"
    except FileNotFoundError:
        return -2, f"Executable not found: {cmd[0]}"
    except Exception as e:
        return -3, str(e)


def _has_pytest(exe: str) -> bool:
    """Verilen Python executable'da pytest var mi?"""
    rc, _ = _run([exe, "-m", "pytest", "--version"], timeout=10)
    return rc == 0


# ── Python executable detection ──────────────────────────────────────────

def find_project_python(project_dir: Path) -> dict:
    """
    Proje icin en uygun Python executable'i bul.

    Oncelik: .venv > venv > JARVIS sys.executable > Python313 > PATH python
    """
    pd = Path(project_dir)

    venv_candidates = [
        (pd / ".venv" / "Scripts" / "python.exe", pd / ".venv"),
        (pd / ".venv" / "bin"     / "python",      pd / ".venv"),
        (pd / "venv"  / "Scripts" / "python.exe",  pd / "venv"),
        (pd / "venv"  / "bin"     / "python",       pd / "venv"),
    ]
    for py_path, venv_root in venv_candidates:
        if py_path.exists():
            has = _has_pytest(str(py_path))
            return {
                "python": str(py_path),
                "has_pytest": has,
                "venv_path": str(venv_root),
                "source": "venv",
            }

    jarvis_candidates = [
        sys.executable,
        str(Path.home() / "AppData" / "Local" / "Programs" / "Python" / "Python313" / "python.exe"),
    ]
    for py in jarvis_candidates:
        py_path = Path(py)
        if py_path.exists():
            has = _has_pytest(str(py_path))
            return {
                "python": str(py_path),
                "has_pytest": has,
                "venv_path": None,
                "source": "jarvis",
            }

    rc, _ = _run(["python", "--version"], timeout=5)
    if rc == 0:
        has = _has_pytest("python")
        return {"python": "python", "has_pytest": has, "venv_path": None, "source": "system"}

    return {"python": None, "has_pytest": False, "venv_path": None, "source": "none"}


# ── Dependency manifest detection ────────────────────────────────────────

def detect_project_dependencies(project_dir: Path) -> dict:
    """
    Proje manifest dosyalarindan pytest dependency'lerini tespit et.
    """
    pd = Path(project_dir)
    result = {
        "has_pytest_dep": False,
        "pytest_packages": [],
        "manifest_files": [],
        "all_packages": [],
    }

    req = pd / "requirements.txt"
    if req.exists():
        try:
            txt = req.read_text(encoding="utf-8", errors="replace")
            result["manifest_files"].append("requirements.txt")
            for line in txt.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                pkg = re.split(r"[>=<!;\s]", line)[0].strip().lower()
                if pkg:
                    result["all_packages"].append(pkg)
            matches = PYTEST_PATTERNS.findall(txt)
            if matches:
                result["has_pytest_dep"] = True
                result["pytest_packages"].extend(
                    [m.strip().lower() for m in matches if m.strip()]
                )
        except Exception:
            pass

    for fname in ("pyproject.toml", "setup.cfg"):
        f = pd / fname
        if f.exists():
            try:
                txt = f.read_text(encoding="utf-8", errors="replace")
                result["manifest_files"].append(fname)
                # Paket listesi satiri veya config keyword olarak pytest var mi?
                if PYTEST_PATTERNS.search(txt) or PYTEST_KEYWORD_RE.search(txt):
                    result["has_pytest_dep"] = True
                    if "pytest" not in result["pytest_packages"]:
                        result["pytest_packages"].append("pytest")
            except Exception:
                pass

    result["pytest_packages"] = list(dict.fromkeys(result["pytest_packages"]))
    return result


def detect_test_files(project_dir: Path) -> dict:
    """Proje icindeki test dosyalarini tespit et."""
    pd = Path(project_dir)
    test_files = list(pd.rglob("test_*.py")) + list(pd.rglob("*_test.py"))
    # venv dizinlerindeki dosyalari hariç tut
    test_files = [
        f for f in test_files
        if ".venv" not in f.parts and "venv" not in f.parts
    ]
    has_tests_dir = (pd / "tests").is_dir()
    return {
        "has_test_files": bool(test_files),
        "test_files": [str(f.relative_to(pd)) for f in test_files[:20]],
        "has_tests_dir": has_tests_dir,
        "needs_pytest": bool(test_files) or has_tests_dir,
    }


# ── Virtual environment management ───────────────────────────────────────

def create_venv(project_dir: Path, venv_name: str = ".venv") -> dict:
    """
    Proje icin izole virtual environment olustur.
    Zaten varsa ayni venv'i kullanir.
    """
    pd = Path(project_dir)
    venv_path = pd / venv_name

    if venv_path.exists():
        for suffix in [
            venv_path / "Scripts" / "python.exe",
            venv_path / "bin" / "python",
        ]:
            if suffix.exists():
                return {
                    "success": True,
                    "venv_path": str(venv_path),
                    "python": str(suffix),
                    "error": None,
                    "already_existed": True,
                }

    rc, out = _run([sys.executable, "-m", "venv", str(venv_path)], timeout=60)
    if rc != 0:
        return {
            "success": False,
            "venv_path": str(venv_path),
            "python": None,
            "error": f"venv creation failed: {out[:200]}",
            "already_existed": False,
        }

    for suffix in [
        venv_path / "Scripts" / "python.exe",
        venv_path / "bin" / "python",
    ]:
        if suffix.exists():
            return {
                "success": True,
                "venv_path": str(venv_path),
                "python": str(suffix),
                "error": None,
                "already_existed": False,
            }

    return {
        "success": False,
        "venv_path": str(venv_path),
        "python": None,
        "error": "venv python not found after creation",
        "already_existed": False,
    }


def install_packages(python_exe: str, packages: list) -> dict:
    """
    Guvenli paket kurulumu — sadece SAFE_TEST_PACKAGES whitelist'indeki paketler.
    """
    safe = [p for p in packages if _is_safe_package(p)]
    rejected = [p for p in packages if not _is_safe_package(p)]

    if not safe:
        return {
            "success": False,
            "installed": [],
            "rejected": rejected,
            "error": "No safe packages to install",
        }

    cmd = [python_exe, "-m", "pip", "install", "--quiet"] + safe
    rc, out = _run(cmd, timeout=120)
    return {
        "success": rc == 0,
        "installed": safe if rc == 0 else [],
        "rejected": rejected,
        "error": out[:300] if rc != 0 else None,
    }


def install_requirements(python_exe: str, project_dir: Path) -> dict:
    """
    requirements.txt'i guvenli sekilde kur.
    """
    req = Path(project_dir) / "requirements.txt"
    if not req.exists():
        return {"success": False, "output": "", "error": "requirements.txt not found"}

    cmd = [python_exe, "-m", "pip", "install", "--quiet", "-r", str(req)]
    rc, out = _run(cmd, cwd=str(project_dir), timeout=180)
    return {
        "success": rc == 0,
        "output": out[:500],
        "error": out[:300] if rc != 0 else None,
    }



# ── Main environment preparation ─────────────────────────────────────────

def prepare_test_environment(project_dir: Path) -> dict:
    """
    Proje icin tam test ortami hazirla.

    Flow:
      1. Test dosyalarini tespit et
      2. Mevcut Python/venv'i kontrol et
      3. Pytest yoksa: venv olustur, requirements kur, pytest kur
      4. Structured result dondur

    Donus dict anahtarlari:
      ready, python, has_pytest, venv_path, test_info, dep_info,
      env_source, error_type, error, install_log
    """
    pd = Path(project_dir)
    test_info = detect_test_files(pd)
    dep_info  = detect_project_dependencies(pd)
    install_log = ""

    if not test_info["needs_pytest"]:
        return {
            "ready": False,
            "python": None,
            "has_pytest": False,
            "venv_path": None,
            "test_info": test_info,
            "dep_info": dep_info,
            "env_source": "none",
            "error_type": "NO_TEST_FILES",
            "error": "No test files found and no tests/ directory",
            "install_log": "",
        }

    py_info = find_project_python(pd)

    if py_info["has_pytest"]:
        return {
            "ready": True,
            "python": py_info["python"],
            "has_pytest": True,
            "venv_path": py_info["venv_path"],
            "test_info": test_info,
            "dep_info": dep_info,
            "env_source": py_info["source"],
            "error_type": None,
            "error": None,
            "install_log": "pytest already available",
        }

    # Pytest yok — venv olustur
    venv_result = create_venv(pd)
    if not venv_result["success"]:
        return {
            "ready": False,
            "python": py_info.get("python"),
            "has_pytest": False,
            "venv_path": None,
            "test_info": test_info,
            "dep_info": dep_info,
            "env_source": "none",
            "error_type": "VENV_CREATION_FAILED",
            "error": venv_result.get("error"),
            "install_log": "",
        }

    venv_python = venv_result["python"]

    # requirements.txt varsa once onu kur
    req_file = pd / "requirements.txt"
    if req_file.exists():
        req_result = install_requirements(venv_python, pd)
        install_log += f"requirements.txt: {'OK' if req_result['success'] else 'FAIL'}\n"
        if req_result.get("output"):
            install_log += req_result["output"][:200] + "\n"

    # Pytest hala yoksa eksplisit kur
    if not _has_pytest(venv_python):
        pkg_result = install_packages(venv_python, ["pytest"])
        install_log += f"pytest install: {'OK' if pkg_result['success'] else 'FAIL'}\n"
        if not pkg_result["success"]:
            return {
                "ready": False,
                "python": venv_python,
                "has_pytest": False,
                "venv_path": venv_result["venv_path"],
                "test_info": test_info,
                "dep_info": dep_info,
                "env_source": "new_venv",
                "error_type": "TEST_DEPENDENCY_MISSING",
                "error": f"pytest install failed: {pkg_result.get('error', '')}",
                "install_log": install_log,
            }

    env_source = "existing_venv" if venv_result.get("already_existed") else "new_venv"
    return {
        "ready": True,
        "python": venv_python,
        "has_pytest": True,
        "venv_path": venv_result["venv_path"],
        "test_info": test_info,
        "dep_info": dep_info,
        "env_source": env_source,
        "error_type": None,
        "error": None,
        "install_log": install_log,
    }


def build_pytest_command(python_exe: str, project_dir: Path) -> list:
    """Guvenli pytest komutu listesi olustur."""
    return [
        python_exe, "-m", "pytest",
        "--rootdir", str(project_dir),
        str(project_dir),
        "-v", "--tb=short", "--no-header", "-x",
    ]

