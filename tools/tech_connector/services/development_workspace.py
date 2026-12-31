"""An in-memory text workspace limited to caller-approved source snapshots."""

from __future__ import annotations

import codecs
import hashlib
from itertools import islice
import json
import ntpath
from pathlib import Path, PureWindowsPath
import re
import stat

from .state_inspection import _project_target, inspect_project_output


_PAGE_SIZE = 50

_EXTENSIONS = frozenset(
    "py pyw pyi js jsx mjs cjs ts tsx mts cts cs cpp cc cxx c h hpp hxx inl m mm rs go java "
    "kt kts scala swift php rb lua sh bash ps1 bat cmd cmake sql mel ms mcr gd gdshader "
    "hlsl hlsli usf ush glsl vert frag shader compute osl vfl vex qml qss vue svelte html htm "
    "css scss less xml xaml ui md rst txt json jsonc toml ini cfg conf yaml yml properties "
    "uproject uplugin csproj sln asmdef tscn tres".split()
)
_EXCLUDED = {
    "__pycache__", "_tc_validation", "__tech_connector_validation__", "node_modules",
    "site-packages", "venv", "build", "dist", "target", "generated", "cache", "caches",
    "binaries", "intermediate", "saved", "deriveddatacache", "private_backend", "temp",
}
_PRIVATE_NAME = re.compile(
    r"(?:^|[._-])(?:secret[s]?|credentials?|passwords?|tokens?|api[_-]?keys?|key[s]?|"
    r"private[_-]?key|service[_-]?account|id_rsa|id_ed25519|keystore|pem|pfx|env)(?:[._-]|$)", re.I,
)
_PRIVATE_DATA = re.compile(
    r"""(?i)-----BEGIN [^-\r\n]*PRIVATE KEY-----|\bbearer\s+[\w.~+/=-]+|"""
    r"""(?:private[_-]?key|api[_-]?key|authorization|password|client[_-]?secret|token|secret)"""
    r"""['"]?\s*[:=]\s*['"][^'"\r\n]+['"]"""
)


def _project_root(root: Path) -> Path:
    base = Path(root).absolute()
    if (not base.is_dir() or base.resolve(strict=True) != base or base.is_symlink()
            or base.name.startswith(".") or base.name.casefold() in _EXCLUDED):
        raise ValueError("Expected an unredirected project directory.")
    return base


def _source_path(root: Path, path: Path, *, editable: bool) -> Path:
    from .project_edit.source.patches import _is_forbidden_edit_path

    supported = path.suffix[1:].casefold() in _EXTENSIONS or path.name.casefold() in {"makefile", "dockerfile"}
    if not supported or any(
        part.startswith(".") or part.casefold() in _EXCLUDED or _PRIVATE_NAME.search(part)
        for part in path.parts
    ):
        raise ValueError("Only approved, non-sensitive source and configuration files are available.")
    target = _project_target(root, str(root / path))
    if editable and _is_forbidden_edit_path(str(target)):
        raise ValueError("The project edit policy excludes this file.")
    try:
        info = target.lstat()
    except FileNotFoundError:
        return target
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected a regular file without links: {path}")
    return target


def _check_contents(data: bytes) -> None:
    _check_sensitive_text(_text(data))


def _check_sensitive_text(text: str) -> None:
    from .maintenance_service import _SECRET_TEXT_PATTERNS, _URL_USERINFO_PATTERN

    # Literal token formats are useful here. A variable assignment such as
    # token = get_token() is source code, not an embedded credential.
    if (_PRIVATE_DATA.search(text) or _URL_USERINFO_PATTERN.search(text)
            or any(p.search(text) for p in _SECRET_TEXT_PATTERNS if not p.groups)):
        raise ValueError("The file appears to contain credentials or private key material.")


