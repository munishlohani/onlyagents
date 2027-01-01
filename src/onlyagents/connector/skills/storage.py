"""Local skill storage and discovery in operator-configured directories."""

import os
import re
import stat
from contextlib import contextmanager, suppress
from pathlib import Path

from .generator import _NAME

_SKILL_FILE = "SKILL.md"
_PENDING_FILE = ".SKILL.md.pending"
_PROFILE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_DIRECTORY_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


def _validate_filename(filename: str) -> None:
    if (
        not isinstance(filename, str)
        or any(character in filename for character in ("/", "\\", "\x00"))
        or Path(filename).suffix.lower() != ".md"
    ):
        raise ValueError("Filename must be a single Markdown filename ending in .md")


@contextmanager
def _open_root(path: Path, *, create: bool = False):
    # Walk by directory descriptor so no component can become a symlink
    # between validation and use.
    fd = os.open(path.anchor, _DIRECTORY_FLAGS)
    try:
        for component in path.parts[1:]:
            if create:
                with suppress(FileExistsError):
                    os.mkdir(component, mode=0o700, dir_fd=fd)
            child = os.open(component, _DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _open_skill(root_fd: int, name: str):
    fd = os.open(name, _DIRECTORY_FLAGS, dir_fd=root_fd)
    try:
        yield fd
    finally:
        os.close(fd)


class SkillStorage:
    """Save locally and read Markdown within operator-configured roots.

    Resolve configured aliases at construction so reads can use either path.
    Open each component beneath those roots without following symlinks.
    """

    def __init__(
        self,
        profile: str,
        directory: Path | None = None,
        *,
        read_dirs: list[Path] | None = None,
    ):
        if not isinstance(profile, str) or not _PROFILE.fullmatch(profile):
            raise ValueError("Profile must contain 1–64 letters, digits, underscores or hyphens")
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            raise NotImplementedError("Skill storage requires POSIX directory descriptors")

        self.profile = profile
        self.directory = (
            Path.home().resolve() / ".onlyagents" / "skills" / profile
            if directory is None
            else Path(directory).expanduser().resolve()
        )
        self._read_roots = {self.directory: self.directory}
        if directory is not None:
            self._read_roots[Path(directory).expanduser().absolute()] = self.directory
        for authorized in read_dirs or []:
            path = Path(authorized).expanduser().absolute()
            root = path.resolve()
            self._read_roots[path] = root
            self._read_roots[root] = root

    def _read_root(self, directory: Path | None) -> Path:
        if directory is None:
            return self.directory
        path = Path(directory).expanduser()
        if ".." in path.parts:
            raise PermissionError("Skill directory cannot contain '..'")
        if not path.is_absolute():
            path = self.directory / path
        for ancestor in (path, *path.parents):
            root = self._read_roots.get(ancestor)
            if root is not None:
                return root / path.relative_to(ancestor)
        raise PermissionError("Skill directory was not authorized for reading")

    def save(self, name: str, content: str) -> Path:
        """Create a new skill and return the absolute path to its SKILL.md."""
        if not isinstance(name, str) or len(name) > 64 or not _NAME.fullmatch(name):
            raise ValueError("Skill name must be 1–64 lowercase letters, digits or single hyphens")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Skill content cannot be empty")

        with _open_root(self.directory, create=True) as root_fd:
            os.mkdir(name, mode=0o700, dir_fd=root_fd)
            try:
                with _open_skill(root_fd, name) as skill_fd:
                    fd = os.open(
                        _PENDING_FILE,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        0o600,
                        dir_fd=skill_fd,
                    )
                    try:
                        with os.fdopen(fd, "w", encoding="utf-8", newline="") as file:
                            file.write(content)
                        os.link(
                            _PENDING_FILE, _SKILL_FILE,
                            src_dir_fd=skill_fd, dst_dir_fd=skill_fd, follow_symlinks=False,
                        )
                    finally:
                        os.unlink(_PENDING_FILE, dir_fd=skill_fd)
            except BaseException:
                with suppress(OSError):
                    os.rmdir(name, dir_fd=root_fd)
                raise
        return self.directory / name / _SKILL_FILE

    def list_skills(self, directory: Path | None = None) -> list[str]:
        """List immediate directory entries, excluding hidden names."""
        path = self._read_root(directory)
        try:
            with _open_root(path) as fd:
                return sorted(name for name in os.listdir(fd) if not name.startswith("."))
        except FileNotFoundError:
            if directory is None:
                return []
            raise

    def get_skill(self, directory: Path | None = None, filename: str = _SKILL_FILE) -> str:
        """Read a Markdown file in the supplied directory, defaulting to SKILL.md."""
        _validate_filename(filename)
        path = self._read_root(directory)
        with _open_root(path) as directory_fd:
            fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            with os.fdopen(fd, "r", encoding="utf-8", newline="") as file:
                if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                    raise ValueError("Skill file must be a regular file")
                return file.read()
