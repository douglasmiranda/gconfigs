"""Tests for `gconfigs.backends` package."""

import os
import traceback
from pathlib import Path

import pytest

from gconfigs.backends import DotEnv, File, INIFile, LocalEnv, LocalFiles, TOMLFile


def test_local_env():
    """Tests for `gconfigs.backends.LocalEnv`"""
    os.environ.update({"GCONFIGS_ENV_TEST": "env-test-1"})
    backend = LocalEnv()

    assert "GCONFIGS_ENV_TEST" in backend.keys()
    assert backend.get("GCONFIGS_ENV_TEST") == "env-test-1"
    with pytest.raises(KeyError):
        backend.get("GCONFIGS_NON-EXISTENT-ENV-KEY")


def test_local_mount_file_generic():
    """Tests for `gconfigs.backends.LocalFiles` with path='./tests/files/configs'"""
    with pytest.raises(FileNotFoundError):
        backend = LocalFiles(path="./NON-EXISTENT-DIR")

    with pytest.raises(NotADirectoryError):
        backend = LocalFiles(path="./tests/files/config-files/.env")

    backend = LocalFiles(path="./tests/files/configs")
    assert "CONFIG_TEST" in backend.keys()
    assert backend.get("CONFIG_TEST") == "config-test"

    with pytest.raises(FileNotFoundError):
        backend.get("NON-EXISTENT-CONFIG")


def test_local_files_path_traversal_is_blocked(tmp_path):
    """LocalFiles must reject keys that resolve outside its base directory."""
    allowed_dir = tmp_path / "allowed"
    allowed_dir.mkdir()
    (tmp_path / "outside-secret").write_text("outside")

    backend = LocalFiles(path=allowed_dir)

    with pytest.raises(FileNotFoundError):
        backend.get("../outside-secret")


def symlink_or_skip(link, target, target_is_directory=False):
    try:
        # `Path` because Windows doesn't follow relative targets containing "/"
        link.symlink_to(Path(target), target_is_directory=target_is_directory)
    except OSError:
        pytest.skip("This system doesn't allow creating symlinks.")


def test_local_files_symlink_to_outside_is_blocked(tmp_path):
    allowed_dir = tmp_path / "allowed"
    allowed_dir.mkdir()
    (allowed_dir / "OK").write_text("ok")
    (tmp_path / "outside-secret").write_text("outside")
    symlink_or_skip(allowed_dir / "LINK", tmp_path / "outside-secret")

    backend = LocalFiles(path=allowed_dir)

    with pytest.raises(PermissionError, match=r".*outside the allowed path.*"):
        backend.get("LINK")
    # it's not listed either, so iterating is still possible
    assert list(backend.keys()) == ["OK"]


def test_local_files_symlink_to_locked_directory_is_skipped(tmp_path):
    allowed_dir, locked_dir = tmp_path / "allowed", tmp_path / "locked"
    allowed_dir.mkdir()
    locked_dir.mkdir()
    (allowed_dir / "OK").write_text("ok")
    (locked_dir / "secret").write_text("secret")
    symlink_or_skip(allowed_dir / "LINK", locked_dir / "secret")

    locked_dir.chmod(0)
    try:
        assert list(LocalFiles(path=allowed_dir).keys()) == ["OK"]
    finally:
        locked_dir.chmod(0o700)


def test_local_files_kubernetes_layout_and_rotation(tmp_path):
    """Kubernetes mounts are symlinks to a directory swapped on updates."""
    mount = tmp_path / "secrets"
    for version in ("v1", "v2"):
        (mount / f"..{version}").mkdir(parents=True)
        (mount / f"..{version}" / "TOKEN").write_text(version)
    symlink_or_skip(mount / "..data", "..v1", target_is_directory=True)
    symlink_or_skip(mount / "TOKEN", "..data/TOKEN")

    mounted, inner = LocalFiles(path=mount), LocalFiles(path=mount / "..data")
    assert list(mounted.keys()) == ["TOKEN"]
    assert mounted.get("TOKEN") == inner.get("TOKEN") == "v1"

    (mount / "..data").unlink()
    symlink_or_skip(mount / "..data", "..v2", target_is_directory=True)
    assert mounted.get("TOKEN") == inner.get("TOKEN") == "v2"


def test_local_files_pattern_applies_to_keys_and_get(tmp_path):
    (tmp_path / "APP_NAME").write_text("gconfigs")
    (tmp_path / "ADMIN").write_text("admin")
    backend = LocalFiles(path=tmp_path, pattern="APP_*")

    assert list(backend.keys()) == ["APP_NAME"]
    assert backend.get("APP_NAME") == "gconfigs"
    with pytest.raises(FileNotFoundError, match=r".*doesn't match the pattern.*"):
        backend.get("ADMIN")


