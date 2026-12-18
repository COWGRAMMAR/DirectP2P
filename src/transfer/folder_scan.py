import os
import stat
from dataclasses import dataclass
from pathlib import Path

MAX_COMPONENT_CHARS = 255
MAX_RELATIVE_PATH_CHARS = 1024

_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {"COM%d" % index for index in range(1, 10)}
    | {"LPT%d" % index for index in range(1, 10)}
)
_FORBIDDEN_CHARS = frozenset(':*?"<>|')


class FolderScanCancelled(Exception):
    pass


@dataclass(frozen=True)
class ScannedFile:
    path: Path
    relative_path: str


@dataclass(frozen=True)
class FolderScan:
    root_name: str
    files: tuple
    directories: tuple
    skipped_symlinks: int = 0

    @property
    def file_count(self):
        return len(self.files)

    @property
    def directory_count(self):
        return len(self.directories)


def _check_segment(segment):
    if not segment:
        raise ValueError("empty path segment")
    if any(char in _FORBIDDEN_CHARS for char in segment):
        raise ValueError("invalid character in path segment: " + segment)
    if segment != segment.rstrip(" ."):
        raise ValueError("path segment ends with dot or space: " + segment)
    if segment.split(".")[0].upper() in _RESERVED_NAMES:
        raise ValueError("reserved name in path segment: " + segment)
    if len(segment) > MAX_COMPONENT_CHARS:
        raise ValueError("path segment too long: " + segment)


def _check_relative_path(relative):
    if len(relative) > MAX_RELATIVE_PATH_CHARS:
        raise ValueError("relative path too long: " + relative)
    for segment in relative.split("/"):
        _check_segment(segment)


def scan_folder(root, cancel_event=None):
    def cancelled():
        return cancel_event is not None and cancel_event.is_set()

    root = Path(root).absolute()
    if root.is_symlink() or not root.is_dir():
        raise ValueError(
            "folder root must be an existing directory, not a symlink: " + str(root)
        )
    _check_segment(root.name)

    def raise_error(error):
        raise error

    found_files = []
    found_directories = []
    skipped_symlinks = 0
    for dirpath, dirnames, filenames in os.walk(
        root, topdown=True, followlinks=False, onerror=raise_error
    ):
        if cancelled():
            raise FolderScanCancelled()
        base = Path(dirpath)
        # os.walk lists symlinked directories even with followlinks=False.
        kept = []
        for name in dirnames:
            if (base / name).is_symlink():
                skipped_symlinks += 1
            else:
                kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            if cancelled():
                raise FolderScanCancelled()
            path = base / name
            if path.is_symlink():
                skipped_symlinks += 1
                continue
            if not stat.S_ISREG(os.lstat(path).st_mode):
                continue
            found_files.append((path.relative_to(root).as_posix(), path))
        relative = base.relative_to(root).as_posix()
        if relative != ".":
            _check_relative_path(relative)
            found_directories.append(relative)

    files = []
    for relative, path in sorted(found_files):
        _check_relative_path(relative)
        files.append(ScannedFile(path=path, relative_path=relative))

    file_parents = set()
    for entry in files:
        parts = entry.relative_path.split("/")
        for index in range(1, len(parts)):
            file_parents.add("/".join(parts[:index]))

    directories = [
        relative
        for relative in sorted(found_directories)
        if relative not in file_parents
    ]

    return FolderScan(
        root_name=root.name,
        files=tuple(files),
        directories=tuple(directories),
        skipped_symlinks=skipped_symlinks,
    )
