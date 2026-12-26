"""Tests for `gconfigs.backends` package."""

import os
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


def test_local_files_get_unreadable_file(monkeypatch, tmp_path):
    """LocalFiles should raise PermissionError for unreadable target files."""
    filepath = tmp_path / "configs" / "password"
    filepath.parent.mkdir(parents=True)
    filepath.write_text("top-secret")

    def deny_read_access(_path, mode):
        return False if mode == os.R_OK else os.access(_path, mode)

    monkeypatch.setattr(os, "access", deny_read_access)

    backend = LocalFiles(path=filepath.parent)
    with pytest.raises(PermissionError):
        backend.get(filepath.name)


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
        "MISMATCHED=\"abc'\n"
        'ONLY_ONE="\n'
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
    assert backend.get("MISMATCHED") == "\"abc'"
    assert backend.get("ONLY_ONE") == '"'
    assert backend.get("NOT_AT_START") == ' "abc"'
    assert backend.get("JSON") == '{"a": "b"}'
    assert backend.get("HASH") == "abc#123"
    assert backend.get("SPACE_AFTER") == "abc"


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


def test_file_get_unreadable_file(monkeypatch, tmp_path):
    filepath = tmp_path / "password"
    filepath.write_text("top-secret")

    def deny_read_access(_path, mode):
        return False if mode == os.R_OK else os.access(_path, mode)

    monkeypatch.setattr(os, "access", deny_read_access)

    backend = File()
    with pytest.raises(PermissionError):
        backend.get(str(filepath))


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
        (DotEnv, "a.b=1", None),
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

    if broken_content:
        (tmp_path / "broken").write_text(broken_content)
        with pytest.raises(Exception, match=r".+"):
            backend.load_file(tmp_path / "broken")
        assert backend.get("a.b") == "1"