def test_local_files_relative_path_survives_chdir(tmp_path, monkeypatch):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "NAME").write_text("gconfigs")
    (tmp_path / "other").mkdir()

    monkeypatch.chdir(tmp_path)
    backend = LocalFiles(path="configs")
    monkeypatch.chdir(tmp_path / "other")

    assert list(backend.keys()) == ["NAME"]
    assert backend.get("NAME") == "gconfigs"


def test_local_files_pattern_is_non_recursive(tmp_path):
    """Patterns must match only files directly inside the configured directory."""
    nested_dir = tmp_path / "configs" / "nested"
    nested_dir.mkdir(parents=True)
    (tmp_path / "configs" / "a.txt").write_text("a")
    (nested_dir / "b.txt").write_text("b")

    backend = LocalFiles(path=tmp_path / "configs", pattern="*.txt")

    keys = tuple(backend.keys())
    assert "a.txt" in keys
    assert "b.txt" not in keys

    with pytest.raises(FileNotFoundError):
        backend.get("nested/b.txt")


def deny_access(path):
    """Remove all permissions, or skip if it has no effect (Windows and root)."""
    path.chmod(0)
    try:
        list(path.iterdir()) if path.is_dir() else path.read_bytes()
    except PermissionError:
        return
    path.chmod(0o700)
    pytest.skip("This user or system ignores file permissions.")


@pytest.fixture
def unreadable_file(tmp_path):
    filepath = tmp_path / "configs" / "password"
    filepath.parent.mkdir()
    filepath.write_text("[a]\nb=top-secret")
    deny_access(filepath)
    return filepath


@pytest.fixture
def file_in_locked_directory(tmp_path):
    filepath = tmp_path / "locked" / "password"
    filepath.parent.mkdir()
    filepath.write_text("top-secret")
    deny_access(filepath.parent)
    yield filepath
    filepath.parent.chmod(0o700)


def test_unreadable_files_raise_permission_error(unreadable_file):
    with pytest.raises(PermissionError, match=r".*not readable.*"):
        LocalFiles(path=unreadable_file.parent).get(unreadable_file.name)
    with pytest.raises(PermissionError, match=r".*not readable.*"):
        File().get(str(unreadable_file))
    with pytest.raises(PermissionError, match=r".*not readable.*"):
        DotEnv(unreadable_file)
    with pytest.raises(PermissionError, match=r".*not readable.*"):
        INIFile(unreadable_file)
    with pytest.raises(PermissionError, match=r".*not readable.*"):
        TOMLFile(unreadable_file)


def test_locked_directory_does_not_look_like_a_missing_file(file_in_locked_directory):
    """`Path.exists` returns False in this case since Python 3.14."""
    path = file_in_locked_directory
    with pytest.raises(PermissionError):
        File().get(str(path))
    with pytest.raises(PermissionError):
        str(path) in File()
    with pytest.raises(PermissionError):
        LocalFiles(path=path.parent).get(path.name)
    with pytest.raises(PermissionError):
        LocalFiles(path=path.parent / "nested")


@pytest.mark.parametrize("key", ["", ".", "..", "directory", "missing"])
def test_local_files_invalid_keys_are_missing_configs(tmp_path, key):
    (tmp_path / "directory").mkdir()
    backend = LocalFiles(path=tmp_path)

    assert key not in backend
    with pytest.raises(FileNotFoundError):
        backend.get(key)


def test_file_path_through_a_file_is_missing(tmp_path):
    (tmp_path / "file").write_text("content")
    path = str(tmp_path / "file" / "nested")

    assert path not in File()
    with pytest.raises(FileNotFoundError):
        File().get(path)


def test_file_contains(tmp_path):
    (tmp_path / "file").write_text("content")
    assert str(tmp_path / "file") in File()
    assert tmp_path / "file" in File()
    assert str(tmp_path / "missing") not in File()

    assert "" not in File()
    with pytest.raises(FileNotFoundError):
        File().get("")


def test_file_directory_is_not_a_missing_file(tmp_path):
    """Docker creates a directory when the file to be mounted doesn't exist."""
    assert str(tmp_path) in File()
    # it's PermissionError on Windows
    with pytest.raises((IsADirectoryError, PermissionError)):
        File().get(str(tmp_path))


def test_toml_contains_agrees_with_get():
    backend = TOMLFile("./tests/files/config-files/.toml")
    assert "database" in backend
    assert "database.pool.size" in backend
    assert "database.missing" not in backend
    assert None not in backend