def _reserved(part: str) -> bool:
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def _relative(value: str | Path) -> Path:
    if not isinstance(value, (str, Path)):
        raise ValueError("A project-relative path is required.")
    raw = str(value).replace("\\", "/")
    parts = raw.split("/")
    if (PureWindowsPath(raw).anchor or any(
        not part or part in {".", ".."} or part.endswith((" ", "."))
        or re.search(r'[\x00-\x1f<>:"|?*]', part) or _reserved(part)
        for part in parts
    )):
        raise ValueError("Expected a relative path without aliases or traversal.")
    return Path(*parts)


def _page(rows, offset: int, field: str) -> dict:
    if type(offset) is not int or offset < 0:
        raise ValueError("The page offset must be a non-negative integer.")
    items = list(islice(rows, offset, offset + _PAGE_SIZE + 1))
    return {"ok": True, field: items[:_PAGE_SIZE],
            "next_offset": offset + _PAGE_SIZE if len(items) > _PAGE_SIZE else None}


def _text(data: bytes) -> str:
    if not isinstance(data, bytes) or b"\0" in data:
        raise ValueError("Only UTF-8 text snapshots are supported.")
    return data.decode("utf-8-sig")


def _reject_constant(token: str):
    raise ValueError(f"{token} is not a JSON number.")


def _check_syntax(path: Path, data: bytes) -> dict:
    """Only check syntax. Never import the candidate or invoke a project command."""
    result = {"path": path.as_posix(), "sha256": hashlib.sha256(data).hexdigest()}
    suffix = path.suffix.casefold()
    try:
        if suffix in {".py", ".pyi", ".pyw"}:
            result["check"] = "python_compile"
            compile(data, path.as_posix(), "exec", dont_inherit=True)
        elif suffix == ".json":
            result["check"] = "json_parse"
            json.loads(_text(data), parse_constant=_reject_constant)
        else:
            return {**result, "status": "unchecked", "check": None}
    except (SyntaxError, ValueError, OverflowError, RecursionError) as error:
        return {**result, "status": "failed", "error": str(error)}
    return {**result, "status": "passed"}


class DevelopmentSourceChanged(RuntimeError):
    """A source or destination no longer has the captured identity and content."""


