"""
Backends for gConfigs

Backends are just simple classes with at least two methods implemented:
`get` and `keys`.

Example:
    ```python
    class XYZBackend:
        def keys(self):
            # return a iterable of all keys available
            return available_keys

        def get(self, key: str):
            # this method receive a key (identifier of a config)
            # and return its respective value
            if key not in available_keys:
                raise KeyError(f"{key} not set")
            return value
    ```
Notes:
    - If it's not possible to provide a `.keys` method, just declare with
    an empty tuple for example, but the `.get` method is mandatory.
    - `__contains__` is optional. Implement it if `key in configs` can't be
    answered by looking for the key in `.keys`.
    - When a config doesn't exist, `.get` must raise `KeyError` or
    `FileNotFoundError`. These are the only exceptions that make `GConfigs.get`
    use `use_instead` and `default`.
    - Any other exception is a real failure (you don't have permission, the
    server is down, stuff like that) and always reaches the user, even if
    there's a default value.
    - `.get` may have its own keyword arguments. `GConfigs.get` passes to it the
    ones it doesn't know: `configs("KEY", region="sa-east-1")`.
"""

import configparser
import os
import re
import stat
import tomllib
from collections.abc import Iterable, Iterator
from copy import deepcopy
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Protocol

StrPath = str | os.PathLike[str]

# UTF-8, ignoring the BOM some Windows tools write at the beginning of the file.
DEFAULT_ENCODING = "utf-8-sig"


class Backend(Protocol):
    """What `GConfigs` needs from a backend. There's no need to inherit from it."""

    def keys(self) -> Iterable[str]: ...

    def get(self, key: str, /) -> Any: ...


def _read_bytes(filepath: StrPath) -> bytes:
    try:
        return Path(filepath).read_bytes()
    # The path goes through something that is not a directory
    except (FileNotFoundError, NotADirectoryError) as e:
        raise FileNotFoundError(
            f"The file {filepath} doesn't exist. Check if the file is mounted correctly."
        ) from e
    except PermissionError as e:
        raise PermissionError(
            f"The file {filepath} is not readable. Check the file permissions."
        ) from e


# Exceptions about invalid content carry the content itself, which may have secrets.
# That's why they are replaced here and in the backends. The new exception is raised
# outside of the `except` block, so the original one isn't in its `__context__`.


def _decode(content: bytes, encoding: str, filepath: StrPath) -> str:
    try:
        return content.decode(encoding)
    except UnicodeDecodeError as e:
        position = e.start

    raise ValueError(
        f"Could not decode the file {filepath} as {encoding} (byte {position}). "
        "Convert it, or use the 'encoding' argument if the backend supports it."
    )


def _read_text(filepath: StrPath, encoding: str) -> str:
    text = _decode(_read_bytes(filepath), encoding, filepath)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _is_regular_file(path: Path) -> bool:
    """`Path.is_file` may hide permission errors, this doesn't."""
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


class LocalEnv:
    def keys(self) -> Iterable[str]:
        return os.environ.keys()

    def get(self, key: str) -> str:
        value = os.environ.get(key)
        if value is None:
            raise KeyError(
                f"Environment variable '{key}' not set. Check for any "
                "misconfiguration or misspelling of the variable name."
            )

        return value


class LocalFiles:
    def __init__(
        self,
        path: StrPath = "/run/configs",
        pattern: str = "*",
        encoding: str = DEFAULT_ENCODING,
    ) -> None:
        self.pattern = pattern
        self.encoding = encoding
        self.path = path

    @property
    def path(self) -> Path:
        return self._path

    @path.setter
    def path(self, path: StrPath) -> None:
        path = Path(path)
        # `Path.exists` and `Path.is_dir` may hide permission errors, `stat` doesn't.
        try:
            mode = path.stat().st_mode
        except FileNotFoundError as e:
            raise FileNotFoundError(f"The path {path} doesn't exist.") from e
        if not stat.S_ISDIR(mode):
            raise NotADirectoryError(f"The path {path} is not a directory.")

        self._path = path
        # Survives a later `os.chdir`. Symlinks are not resolved here because
        # mounted directories may be symlinks swapped when a secret is rotated.
        self._absolute_path = path.absolute()

    def keys(self) -> Iterator[str]:
        base_path = self._absolute_path.resolve()
        for item in base_path.iterdir():
            # Only list what `get` accepts to return
            file = item.resolve()
            if (
                fnmatch(item.name, self.pattern)
                and file.is_relative_to(base_path)
                and _is_regular_file(file)
            ):
                yield item.name

    def __contains__(self, key: str) -> bool:
        try:
            self._find(key)
        except FileNotFoundError:
            return False
        return True

    def get(self, key: str) -> str:
        return _read_text(self._find(key), self.encoding)

    def _find(self, key: str) -> Path:
        if key in ("", ".", "..") or Path(key).name != key:
            raise FileNotFoundError(
                f"The key '{key}' is not valid for LocalFiles. "
                "Only files directly inside the configured path are supported."
            )

        if not fnmatch(key, self.pattern):
            raise FileNotFoundError(
                f"The key '{key}' doesn't match the pattern '{self.pattern}'."
            )

        base_path = self._absolute_path.resolve()
        file = (base_path / key).resolve()

        if not file.is_relative_to(base_path):
            raise PermissionError(
                f"The key '{key}' resolves outside the allowed path {self.path}."
            )

        if not _is_regular_file(file):
            raise FileNotFoundError(
                f"The file '{key}' doesn't exist. "
                f"Check if your files are mounted on {self.path}. "
                "And remember to check if your system is case sensitive."
            )

        return file