@pytest.mark.parametrize(
    "backend", [LocalEnv(), File(), DotEnv("./tests/files/config-files/.env")]
)
def test_builtin_backends_reject_unknown_options(backend):
    with pytest.raises(TypeError, match=r".*unexpected keyword argument 'csat'.*"):
        backend.get("KEY", csat=bool)


def test_files_are_utf8_with_or_without_bom(tmp_path):
    path = tmp_path / "config"
    for bom in (b"", b"\xef\xbb\xbf"):
        path.write_bytes(bom + "[a]\nb=sençã".encode())
        assert INIFile(path).get("a.b") == "sençã"
        path.write_bytes(bom + "NAME=sençã".encode())
        assert DotEnv(path).get("NAME") == "sençã"
        assert File().get(str(path)) == "NAME=sençã"
        assert LocalFiles(tmp_path).get("config") == "NAME=sençã"


def test_files_with_another_encoding(tmp_path):
    path = tmp_path / "config"
    path.write_bytes("a.b=sençã".encode("latin-1"))

    assert DotEnv(path, encoding="latin-1").get("a.b") == "sençã"
    assert File(encoding="latin-1").get(str(path)) == "a.b=sençã"
    assert LocalFiles(tmp_path, encoding="latin-1").get("config") == "a.b=sençã"
    for backend_class in (DotEnv, INIFile, TOMLFile):
        with pytest.raises(ValueError, match=r".*config as utf-8.*") as exc_info:
            backend_class(path)
        # UnicodeDecodeError has all the content of the file
        assert not isinstance(exc_info.value, UnicodeDecodeError)
        assert exc_info.value.__context__ is None

    path.write_bytes("[a]\nb=sençã".encode("latin-1"))
    assert INIFile(path, encoding="latin-1").get("a.b") == "sençã"


@pytest.mark.parametrize(
    ("backend_class", "content", "error"),
    [
        (INIFile, "password=hunter2", "line 1"),
        (INIFile, "[a]\nb=1\nhunter2", "Invalid lines: 3"),
        (INIFile, "[a]\nb=hunter2\n[a]", "Duplicated section 'a' on line 3"),
        (INIFile, "[a]\nb=hunter2\nb=1", "Duplicated option 'a.b' on line 3"),
        (TOMLFile, "a = 'hunter2'\nb = [1", "Could not parse .*broken"),
    ],
)
def test_syntax_errors_do_not_expose_the_content(
    tmp_path, backend_class, content, error
):
    (tmp_path / "broken").write_text(content)
    with pytest.raises(ValueError, match=error) as exc_info:
        backend_class(tmp_path / "broken")
    assert "hunter2" not in "".join(traceback.format_exception(exc_info.value))
    # tomllib and configparser exceptions have the content in their attributes
    assert exc_info.value.__context__ is None
    assert not hasattr(exc_info.value, "doc")


def test_dotenv():
    backend = DotEnv("./tests/files/config-files/.env")

    assert "CONFIG-1" in backend.keys()
    with pytest.raises(KeyError):
        backend.get("NON-EXISTENT-CONFIG-KEY")

    # `.get` must filter break lines
    assert "\n" not in backend.get("CONFIG-1") and "\r" not in backend.get(
        "CONFIG-1"
    ), "Breaklines on values must be removed."

    assert backend.get("CONFIG-1") == "config-1"
    assert "config-key-with-spaces" in backend.keys(), "Keys must be stripped."
    assert backend.get("config-value-with-spaces") == " config value with spaces", (
        "values should NOT be stripped."
    )

    assert "COMMENTED-CONFIG" not in backend.keys()
    assert backend.get("CONFIG-EMPTY-VALUE") == "", "Empty values must be empty string."
    assert backend.get("TEST-EMPTY-WITHOUT-NEWLINE") == "", (
        "Final line empty values must be preserved even without trailing newline."
    )

    # just seeing if we can iterate over all configs
    empty_value_keys = {"CONFIG-EMPTY-VALUE", "TEST-EMPTY-WITHOUT-NEWLINE"}
    for key in backend.keys():
        assert not key.startswith(("#", ";", "[")), "Invalid lines must be removed."
        assert "=" not in key
        # keys with empty values should not be asserted as truthy
        if key in empty_value_keys:
            continue

        assert backend.get(key)

    # Empty .env file
    backend.load_file("./tests/files/config-files/.env-empty")
    assert not backend.keys()

    with pytest.raises(FileNotFoundError):
        backend.load_file("./tests/files/config-files/NON-EXISTENT-DOTENV-FILE")