class DevelopmentWorkspace:
    """Expose only explicit files, keeping every proposed edit off disk.

    Existing files must match the supplied bytes. None reserves an absent
    writable file. The caller retains responsibility for preview, approval,
    behavioral checks and publication against the approved originals.
    """

    def __init__(self, root: Path, *, readable: dict[Path, bytes],
                 writable: dict[Path, bytes | None], compiler: bool = False):
        if type(compiler) is not bool:
            raise ValueError("Compiler opt-in must be Boolean.")
        self._compiler = compiler
        self._root = _project_root(root)
        self._source: dict[Path, bytes | None] = {}
        self._staged: dict[Path, bytes] = {}
        self._writable: set[Path] = set()
        self._versions: dict[Path, str] = {}
        for editable, files in ((False, readable), (True, writable)):
            for raw, data in files.items():
                path = _relative(raw)
                if path in self._source:
                    raise ValueError("Overlapping approved file entries.")
                _source_path(self._root, path, editable=editable)
                if data is not None or not editable:
                    _check_contents(data)
                if editable:
                    self._writable.add(path)
                self._source[path] = data

        self._paths = sorted(self._source)
        for path in self._paths:
            if any(parent in self._source for parent in path.parents):
                raise ValueError("A file cannot also be a parent directory.")
            self._versions[path] = self._version(path)

    @classmethod
    def from_files(cls, root: Path, *, readable=(), writable=(), compiler: bool = False) -> DevelopmentWorkspace:
        """Snapshot only the supplied files. No enumeration, globbing or transitive imports."""
        base = _project_root(root)
        approved = {}
        for editable, paths in ((False, readable), (True, writable)):
            if isinstance(paths, (str, bytes, Path)):
                raise ValueError("Expected a list of relative paths.")
            for raw in paths:
                path = _relative(raw)
                if path in approved and approved[path][1] != editable:
                    raise ValueError("Read-only references cannot be promoted to edit targets.")
                approved[path] = _source_path(base, path, editable=editable), editable

        references, edits, revisions = {}, {}, {}
        for path, (target, editable) in approved.items():
            if editable and not target.exists():
                edits[path] = None
                continue
            data = bytearray()
            snapshot = inspect_project_output(base, str(target), capture=data)
            if snapshot["revision"] == "absent":
                raise ValueError(f"Missing approved source: {path}")
            revisions[path] = snapshot["revision"]
            (edits if editable else references)[path] = bytes(data)
        workspace = cls(base, readable=references, writable=edits, compiler=compiler)
        if any(workspace._versions[path] != version for path, version in revisions.items()):
            raise DevelopmentSourceChanged("An approved source was replaced while opening the workspace.")
        return workspace

    def snapshot(self) -> dict[Path, bytes]:
        """Return a detached view of all current files, excluding uncreated reservations."""
        return {p: data for p in self._paths if (data := self._contents(p)) is not None}

    def _version(self, path: Path) -> str:
        target = _project_target(self._root, str(self._root / path))
        expected = self._source[path]
        if expected is None:
            if target.exists() or target.is_symlink():
                raise DevelopmentSourceChanged(f"New file destination is occupied: {path}")
            for parent in target.parents:
                if parent.exists():
                    if not parent.is_dir():
                        raise ValueError(f"Invalid parent directory for {path}")
                    break
            return "absent"
        try:
            info = target.lstat()
        except FileNotFoundError as error:
            raise DevelopmentSourceChanged(f"Expected source is missing: {path}") from error
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Expected a regular file without links: {path}")
        if info.st_size != len(expected):
            raise DevelopmentSourceChanged(f"Source changed: {path}")
        observation = inspect_project_output(self._root, str(target))
        if observation["state"].get("sha256") != hashlib.sha256(expected).hexdigest():
            raise DevelopmentSourceChanged(f"Source changed: {path}")
        return observation["revision"]

    def _require_current(self, path: Path) -> None:
        if path not in self._source:
            raise ValueError("Path is outside the approved file set.")
        try:
            if self._version(path) == self._versions[path]:
                return
        except (OSError, ValueError) as error:
            raise DevelopmentSourceChanged(f"Source is no longer available: {path}") from error
        raise DevelopmentSourceChanged(f"Source identity changed: {path}")

    def _contents(self, path: Path) -> bytes | None:
        self._require_current(path)
        return self._staged.get(path, self._source[path])

    def list_files(self, query: str = "", offset: int = 0) -> dict:
        """Page through the approved manifest, including reserved new paths."""
        if not isinstance(query, str):
            raise ValueError("The path filter must be text.")
        needle = query.replace("\\", "/").casefold()
        rows = (
            {"path": p.as_posix(), "writable": p in self._writable,
             "exists": self._contents(p) is not None, "changed": p in self._staged}
            for p in self._paths if needle in p.as_posix().casefold()
        )
        return _page(rows, offset, "files")

    def search(self, text: str, offset: int = 0) -> dict:
        """Find literal matching lines in the current in-memory files."""
        if not isinstance(text, str) or not text or "\n" in text or "\r" in text:
            raise ValueError("Supply nonempty search text on one line.")
        rows = (
            {"path": p.as_posix(), "line": i, "text": line}
            for p in self._paths
            for i, line in enumerate(_text(self._contents(p) or b"").splitlines(), 1)
            if text in line
        )
        return _page(rows, offset, "matches")

    def read(self, path: str | Path, start: int = 1, count: int = 100) -> dict:
        """Read a one-based range without altering spaces, line endings or the final newline."""
        name = _relative(path)
        if type(start) is not int or type(count) is not int or min(start, count) < 1:
            raise ValueError("The first line and line count must be positive integers.")
        data = self._contents(name)
        if data is None:
            raise ValueError("This file has not been created yet.")
        lines = _text(data).splitlines(keepends=True)
        end = start - 1 + count
        return {"ok": True, "path": name.as_posix(), "start": start,
                "text": "".join(lines[start - 1:end]),
                "next_start": end + 1 if end < len(lines) else None}

    def replace(self, path: str | Path, before: str, after: str) -> dict:
        """Stage exactly one unambiguous text replacement or populate an empty file."""
        name = _relative(path)
        if name not in self._writable:
            raise ValueError("This file is outside the approved edit scope.")
        if not isinstance(before, str) or not isinstance(after, str) or "\x00" in after:
            raise ValueError("Replacement arguments must be text.")
        data = self._contents(name) or b""
        original = _text(data)
        index = original.find(before)
        if index < 0 or (not before and original) or original.find(before, index + 1) >= 0:
            raise ValueError("The original text must match exactly once. Read the current lines.")
        if "\r\n" in original and "\n" not in original.replace("\r\n", ""):
            after = after.replace("\r\n", "\n").replace("\n", "\r\n")
        updated = original[:index] + after + original[index + len(before):]
        if updated == original:
            raise ValueError("The proposed edit does not change the file.")
        codec = "utf-8-sig" if data.startswith(codecs.BOM_UTF8) else "utf-8"
        encoded = updated.encode(codec)
        _check_contents(encoded)
        if encoded == self._source[name]:
            self._staged.pop(name, None)
        else:
            self._staged[name] = encoded
        return {"ok": True, "path": name.as_posix(), "changed": name in self._staged}

    def changes(self) -> dict[Path, bytes]:
        """Return a copy only while all approved inputs and destinations remain current."""
        for path in self._paths:
            self._require_current(path)
        return dict(self._staged)

    def verify(self) -> dict:
        """Report syntax evidence for the exact staged bytes, never behavioral success."""
        from .development_checks import syntax_check

        result = syntax_check(self.changes(), compiler=self._compiler)
        self.changes()
        return {"ok": result["ok"], "results": result["details"], "verified_behavior": False}


