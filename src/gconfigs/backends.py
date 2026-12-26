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
            return value
    ```
Notes:
    - If it's not possible to provide a `.keys` method, just declare with
    an empty tuple for example, but the `.get` method is mandatory.
    - `__contains__` is optional. Implement it if `key in configs` can't be
    answered by looking for the key in `.keys`.
    - For errors on `.get` method just throw exceptions.
    (Config doesn't exists, you don't have permission, stuff like that)
    See `GConfigs.get` and you'll see that it has a `default` parameter,
    and of course if you provide a default value it will not throw a exception.
"""

import configparser
import os
import tomllib
from copy import deepcopy
from fnmatch import fnmatch
from pathlib import Path


class LocalEnv:
    def keys(self):
        return os.environ.keys()

    def get(self, key, **kwargs):
        value = os.environ.get(key)
        if value is None:
            raise KeyError(
                f"Environment variable '{key}' not set. Check for any "
                "misconfiguration or misspelling of the variable name."
            )

        return value


class LocalFiles:
    def __init__(self, path="/", pattern="*"):
        self.pattern = pattern
        self.path = path

    @property
    def path(self):
        return self._path

    @path.setter
    def path(self, path):
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"The path {path} doesn't exist.")
        if not path.is_dir():
            raise NotADirectoryError(f"The path {path} is not a directory.")

        self._path = path
        # Survives a later `os.chdir`. Symlinks are not resolved here because
        # mounted directories may be symlinks swapped when a secret is rotated.
        self._absolute_path = path.absolute()

    def keys(self):
        base_path = self._absolute_path.resolve()
        for item in base_path.iterdir():
            # Only list what `get` accepts to return. `is_file` is the last one because
            # it may raise PermissionError for symlinks to outside of the directory.
            if (
                fnmatch(item.name, self.pattern)
                and item.resolve().is_relative_to(base_path)
                and item.is_file()
            ):
                yield item.name

    def get(self, key, **kwargs):
        if Path(key).name != key:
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

        if not file.exists() or not file.is_file():
            raise FileNotFoundError(
                f"Check if your files are mounted on {self.path}. "
                "And remember to check if your system is case sensitive."
            )

        if not os.access(file, os.R_OK):
            raise PermissionError(
                f"The file {file} is not readable. Check the file permissions."
            )

        return file.read_text()


class DotEnv:
    def __init__(self, filepath=".env"):
        self._dotenv_file = None
        self._data = {}
        self.load_file(filepath)

    def keys(self):
        return self._data.keys()

    def get(self, key, **kwargs):
        value = self._data.get(key)
        if value is None:
            raise KeyError(
                f"The config '{key}' is not set on {self._dotenv_file}. Check "
                "for any misconfiguration or misspelling of the variable name."
            )

        return value

    def load_file(self, filepath):
        data = {}
        with open(filepath) as file:
            for _line in file.readlines():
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

                value = value.rstrip("\r\n")
                # whitespace after the closing quote is not part of the value
                quoted = value.rstrip()
                if len(quoted) >= 2 and quoted[0] == quoted[-1] and quoted[0] in "\"'":
                    value = quoted[1:-1]

                data[key] = value

        # only replace what was loaded before if everything went well
        self._dotenv_file = filepath
        self._data = data


class INIFile:
    def __init__(self, filepath=".ini"):
        self._ini_file = None
        self._data = configparser.ConfigParser(interpolation=None)
        self.load_file(filepath)

    def keys(self):
        for section in self._data.sections():
            for option in self._data[section]:
                yield f"{section}.{option}"

    def __contains__(self, key):
        if not isinstance(key, str):
            return False

        # Option names are case insensitive, so comparing with `keys` isn't enough.
        try:
            self.get(key)
        except KeyError:
            return False
        return True

    def get(self, key, **kwargs):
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

    def load_file(self, filepath):
        # Values are returned literally, e.g. passwords containing `%`.
        data = configparser.ConfigParser(interpolation=None)
        if not data.read(filepath):
            raise FileNotFoundError(f"The file {filepath} doesn't exist.")

        # only replace what was loaded before if everything went well
        self._ini_file = filepath
        self._data = data


class TOMLFile:
    def __init__(self, filepath=".toml"):
        self._toml_file = None
        self._data = {}
        self.load_file(filepath)

    def keys(self):
        yield from self._iter_leaf_keys(self._data)

    def _iter_leaf_keys(self, data, prefix=None):
        for key, value in data.items():
            # an empty string is a valid name for a TOML table
            current_key = key if prefix is None else f"{prefix}.{key}"
            if isinstance(value, dict):
                yield from self._iter_leaf_keys(value, current_key)
            else:
                yield current_key

    def get(self, key, **kwargs):
        try:
            # a copy, so changing a returned list or table doesn't change the config
            return deepcopy(self._lookup(self._data, key.split(".")))
        except KeyError:
            raise KeyError(
                f"The config '{key}' is not set on {self._toml_file}. Check "
                "for any misconfiguration or misspelling of the variable name."
            ) from None

    def _lookup(self, data, parts):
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

    def load_file(self, filepath):
        with open(filepath, "rb") as file:
            data = tomllib.load(file)

        # only replace what was loaded before if everything went well
        self._toml_file = filepath
        self._data = data


class File:
    def keys(self):
        return ()

    def get(self, key, **kwargs):
        filepath = Path(key)
        if not filepath.exists():
            raise FileNotFoundError(
                f"The file {filepath} doesn't exist. Check if the file is mounted correctly."
            )

        if not os.access(filepath, os.R_OK):
            raise PermissionError(
                f"The file {filepath} is not readable. Check the file permissions."
            )

        return filepath.read_text()