def test_dotenv_export_prefix(tmp_path):
    filepath = tmp_path / ".env"
    filepath.write_text("export FOO=bar\nexport\tTABBED=1\nexported=yes\n")
    backend = DotEnv(str(filepath))

    assert set(backend.keys()) == {"FOO", "TABBED", "exported"}
    assert backend.get("FOO") == "bar"


def test_dotenv_matching_quotes_are_removed(tmp_path):
    filepath = tmp_path / ".env"
    filepath.write_text(
        'DOUBLE="abc"\n'
        "SINGLE='abc'\n"
        'PADDED="  keep spaces  "\n'
        'EMPTY=""\n'
        'NOT_AT_START= "abc"\n'
        'JSON={"a": "b"}\n'
        'HASH="abc#123"\n'
        'SPACE_AFTER="abc" \t\n'
    )
    backend = DotEnv(str(filepath))

    assert backend.get("DOUBLE") == "abc"
    assert backend.get("SINGLE") == "abc"
    assert backend.get("PADDED") == "  keep spaces  "
    assert backend.get("EMPTY") == ""
    assert backend.get("NOT_AT_START") == "abc"
    assert backend.get("JSON") == '{"a": "b"}'
    assert backend.get("HASH") == "abc#123"
    assert backend.get("SPACE_AFTER") == "abc"


def load_dotenv(tmp_path, content):
    (tmp_path / ".env").write_text(content)
    return DotEnv(tmp_path / ".env")


def test_dotenv_multiline_values(tmp_path):
    key = "-----BEGIN KEY-----\nMIIabc=\n  # DEBUG=true==\n\n-----END KEY-----"
    for quote in "\"'":
        backend = load_dotenv(
            tmp_path, f"A=1\nKEY={quote}{key}{quote} # comment\nB=2\nC={quote}{quote}"
        )
        assert {k: backend.get(k) for k in backend.keys()} == {
            "A": "1",
            "KEY": key,
            "B": "2",
            "C": "",
        }


def test_dotenv_windows_line_endings(tmp_path):
    (tmp_path / ".env").write_bytes(b'A="1"\r\nB="x\r\ny"\r\nC=2\r\n')
    backend = DotEnv(tmp_path / ".env")
    assert [backend.get(key) for key in "ABC"] == ["1", "x\ny", "2"]


def test_dotenv_comments_are_only_supported_after_quotes(tmp_path):
    backend = load_dotenv(
        tmp_path, 'A="a # b" # it\'s a "comment"\nB=a#b\nC=#c\nD= d\n#E=e # e'
    )
    assert backend.get("A") == "a # b"
    # without whitespace before it's never a comment
    assert backend.get("B") == "a#b"
    assert backend.get("C") == "#c"
    assert set(backend.keys()) == set("ABCD")


@pytest.mark.parametrize("value", ["hunter2 # comment", "hunter2\t#b", " # hunter2"])
def test_dotenv_ambiguous_comment(tmp_path, value):
    with pytest.raises(ValueError, match=r"Ambiguous '#' on line 2 .*quotes") as e:
        load_dotenv(tmp_path, f"OK=1\nA={value}\n")
    assert "hunter2" not in "".join(traceback.format_exception(e.value))


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ('OK=1\nA="hunter2', "closing quote.*starts on line 2"),
        ("A=\"hunter2'\nB=2", "closing quote.*starts on line 1"),
        # these would swallow or cut values silently
        ('A="hunter2\nB="b"\n', "line 2 .*starts on line 1"),
        ('A="hunter2"b\nC=1\nD=2"\n', "Unexpected text.*line 1 "),
        ('A="{"hunter2": " # b"}"', "Unexpected text.*other type of quote"),
    ],
)
def test_dotenv_invalid_quotes(tmp_path, content, error):
    with pytest.raises(ValueError, match=error) as exc_info:
        load_dotenv(tmp_path, content)
    assert "hunter2" not in "".join(traceback.format_exception(exc_info.value))


def test_file_keys_returns_empty_tuple():
    backend = File()
    assert backend.keys() == tuple()


def test_file_get_success(tmp_path):
    filepath = tmp_path / "secret.txt"
    filepath.write_text("super-secret")

    backend = File()
    assert backend.get(str(filepath)) == "super-secret"


def test_file_get_missing_file():
    backend = File()

    with pytest.raises(FileNotFoundError):
        backend.get("./tests/files/local_file/NON-EXISTENT-FILE")


