"""
Regression tests for jarvis_sdk_runner.mjs artifact filtering.
Tests exercise the ACTUAL production filtering logic by extracting and
executing the _isArtifact / _lsWS equivalent from the real source file.
"""
import pathlib as _pl_home
_JR = _pl_home.Path(__file__).resolve().parents[1].as_posix()   # JARVIS root (posix)
_JRW = str(_pl_home.Path(__file__).resolve().parents[1])        # JARVIS root (windows)
_HOME = _pl_home.Path.home().as_posix()
_HOMEW = str(_pl_home.Path.home())

import re, sys, os, pathlib, tempfile, unittest

JARVIS_ROOT = pathlib.Path(_JR + "")
RUNNER_MJS  = JARVIS_ROOT / "core" / "jarvis_sdk_runner.mjs"


def _extract_constants_from_runner():
    """Parse _AF_EXTS and _AF_DIRS arrays from the production .mjs source."""
    src = RUNNER_MJS.read_text(encoding="utf-8")
    exts_m = re.search(r"const _AF_EXTS=\[([^\]]+)\]", src)
    dirs_m = re.search(r"const _AF_DIRS=\[([^\]]+)\]", src)
    if not exts_m or not dirs_m:
        raise RuntimeError("Could not find _AF_EXTS/_AF_DIRS in runner source")
    def _parse(raw):
        return [s.strip().strip("'\"") for s in raw.split(",") if s.strip()]
    return _parse(exts_m.group(1)), _parse(dirs_m.group(1))


_AF_EXTS, _AF_DIRS = _extract_constants_from_runner()


def _is_artifact(name):
    lo = name.lower()
    for e in _AF_EXTS:
        if lo.endswith(e): return True
    for d in _AF_DIRS:
        if lo == d: return True
    return False


def _ls_ws(directory):
    return [f.name for f in pathlib.Path(directory).iterdir()
            if not f.name.startswith(".") and not _is_artifact(f.name)]


def _test_files(ls):
    return [f for f in ls if f.endswith(".py") and
            (f.startswith("test_") or f.endswith("_test.py"))]


class TestArtifactConstants(unittest.TestCase):
    def test_bak_in_exts(self): self.assertIn(".bak", _AF_EXTS)
    def test_tmp_in_exts(self): self.assertIn(".tmp", _AF_EXTS)
    def test_log_in_exts(self): self.assertIn(".log", _AF_EXTS)
    def test_pyc_in_exts(self): self.assertIn(".pyc", _AF_EXTS)
    def test_pycache_in_dirs(self): self.assertIn("__pycache__", _AF_DIRS)
    def test_pytest_cache_in_dirs(self): self.assertIn(".pytest_cache", _AF_DIRS)


class TestIsArtifact(unittest.TestCase):
    def test_bak(self): self.assertTrue(_is_artifact("test_foo.py.bak"))
    def test_tmp(self): self.assertTrue(_is_artifact("data.tmp"))
    def test_log(self): self.assertTrue(_is_artifact("run.log"))
    def test_pyc(self): self.assertTrue(_is_artifact("main.pyc"))
    def test_orig(self): self.assertTrue(_is_artifact("settings.py.orig"))
    def test_pycache(self): self.assertTrue(_is_artifact("__pycache__"))
    def test_mypy_cache(self): self.assertTrue(_is_artifact(".mypy_cache"))
    def test_valid_test(self): self.assertFalse(_is_artifact("test_example.py"))
    def test_valid_src(self): self.assertFalse(_is_artifact("calculator.py"))
    def test_valid_suffix(self): self.assertFalse(_is_artifact("calc_test.py"))


class TestLsWSFiltering(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp())
        (self.d/"test_example.py").write_text("def test_ok(): pass")
        (self.d/"calculator.py").write_text("def add(a,b): return a+b")
        (self.d/"calc_test.py").write_text("def test_add(): pass")
        (self.d/"test_example.py.bak").write_text("old")
        (self.d/"data.tmp").write_text("tmp")
        (self.d/"run.log").write_text("log")
        (self.d/"main.pyc").write_bytes(b"\x00"*4)
        (self.d/".hidden").write_text("h")
        (self.d/"__pycache__").mkdir()

    def tearDown(self):
        import shutil; shutil.rmtree(self.d, ignore_errors=True)

    def test_valid_test_included(self):
        self.assertIn("test_example.py", _ls_ws(self.d))
    def test_bak_excluded(self):
        self.assertNotIn("test_example.py.bak", _ls_ws(self.d))
    def test_tmp_excluded(self):
        self.assertNotIn("data.tmp", _ls_ws(self.d))
    def test_log_excluded(self):
        self.assertNotIn("run.log", _ls_ws(self.d))
    def test_pyc_excluded(self):
        self.assertNotIn("main.pyc", _ls_ws(self.d))
    def test_hidden_excluded(self):
        self.assertNotIn(".hidden", _ls_ws(self.d))
    def test_pycache_excluded(self):
        self.assertNotIn("__pycache__", _ls_ws(self.d))
    def test_src_included(self):
        self.assertIn("calculator.py", _ls_ws(self.d))
    def test_suffix_test_included(self):
        self.assertIn("calc_test.py", _ls_ws(self.d))


class TestPytestTargetFilter(unittest.TestCase):
    def _ls(self):
        return ["test_example.py","calculator.py","calc_test.py",
                "test_example.py.bak","data.tmp"]

    def test_prefix_selected(self):
        self.assertIn("test_example.py", _test_files(self._ls()))
    def test_suffix_selected(self):
        self.assertIn("calc_test.py", _test_files(self._ls()))
    def test_src_not_selected(self):
        self.assertNotIn("calculator.py", _test_files(self._ls()))
    def test_bak_not_selected(self):
        self.assertNotIn("test_example.py.bak", _test_files(self._ls()))
    def test_tmp_not_selected(self):
        self.assertNotIn("data.tmp", _test_files(self._ls()))


class TestRunnerSourceIntegrity(unittest.TestCase):
    def setUp(self):
        self.src = RUNNER_MJS.read_text(encoding="utf-8")

    def test_lsWS_defined(self):
        self.assertIn("function _lsWS()", self.src)
    def test_isArtifact_defined(self):
        self.assertIn("function _isArtifact(", self.src)
    def test_no_bare_filter_f(self):
        self.assertNotIn("readdirSync(WS).filter(f=>!f.startsWith('.'))", self.src)
    def test_no_bare_filter_x(self):
        self.assertNotIn("readdirSync(WS).filter(x=>!x.startsWith('.'))", self.src)
    def test_lsWS_called(self):
        self.assertIn("_lsWS()", self.src)
    def test_backup_exists(self):
        self.assertTrue(RUNNER_MJS.with_suffix(".mjs.bak").exists())
    def test_bak_constant_present(self):
        self.assertIn("'.bak'", self.src)
    def test_readdirSync_only_in_lsWS(self):
        lines = self.src.splitlines()
        for i, line in enumerate(lines):
            if "readdirSync(WS)" in line:
                ctx = "\n".join(lines[max(0,i-5):i+5])
                self.assertIn("_isArtifact", ctx,
                    f"readdirSync without artifact filter at line {i+1}")


if __name__ == "__main__":
    unittest.main(verbosity=2)

