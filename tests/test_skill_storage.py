import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from onlyagents.connector.skills.storage import SkillStorage


@unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX storage")
class SkillStorageTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory).resolve()
        self.storage = SkillStorage("agent", self.root / "skills")

    def test_save_list_get_and_no_overwrite(self):
        content = "# Café\r\n\nInspect logs. 🐍\n"
        path = self.storage.save("python-debugging", content)
        self.storage.save("audit", "# Audit")
        self.assertEqual(path, self.root / "skills/python-debugging/SKILL.md")
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.assertEqual(self.storage.get_skill(path.parent), content)
        self.assertEqual(self.storage.list_skills(), ["audit", "python-debugging"])
        with self.assertRaises(FileExistsError):
            self.storage.save("python-debugging", "Replacement")
        self.assertEqual(path.read_bytes(), content.encode())

    def test_relative_paths_are_rooted_in_storage_from_any_cwd(self):
        path = self.storage.save("debugging", "# Real skill")
        references = path.parent / "references"
        references.mkdir()
        (references / "notes.md").write_text("Real notes", encoding="utf-8")
        unrelated = self.root / "working-directory"
        (unrelated / "debugging/references").mkdir(parents=True)
        (unrelated / "debugging/SKILL.md").write_text("# Wrong skill", encoding="utf-8")
        (unrelated / "debugging/references/notes.md").write_text("Wrong notes", encoding="utf-8")

        original_cwd = Path.cwd()
        try:
            os.chdir(unrelated)
            self.assertEqual(self.storage.list_skills(), ["debugging"])
            self.assertEqual(self.storage.get_skill(Path("debugging")), "# Real skill")
            self.assertEqual(self.storage.list_skills(Path("debugging/references")), ["notes.md"])
            self.assertEqual(
                self.storage.get_skill(Path("debugging/references"), "notes.md"),
                "Real notes",
            )
            self.assertEqual(self.storage.get_skill(path.parent), "# Real skill")
        finally:
            os.chdir(original_cwd)

    def test_relative_traversal_is_rejected_even_if_it_stays_inside_root(self):
        self.storage.save("example", "Local skill")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "SKILL.md").write_text("Unlisted content", encoding="utf-8")
        for directory in (Path(".."), Path("../outside"), Path("example/../example"), outside):
            with self.subTest(directory=directory):
                with self.assertRaises(PermissionError):
                    self.storage.list_skills(directory)
                with self.assertRaises(PermissionError):
                    self.storage.get_skill(directory)

    def test_default_read_directory(self):
        self.storage.directory.mkdir()
        (self.storage.directory / "SKILL.md").write_text("# Default", encoding="utf-8")
        (self.storage.directory / "private.txt").write_text("Unreadable", encoding="utf-8")
        self.assertEqual(self.storage.get_skill(), "# Default")
        with self.assertRaises(ValueError):
            self.storage.get_skill(filename="private.txt")

    def test_default_directory_and_profile_isolation(self):
        with patch("pathlib.Path.home", return_value=self.root):
            first = SkillStorage("agent_1")
            second = SkillStorage("agent_2")
        path = first.save("debugging", "# Debugging")
        self.assertEqual(path, self.root / ".onlyagents/skills/agent_1/debugging/SKILL.md")
        self.assertEqual(second.list_skills(), [])
        with self.assertRaises(FileNotFoundError):
            second.get_skill(Path("debugging"))
        for directory in (path.parent, Path("../agent_1/debugging")):
            with self.subTest(directory=directory), self.assertRaises(PermissionError):
                second.get_skill(directory)

    def test_authorized_external_directory_is_read_only(self):
        external = self.root / "codex"
        skill_dir = external / "External_Skill"
        skill_dir.mkdir(parents=True)
        skill = skill_dir / "SKILL.md"
        skill.write_text("# External", encoding="utf-8")
        (external / "no-skill").mkdir()
        (external / "unrelated.md").touch()
        (external / ".hidden").touch()
        (skill_dir / "NOTES.MD").write_text("Supporting notes", encoding="utf-8")

        with self.assertRaises(PermissionError):
            self.storage.get_skill(skill_dir)
        storage = SkillStorage("agent", self.storage.directory, read_dirs=[external])
        self.assertEqual(storage.list_skills(external), ["External_Skill", "no-skill", "unrelated.md"])
        self.assertEqual(storage.list_skills(skill_dir), ["NOTES.MD", "SKILL.md"])
        self.assertEqual(storage.list_skills(external / "no-skill"), [])
        self.assertEqual(storage.get_skill(skill_dir), "# External")
        self.assertEqual(storage.get_skill(skill_dir, "NOTES.MD"), "Supporting notes")
        path = storage.save("external-skill", "# Local")
        self.assertEqual(path.parent.parent, self.storage.directory)
        with self.assertRaises(PermissionError):
            storage.list_skills(external / ".." / "codex")
        with self.assertRaises(PermissionError):
            storage.list_skills(self.root / "codex-other")
        with self.assertRaises(FileNotFoundError):
            storage.list_skills(external / "missing")
        self.assertEqual(skill.read_text(encoding="utf-8"), "# External")

    def test_configured_alias_and_its_descendants(self):
        target = self.root / "external"
        skill = target / "sample"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("Aliased content", encoding="utf-8")
        alias = self.root / "skills-link"
        alias.symlink_to(target, target_is_directory=True)
        storage = SkillStorage("agent", self.storage.directory, read_dirs=[alias])
        self.assertEqual(storage.list_skills(alias), ["sample"])
        self.assertEqual(storage.get_skill(alias / "sample"), "Aliased content")
        self.assertEqual(storage.get_skill(skill), "Aliased content")
        unconfigured = self.root / "unconfigured"
        unconfigured.symlink_to(target, target_is_directory=True)
        with self.assertRaises(PermissionError):
            storage.get_skill(unconfigured / "sample")

    def test_invalid_names_and_missing_skills(self):
        self.assertEqual(self.storage.list_skills(), [])
        with self.assertRaises(FileNotFoundError):
            self.storage.get_skill()
        with self.assertRaises(ValueError):
            SkillStorage("../bad")
        for name in ("", "..", "../escape", "/absolute", "a\\b", "\x00"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.storage.save(name, "Content")
        for filename in ("", "..", "../escape.md", "/absolute.md", "a\\b.md", "\x00.md", "secret.txt"):
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                self.storage.get_skill(filename=filename)
        with self.assertRaises(ValueError):
            self.storage.save("valid-name", " \t")
        self.assertFalse(self.storage.directory.exists())

    def test_symlinks_and_nonregular_files_cannot_be_read(self):
        external = self.root / "external"
        external.mkdir()
        (external / "SKILL.md").write_text("Unlisted content", encoding="utf-8")
        root = self.storage.directory
        root.mkdir()
        (root / "redirect-dir").symlink_to(external, target_is_directory=True)
        (root / "redirect-file").mkdir()
        (root / "redirect-file/SKILL.md").symlink_to(external / "SKILL.md")
        (root / "fifo").mkdir()
        os.mkfifo(root / "fifo/SKILL.md")
        self.assertEqual(self.storage.list_skills(), ["fifo", "redirect-dir", "redirect-file"])
        for directory in (root / "redirect-dir", Path("redirect-dir")):
            with self.subTest(directory=directory), self.assertRaises(OSError):
                self.storage.list_skills(directory)
        for name in ("redirect-dir", "redirect-file"):
            for directory in (root / name, Path(name)):
                with self.subTest(directory=directory), self.assertRaises(OSError):
                    self.storage.get_skill(directory)
        with self.assertRaises(ValueError):
            self.storage.get_skill(root / "fifo")
        with self.assertRaises(FileExistsError):
            self.storage.save("redirect-dir", "New content")
        self.assertEqual((external / "SKILL.md").read_text(), "Unlisted content")

    def test_replacing_an_authorized_root_with_symlink_does_not_grant_access(self):
        external = self.root / "external"
        external.mkdir()
        storage = SkillStorage("agent", self.storage.directory, read_dirs=[external])
        external.rmdir()
        unrelated = self.root / "unrelated"
        (unrelated / "secret").mkdir(parents=True)
        (unrelated / "secret/SKILL.md").write_text("Unlisted content", encoding="utf-8")
        external.symlink_to(unrelated, target_is_directory=True)
        with self.assertRaises(OSError):
            storage.get_skill(external / "secret")

    def test_existing_empty_skill_directory_is_preserved(self):
        skill = self.storage.directory / "existing"
        skill.mkdir(parents=True)
        with self.assertRaises(FileExistsError):
            self.storage.save("existing", "Content")
        self.assertEqual(list(skill.iterdir()), [])

    def test_failed_write_leaves_no_skill_directory(self):
        with self.assertRaises(UnicodeEncodeError):
            self.storage.save("retry", "\ud800")
        self.assertEqual(self.storage.list_skills(), [])
        self.assertTrue(self.storage.save("retry", "Valid content").is_file())