def test_ini_file():
    backend = INIFile("./tests/files/config-files/.ini")

    keys = tuple(backend.keys())
    assert "app.name" in keys
    assert "database.port" in keys
    assert backend.get("app.name") == "gconfigs"
    assert backend.get("database.port") == "5432"

    with pytest.raises(KeyError):
        backend.get("app.non-existent")

    with pytest.raises(KeyError):
        backend.get("invalid-key-format")


def test_ini_file_dotted_section_and_option_names(tmp_path):
    filepath = tmp_path / "settings.ini"
    filepath.write_text(
        "[app]\nname = gconfigs\n"
        "[app.db]\nhost = localhost\n"
        "[cache]\nredis.url = redis://cache\n"
    )
    backend = INIFile(str(filepath))

    keys = tuple(backend.keys())
    assert keys == ("app.name", "app.db.host", "cache.redis.url")
    # every listed key must be retrievable
    for key in keys:
        backend.get(key)

    assert backend.get("app.db.host") == "localhost"
    assert backend.get("cache.redis.url") == "redis://cache"

    with pytest.raises(KeyError):
        backend.get("app.db.non-existent")


def test_ini_file_values_are_not_interpolated(tmp_path):
    filepath = tmp_path / "settings.ini"
    filepath.write_text(
        "[db]\nuser = admin\npassword = abc%123\ndsn = %(user)s@localhost\n"
    )
    backend = INIFile(str(filepath))

    assert backend.get("db.password") == "abc%123"
    assert backend.get("db.dsn") == "%(user)s@localhost"


def test_ini_file_missing_file():
    with pytest.raises(FileNotFoundError):
        INIFile("./tests/files/config-files/NON-EXISTENT-INI-FILE")


def test_toml_file():
    backend = TOMLFile("./tests/files/config-files/.toml")

    keys = tuple(backend.keys())
    assert "name" in keys
    assert "database.port" in keys
    assert "database.pool.size" in keys

    assert backend.get("name") == "gconfigs"
    assert backend.get("database.port") == 5432
    assert backend.get("database.pool.size") == 10

    with pytest.raises(KeyError):
        backend.get("database.non-existent")


def test_toml_file_quoted_keys_with_dots(tmp_path):
    filepath = tmp_path / "settings.toml"
    filepath.write_text(
        '"a.b" = 1\n'
        '[servers."alpha.example.com"]\n'
        'ip = "10.0.0.1"\n'
        "[database]\n"
        "port = 5432\n"
    )
    backend = TOMLFile(str(filepath))

    keys = tuple(backend.keys())
    assert keys == ("a.b", "servers.alpha.example.com.ip", "database.port")
    # every listed key must be retrievable
    for key in keys:
        backend.get(key)

    assert backend.get("a.b") == 1
    assert backend.get("servers.alpha.example.com.ip") == "10.0.0.1"
    # nested tables are still returned as dicts
    assert backend.get("database") == {"port": 5432}

    with pytest.raises(KeyError):
        backend.get("servers.alpha.example.com.non-existent")
    with pytest.raises(KeyError):
        backend.get("database.port.too-deep")


def test_toml_file_missing_file():
    with pytest.raises(FileNotFoundError):
        TOMLFile("./tests/files/config-files/NON-EXISTENT-TOML-FILE")


def test_toml_file_returned_values_are_copies(tmp_path):
    filepath = tmp_path / "settings.toml"
    filepath.write_text('[app]\nhosts = ["a"]\n')
    backend = TOMLFile(filepath)

    backend.get("app.hosts").append("b")
    backend.get("app")["hosts"].append("c")

    assert backend.get("app.hosts") == ["a"]


def test_toml_file_empty_table_name(tmp_path):
    filepath = tmp_path / "settings.toml"
    filepath.write_text('[""]\nx = 1\n')
    backend = TOMLFile(filepath)

    assert list(backend.keys()) == [".x"]
    assert backend.get(".x") == 1


@pytest.mark.parametrize(
    ("backend_class", "content", "broken_content"),
    [
        (DotEnv, "a.b=1", "a='"),
        (INIFile, "[a]\nb=1", "b=1"),
        (TOMLFile, "[a]\nb='1'", "b="),
    ],
)
def test_failed_load_file_keeps_previous_data(
    tmp_path, backend_class, content, broken_content
):
    filepath = tmp_path / "config"
    filepath.write_text(content)
    backend = backend_class(filepath)

    with pytest.raises(FileNotFoundError):
        backend.load_file(tmp_path / "missing")
    assert backend.get("a.b") == "1"

    (tmp_path / "broken").write_text(broken_content)
    with pytest.raises(ValueError):
        backend.load_file(tmp_path / "broken")
    assert backend.get("a.b") == "1"
