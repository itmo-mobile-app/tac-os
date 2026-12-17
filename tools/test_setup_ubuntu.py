"""Verify the role-specific Ubuntu setup without running APT or a real build."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class UbuntuSetupTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="tac setup ")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.script = self.root / "tools/setup-ubuntu"
        self.script.parent.mkdir()
        shutil.copy2(Path(__file__).with_name("setup-ubuntu"), self.script)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "commands"
        for tool in ("sudo", "apt-get", "python3", "pkg-config", "go", "cmake", "../compiler/gradlew"):
            path = self.bin / tool
            path.parent.mkdir(exist_ok=True)
            path.write_text('#!/bin/sh\necho "${0##*/} $*" >>"$LOG"\n[ "${0##*/}" != "$FAIL" ]\n')
            path.chmod(0o755)
        for tool in ("bash", "cat", "dirname", "mkdir"):
            (self.bin / tool).symlink_to(shutil.which(tool))

    def invoke(self, *args, fail="", ok=True):
        env = {"PATH": str(self.bin), "LOG": str(self.log), "FAIL": fail, "TACOS_BUILD_DIR": "my build"}
        result = subprocess.run([self.script, *args], cwd=self.bin, env=env, text=True, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout + result.stderr

    def test_bad_arguments_and_help_never_run_commands(self):
        self.assertIn("Usage", self.invoke("--help"))
        for args in ((), ("--oops",), ("server", "all"), ("client", "extra")):
            self.assertIn("setup-ubuntu:", self.invoke(*args, ok=False))
        self.assertFalse(self.log.exists())

    def test_dry_run_shows_only_required_packages_and_builds(self):
        server = self.invoke("server", "--dry-run")
        self.assertIn("apt-get install", server)
        self.assertIn("golang-go", server)
        self.assertNotIn("openjdk", server)
        self.assertNotIn("cmake", server)
        client = self.invoke("--dry-run", "client")
        self.assertIn("python3-pil", client)
        self.assertIn("libsdl2-dev", client)
        self.assertNotIn("tacos_server", client)
        self.assertFalse(self.log.exists())
        self.assertFalse((self.bin / "my build").exists())

    def test_server_only_uses_go_and_resolves_custom_build_path(self):
        self.invoke("server", "--build-only")
        commands = self.log.read_text().splitlines()
        self.assertEqual([line.split()[0] for line in commands], ["python3", "go", "go", "go"])
        for command, path in zip(commands[1:], ("broker", "server/dbms/tacdb-server", "target-service")):
            self.assertIn(f"-o {self.bin / 'my build' / path} ", command)

    def test_all_builds_both_roles_without_installing(self):
        self.invoke("all", "--build-only")
        commands = self.log.read_text()
        self.assertNotIn("sudo", commands)
        self.assertNotIn("apt-get", commands)
        self.assertIn("installDist", commands)
        self.assertIn("build -tags sdl", commands)
        self.assertIn("--target tacvm tacos_map_tc tacos_analyzer_tc tacos_server", commands)

    def test_failed_build_stops_immediately(self):
        self.invoke("client", "--build-only", fail="gradlew", ok=False)
        self.assertNotIn("cmake", self.log.read_text())


if __name__ == "__main__":
    unittest.main()