# What may come after a closing quote: nothing or a comment.
_AFTER_QUOTE = re.compile(r"\s*$|\s+#")


class DotEnv:
    def __init__(
        self, filepath: StrPath = ".env", encoding: str = DEFAULT_ENCODING
    ) -> None:
        self.encoding = encoding
        self._data: dict[str, str] = {}
        self.load_file(filepath)

    def keys(self) -> Iterable[str]:
        return self._data.keys()

    def get(self, key: str) -> str:
        value = self._data.get(key)
        if value is None:
            raise KeyError(
                f"The config '{key}' is not set on {self._dotenv_file}. Check "
                "for any misconfiguration or misspelling of the variable name."
            )

        return value

    def load_file(self, filepath: StrPath) -> None:
        data = {}
        lines = enumerate(_read_text(filepath, self.encoding).split("\n"), start=1)
        for number, _line in lines:
            line = _line.lstrip()

            # ignore comments, section title or invalid lines
            if line.startswith(("#", ";", "[")) or "=" not in line:
                continue

            # split on the first =, allows for subsequent `=` in strings
            key, value = line.split("=", 1)
            key = key.strip()

            # allow shell-style `export KEY=value` lines
            key_parts = key.split(maxsplit=1)
            if len(key_parts) == 2 and key_parts[0] == "export":
                key = key_parts[1]

            if not key:
                continue

            if value.lstrip().startswith(('"', "'")):
                value = self._read_quoted(value.lstrip(), number, lines, filepath)
            # Other tools, like Docker Compose, read this as a comment. Guessing would
            # either include a comment in the value or cut a password.
            elif re.search(r"\s#", value):
                raise ValueError(
                    f"Ambiguous '#' on line {number} of {filepath}, it could be a comment "
                    "or part of the value. Surround the value with quotes: "
                    'KEY="value" # comment'
                )

            data[key] = value

        # only replace what was loaded before if everything went well
        self._dotenv_file = filepath
        self._data = data

    def _read_quoted(
        self,
        text: str,
        number: int,
        lines: Iterator[tuple[int, str]],
        filepath: StrPath,
    ) -> str:
        """Return the text between quotes, consuming more `lines` if necessary."""
        quote, text = text[0], text[1:]
        start = number
        value = []
        while quote not in text:
            value.append(text)
            try:
                number, text = next(lines)
            except StopIteration:
                raise ValueError(
                    f"Missing the closing quote ({quote}) for the value that starts "
                    f"on line {start} of {filepath}."
                ) from None

        last, rest = text.split(quote, 1)
        # A forgotten quote would silently swallow the next configs without this.
        if not _AFTER_QUOTE.match(rest):
            raise ValueError(
                f"Unexpected text after the closing quote ({quote}) on line {number} "
                f"of {filepath}, for the value that starts on line {start}. If the "
                "value contains quotes, surround it with the other type of quote."
            )

        return "\n".join([*value, last])