def _build_member(path: Path) -> None:
    """Apply the same privacy boundary to explicit paths and every descendant."""
    if str(_relative(path)) != str(path) or any(
        part.startswith(".") or part.casefold() in _EXCLUDED or _PRIVATE_NAME.search(part)
        or part.casefold().endswith((".p12", ".jks", ".ppk"))
        for part in path.parts
    ):
        raise ValueError(f"Private, generated or ambiguous build input: {path}")


class ProjectBuildInputs:
    """Controller-only build data. These bytes never expand the model's file scope.

    Each directory opts in its complete tree. Refuse the whole input if a
    descendant can't be staged, rather than building an incomplete substitute.
    An empty selection uses only the development workspace at overlay time.
    """

    def __init__(self, root: Path, inputs, *, cancel_event=None):
        self._root = _project_root(root).resolve(strict=True)
        self._cancel = cancel_event
        self._check_cancelled()
        if not isinstance(inputs, (list, tuple)) or not all(isinstance(p, (str, Path)) for p in inputs):
            raise ValueError("Expected a list of build inputs relative to the project.")
        self._inputs = tuple(Path() if str(item) == "." else _relative(item) for item in inputs)
        names = set(self._inputs)
        if len(names) != len(inputs) or any(names.intersection(p.parents) for p in names):
            raise ValueError("Duplicate or overlapping build inputs.")
        try:
            self._entries = self._scan()
        except OSError as exc:
            raise ValueError("A selected build input is missing or unreadable.") from exc
        self.directories = tuple(sorted(
            p for p, entry in self._entries.items() if p.parts and stat.S_ISDIR(entry[1])
        ))
        self._files: dict[Path, bytes] = {}
        self._versions: dict[Path, str] = {}
        for path, entry in self._entries.items():
            if stat.S_ISREG(entry[1]):
                data = bytearray()
                self._versions[path] = self._inspect(path, data)
                # Inspect embedded credential markers without changing binary
                # content or requiring third-party assets to decode as UTF-8.
                _check_sensitive_text(data.decode("latin-1").replace("\x00", ""))
                self._files[path] = bytes(data)
        self._check_membership()

    def _check_cancelled(self):
        if self._cancel is not None and self._cancel.is_set():
            raise DevelopmentSourceChanged("Build input capture cancelled.")

    def _scan(self):
        """Bind directory membership and identities without following links."""
        root = _project_root(self._root)
        entries = {}
        spellings = {}
        # Include ancestors for identity checks only. Selecting one file must
        # never read, enumerate or depend on an unselected sibling.
        ancestors = {p for path in self._inputs for p in path.parents} | {Path()}
        pending = [(p, True) for p in self._inputs]
        pending.extend((p, False) for p in ancestors.difference(self._inputs))
        while pending:
            self._check_cancelled()
            path, recursive = pending.pop()
            if path.parts:
                _build_member(path)
            name = path.as_posix()
            if spellings.setdefault(name.casefold(), name) != name:
                raise ValueError(f"Build input alias: {path}")
            target = root / path
            info = target.lstat()
            if (stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                    or str(target.resolve(strict=True)) != str(target)):
                raise ValueError(f"Redirected build input: {path}")
            entry = (name, info.st_mode, info.st_dev, info.st_ino)
            if stat.S_ISDIR(info.st_mode):
                if recursive:
                    for child in target.iterdir():
                        self._check_cancelled()
                        pending.append((path / child.name, True))
            elif recursive and stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                entry += (info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            else:
                raise ValueError(f"Expected an unlinked regular file or directory: {path}")
            entries[path] = entry
        return entries

    def _inspect(self, path: Path, capture=None) -> str:
        self._check_cancelled()
        try:
            result = inspect_project_output(self._root, str(self._root / path), capture=capture)
        except (OSError, ValueError) as exc:
            raise DevelopmentSourceChanged(f"Build input changed while reading {path}.") from exc
        self._check_cancelled()
        if result["revision"] == "absent":
            raise DevelopmentSourceChanged(f"Build input disappeared: {path}")
        return result["revision"]

    def _check_membership(self):
        try:
            if self._scan() != self._entries:
                raise DevelopmentSourceChanged("Build input membership or identity changed.")
        except (OSError, ValueError) as exc:
            raise DevelopmentSourceChanged("Build inputs are no longer safe or available.") from exc

    def require_current(self) -> None:
        """Reject added, deleted or replaced members, including same-size edits."""
        self._check_membership()
        for path, revision in self._versions.items():
            if self._inspect(path) != revision:
                raise DevelopmentSourceChanged(f"Build input changed: {path}")
        self._check_membership()

    def overlay(self, snapshot: dict[Path, bytes]) -> dict[Path, bytes]:
        """Return a detached build view with the approved workspace taking precedence."""
        if not isinstance(snapshot, dict):
            raise ValueError("Expected a development workspace snapshot.")
        self.require_current()
        merged = self._files.copy()
        directories = set(self.directories)
        names = {p.as_posix().casefold(): p.as_posix() for p in self._entries}
        for path, data in snapshot.items():
            self._check_cancelled()
            if not isinstance(path, Path) or not isinstance(data, bytes):
                raise ValueError("Expected relative paths and immutable workspace bytes.")
            _build_member(path)
            _source_path(self._root, path, editable=False)
            _check_contents(data)
            if path in directories or any(parent in merged for parent in path.parents):
                raise ValueError(f"File and directory collision in build scope: {path}")
            for part in (path, *path.parents):
                name = part.as_posix()
                if names.setdefault(name.casefold(), name) != name:
                    raise ValueError(f"Build input alias: {path}")
            merged[path] = data
            directories.update(path.parents)
        return merged
