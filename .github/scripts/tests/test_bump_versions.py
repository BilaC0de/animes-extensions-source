import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "bump-versions.py"


class VersionBumpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")
        self.write("lib/alpha/build.gradle.kts", "")
        self.write("lib/beta/build.gradle.kts", 'implementation(project(":lib:alpha"))')
        self.write("lib-multisrc/shared/build.gradle.kts",
                   'baseVersionCode = 4\nimplementation(project(":lib:beta"))')
        self.write("src/fr/themed/build.gradle.kts", 'versionCode = 2\ntheme = "shared"')
        self.write("src/fr/direct/build.gradle.kts",
                   'versionCode = 8\nimplementation(project(":lib:beta"))')
        self.write("src/fr/already/build.gradle.kts",
                   'versionCode = 10\nimplementation(project(":lib:alpha"))')
        self.commit("base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, text=True,
        ).stdout

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def read(self, path):
        return (self.root / path).read_text(encoding="utf-8")

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-qm", message)

    def bump(self, *libs):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--modify-only",
             *(f"lib/{lib}/build.gradle.kts" for lib in libs)],
            cwd=self.root, env={**os.environ, "VERSION_BASE_REF": self.base},
            capture_output=True, text=True,
        )

    def test_multiple_commits_and_transitive_dependencies(self):
        self.write("src/fr/already/build.gradle.kts",
                   'versionCode = 11\nimplementation(project(":lib:alpha"))')
        self.commit("upstream already bumped")
        self.write("notes.txt", "later commit")
        self.commit("later commit")
        self.write("src/fr/new/build.gradle.kts",
                   'versionCode = 1\nimplementation(project(":lib:alpha"))')
        result = self.bump("alpha", "beta")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("baseVersionCode = 5", self.read("lib-multisrc/shared/build.gradle.kts"))
        self.assertIn("versionCode = 2", self.read("src/fr/themed/build.gradle.kts"))
        self.assertIn("versionCode = 9", self.read("src/fr/direct/build.gradle.kts"))
        self.assertIn("versionCode = 11", self.read("src/fr/already/build.gradle.kts"))
        self.assertIn("versionCode = 1", self.read("src/fr/new/build.gradle.kts"))
        self.assertEqual(self.bump("alpha", "beta").returncode, 0)
        self.assertIn("versionCode = 9", self.read("src/fr/direct/build.gradle.kts"))
        self.assertIn("baseVersionCode = 5", self.read("lib-multisrc/shared/build.gradle.kts"))

    def test_theme_already_bumped(self):
        self.write("lib-multisrc/shared/build.gradle.kts",
                   'baseVersionCode = 5\nimplementation(project(":lib:beta"))')
        result = self.bump("alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("baseVersionCode = 5", self.read("lib-multisrc/shared/build.gradle.kts"))
        self.assertIn("versionCode = 9", self.read("src/fr/direct/build.gradle.kts"))

    def test_merge_followed_by_another_commit(self):
        original = self.git("symbolic-ref", "--short", "HEAD").strip()
        self.git("switch", "-qc", "upstream-fixture")
        self.write("lib/alpha/build.gradle.kts", "// changed library")
        self.write("src/fr/already/build.gradle.kts",
                   'versionCode = 11\nimplementation(project(":lib:alpha"))')
        self.commit("upstream library and version")
        self.git("switch", "-q", original)
        self.write("local.txt", "local change")
        self.commit("local change")
        self.git("merge", "-q", "--no-ff", "-m", "merge upstream", "upstream-fixture")
        self.write("notes.txt", "after merge")
        self.commit("after merge")
        result = self.bump("alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("versionCode = 11", self.read("src/fr/already/build.gradle.kts"))
        self.assertIn("baseVersionCode = 5", self.read("lib-multisrc/shared/build.gradle.kts"))

    def test_version_decrease_fails(self):
        self.write("src/fr/already/build.gradle.kts",
                   'versionCode = 9\nimplementation(project(":lib:alpha"))')
        result = self.bump("alpha")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("version decreased", result.stderr)

    def test_theme_bump_cannot_hide_effective_version_decrease(self):
        self.write("lib-multisrc/shared/build.gradle.kts",
                   'baseVersionCode = 5\nimplementation(project(":lib:beta"))')
        self.write("src/fr/themed/build.gradle.kts", 'versionCode = 1\ntheme = "shared"')
        result = self.bump("alpha")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("effective version must increase (6 -> 6)", result.stderr)

    def test_direct_dependency_with_an_already_bumped_theme(self):
        self.write("lib-multisrc/other/build.gradle.kts", "baseVersionCode = 3")
        self.write("src/fr/other/build.gradle.kts",
                   'versionCode = 2\ntheme = "other"\nimplementation(project(":lib:alpha"))')
        self.commit("add another theme")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.write("lib-multisrc/other/build.gradle.kts", "baseVersionCode = 4")
        result = self.bump("alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("versionCode = 2", self.read("src/fr/other/build.gradle.kts"))

    def test_similar_library_names_are_distinct(self):
        self.write("src/fr/similar/build.gradle.kts",
                   'versionCode = 3\nimplementation(project(":lib:alphabet"))')
        self.commit("add unrelated extension")
        self.base = self.git("rev-parse", "HEAD").strip()
        result = self.bump("alpha")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("versionCode = 3", self.read("src/fr/similar/build.gradle.kts"))


if __name__ == "__main__":
    unittest.main()