class INIFile:
    def __init__(
        self, filepath: StrPath = ".ini", encoding: str = DEFAULT_ENCODING
    ) -> None:
        self.encoding = encoding
        self.load_file(filepath)

    def keys(self) -> Iterator[str]:
        for section in self._data.sections():
            for option in self._data[section]:
                yield f"{section}.{option}"

    def __contains__(self, key: str) -> bool:
        if not isinstance(key, str):
            return False

        # Option names are case insensitive, so comparing with `keys` isn't enough.
        try:
            self.get(key)
        except KeyError:
            return False
        return True

    def get(self, key: str) -> str:
        if "." not in key:
            raise KeyError(
                f"INIFile keys must use 'section.option' format. Received '{key}'."
            )

        # Section and option names may contain dots themselves (e.g. `[app.db]`),
        # so try every split point, starting from the first dot.
        parts = key.split(".")
        for i in range(1, len(parts)):
            section, option = ".".join(parts[:i]), ".".join(parts[i:])
            if self._data.has_section(section) and self._data.has_option(
                section, option
            ):
                return self._data.get(section, option)

        raise KeyError(
            f"The config '{key}' is not set on {self._ini_file}. Check "
            "for any misconfiguration or misspelling of the variable name."
        )

    def load_file(self, filepath: StrPath) -> None:
        # Values are returned literally, e.g. passwords containing `%`.
        data = configparser.ConfigParser(interpolation=None)
        text = _read_text(filepath, self.encoding)
        error = None
        try:
            data.read_string(text, source=str(filepath))
        except configparser.MissingSectionHeaderError as e:
            error = f"There's no [section] before line {e.lineno}"
        except configparser.ParsingError as e:
            error = f"Invalid lines: {', '.join(str(n) for n, _ in e.errors)}"
        except configparser.DuplicateSectionError as e:
            error = f"Duplicated section '{e.section}' on line {e.lineno}"
        except configparser.DuplicateOptionError as e:
            error = f"Duplicated option '{e.section}.{e.option}' on line {e.lineno}"
        if error is not None:
            raise ValueError(f"Could not parse {filepath}. {error}.")

        # only replace what was loaded before if everything went well
        self._ini_file = filepath
        self._data = data


class TOMLFile:
    def __init__(self, filepath: StrPath = ".toml") -> None:
        self._data: dict[str, Any] = {}
        self.load_file(filepath)

    def keys(self) -> Iterator[str]:
        yield from self._iter_leaf_keys(self._data)

    def _iter_leaf_keys(
        self, data: dict[str, Any], prefix: str | None = None
    ) -> Iterator[str]:
        for key, value in data.items():
            # an empty string is a valid name for a TOML table
            current_key = key if prefix is None else f"{prefix}.{key}"
            if isinstance(value, dict):
                yield from self._iter_leaf_keys(value, current_key)
            else:
                yield current_key

    def __contains__(self, key: str) -> bool:
        if not isinstance(key, str):
            return False

        # `keys` only has the values, but `get` also returns tables.
        try:
            self._lookup(self._data, key.split("."))
        except KeyError:
            return False
        return True

    def get(self, key: str) -> Any:
        try:
            # a copy, so changing a returned list or table doesn't change the config
            return deepcopy(self._lookup(self._data, key.split(".")))
        except KeyError:
            raise KeyError(
                f"The config '{key}' is not set on {self._toml_file}. Check "
                "for any misconfiguration or misspelling of the variable name."
            ) from None

    def _lookup(self, data: Any, parts: list[str]) -> Any:
        # Quoted TOML keys may contain dots (`"a.b" = 1`), so after trying the
        # nested table path, also try joining segments into a single key.
        if not isinstance(data, dict):
            raise KeyError(parts)

        for i in range(1, len(parts) + 1):
            segment = ".".join(parts[:i])
            if segment not in data:
                continue
            if i == len(parts):
                return data[segment]
            try:
                return self._lookup(data[segment], parts[i:])
            except KeyError:
                continue

        raise KeyError(parts)

    def load_file(self, filepath: StrPath) -> None:
        text = _decode(_read_bytes(filepath), "utf-8", filepath)
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            error = str(e)
        else:
            # only replace what was loaded before if everything went well
            self._toml_file = filepath
            self._data = data
            return

        raise ValueError(f"Could not parse {filepath}. {error}.")


class File:
    def __init__(self, encoding: str = DEFAULT_ENCODING) -> None:
        self.encoding = encoding

    def keys(self) -> Iterable[str]:
        return ()

    def __contains__(self, key: StrPath) -> bool:
        # `Path.exists` may hide permission errors, `stat` doesn't.
        try:
            Path(key).stat()
        except (FileNotFoundError, NotADirectoryError):
            return False
        # An empty path is the current directory for `Path`
        return key != ""

    def get(self, key: StrPath) -> str:
        if key == "":
            raise FileNotFoundError("The path of the file is empty.")

        # A directory is an error instead of a missing file. Docker creates one when
        # the file to be mounted doesn't exist, the default value would hide that.
        return _read_text(key, self.encoding)
