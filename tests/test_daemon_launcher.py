"""
jarvis_daemon_launcher.pyw — tek-instance (mutex) koruması testleri.
Launcher .pyw olduğu için import edilemez; mutex API ve subprocess ile test edilir.
"""
from __future__ import annotations
import ctypes, os, pathlib, subprocess, sys, unittest

JARVIS_ROOT = pathlib.Path(__file__).parent.parent.resolve()
LAUNCHER    = JARVIS_ROOT / "jarvis_daemon_launcher.pyw"
PYTHON      = sys.executable
MUTEX_NAME  = "JARVISTelegramDaemon_SingleInstance_v2"
_ERR_EXISTS = 183


def _create_mutex(name: str, owner: bool = True):
    h   = ctypes.windll.kernel32.CreateMutexW(None, owner, name)
    err = ctypes.windll.kernel32.GetLastError()
    return h, err


def _release_close(h):
    ctypes.windll.kernel32.ReleaseMutex(h)
    ctypes.windll.kernel32.CloseHandle(h)


def _env_no_tokens() -> dict:
    e = os.environ.copy()
    e.pop("JARVIS_TELEGRAM_BOT_TOKEN", None)
    e.pop("JARVIS_TELEGRAM_CHAT_ID",   None)
    return e


# ── Mutex API Testleri ────────────────────────────────────────────────────

class TestMutexApi(unittest.TestCase):

    def test_create_first_time_ok(self):
        h, err = _create_mutex(f"JARVIS_UTest_{id(self)}_a")
        self.assertNotEqual(h, 0)
        self.assertEqual(err, 0)
        _release_close(h)

    def test_create_second_time_returns_exists(self):
        name = f"JARVIS_UTest_{id(self)}_b"
        h1, e1 = _create_mutex(name)
        self.assertEqual(e1, 0)
        h2, e2 = _create_mutex(name)
        self.assertEqual(e2, _ERR_EXISTS)
        ctypes.windll.kernel32.CloseHandle(h2)
        _release_close(h1)

    def test_released_mutex_reacquirable(self):
        name = f"JARVIS_UTest_{id(self)}_c"
        h, _ = _create_mutex(name); _release_close(h)
        h2, e2 = _create_mutex(name)
        self.assertEqual(e2, 0)
        _release_close(h2)

    def test_launcher_mutex_name_works(self):
        h, err = _create_mutex(MUTEX_NAME + "_unit")
        self.assertEqual(err, 0)
        _release_close(h)


# ── Launcher Tek-Instance Testleri ───────────────────────────────────────

class TestLauncherSingleInstance(unittest.TestCase):

    def test_file_exists(self):
        self.assertTrue(LAUNCHER.exists())

    def test_has_mutex_name(self):
        src = LAUNCHER.read_text(encoding="utf-8", errors="replace")
        self.assertIn("JARVISTelegramDaemon_SingleInstance_v2", src)

    def test_has_create_mutex_call(self):
        src = LAUNCHER.read_text(encoding="utf-8", errors="replace")
        self.assertIn("CreateMutexW", src)
        self.assertIn("ERROR_ALREADY_EXISTS", src)

    def test_no_pid_primary_guard(self):
        src = LAUNCHER.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("get_existing_pid", src)

    def test_mutex_blocks_second_launcher_rc0(self):
        """Mutex tutuklu → launcher rc=0 ile çıkmalı."""
        h, err = _create_mutex(MUTEX_NAME)
        self.assertEqual(err, 0, "Mutex onceden alinamadi")
        try:
            r = subprocess.run([PYTHON, str(LAUNCHER)], capture_output=True,
                               text=True, env=_env_no_tokens(), timeout=12)
            self.assertEqual(r.returncode, 0)
        finally:
            _release_close(h)

    def test_mutex_blocked_logs_already_running(self):
        """Mutex tutuklu → log'da 'zaten calisyor' görünmeli."""
        h, err = _create_mutex(MUTEX_NAME)
        self.assertEqual(err, 0)
        try:
            subprocess.run([PYTHON, str(LAUNCHER)], capture_output=True,
                           text=True, env=_env_no_tokens(), timeout=12)
            lf = JARVIS_ROOT / "workspace" / "drafts" / "daemon_launcher.log"
            if lf.exists():
                tail = lf.read_text(encoding="utf-8", errors="replace")[-1000:]
                self.assertIn("zaten calisyor",
                              tail.lower().replace("ı","i").replace("İ","i"))
        finally:
            _release_close(h)

    def test_token_not_in_log(self):
        """Log'a token değeri yazılmamalı."""
        fake = "9999999999:FAKE_TOKEN_xyz_secret"
        env  = os.environ.copy()
        env["JARVIS_TELEGRAM_BOT_TOKEN"] = fake
        env["JARVIS_TELEGRAM_CHAT_ID"]   = "123456"
        h, _ = _create_mutex(MUTEX_NAME)
        try:
            subprocess.run([PYTHON, str(LAUNCHER)], capture_output=True,
                           text=True, env=env, timeout=12)
            lf = JARVIS_ROOT / "workspace" / "drafts" / "daemon_launcher.log"
            if lf.exists():
                self.assertNotIn(fake, lf.read_text(encoding="utf-8",
                                                    errors="replace"))
        finally:
            _release_close(h)


# ── Kaynak Kod Yapısı Testleri ────────────────────────────────────────────

class TestLauncherSource(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.src = LAUNCHER.read_text(encoding="utf-8", errors="replace")

    def test_single_popen(self):
        self.assertEqual(self.src.count("subprocess.Popen("), 1)

    def test_no_409_restart_loop(self):
        """409 hatası üzerine otomatik yeniden başlatma döngüsü olmamalı.
        '409' dokümantasyonda geçebilir; yasak olan while+restart+409 kombinasyonu."""
        import re
        # while/for döngüsü içinde 409 kontrolü + restart çağrısı olmamalı
        has_restart_on_409 = bool(re.search(
            r"(while|for).{0,200}409.{0,200}(restart|Popen|start|launch)",
            self.src, re.DOTALL | re.IGNORECASE,
        ))
        self.assertFalse(has_restart_on_409,
            "409 hatası üzerine otomatik restart döngüsü olmamalı")

    def test_mutex_before_env_check(self):
        mx = self.src.find("_acquire_mutex()")
        ev = self.src.find("JARVIS_TELEGRAM_BOT_TOKEN")
        self.assertLess(mx, ev)

    def test_release_mutex_present(self):
        self.assertIn("ReleaseMutex", self.src)

    def test_no_signal_import(self):
        self.assertNotIn("import signal", self.src)


if __name__ == "__main__":
    unittest.main()