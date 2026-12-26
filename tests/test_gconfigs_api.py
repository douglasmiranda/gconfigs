"""Tests for `gconfigs` package.
- There are some asserts that may seem obvious, that's just because they
act like a restriction to things I think, at the moment, that we may have to
talk before changing the way it's implemented.
"""

import json
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

import pytest

import gconfigs as gconfigs
from gconfigs.gconfigs import GConfigs, ValueOutput

from . import DummyBackend


def test_bad_instatiation():
    class MissingGet:
        def keys(self):
            return ()

    class MissingKeys:
        def get(self, key):
            return key

    with pytest.raises(AttributeError):
        GConfigs(backend=MissingGet)
    with pytest.raises(AttributeError):
        GConfigs(backend=MissingKeys)

    with pytest.raises(TypeError, match=r".*required positional argument: 'backend'.*"):
        GConfigs()


def test_package_works_when_copied_into_a_project(tmp_path):
    """The README recommends it, so it can't depend on the package metadata."""
    shutil.copytree(Path(gconfigs.__file__).parent, tmp_path / "gconfigs")
    # -S: without site-packages, where gconfigs is installed
    result = subprocess.run(
        [sys.executable, "-S", "-c", "import gconfigs; print(gconfigs.__version__)"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout.strip() == "0+unknown", result.stderr


def test_defaults():
    # api main endpoints
    gconfigs.envs
    gconfigs.dotenvs
    gconfigs.ini_file
    gconfigs.toml_file
    gconfigs.local_files
    gconfigs.local_file
    # basic expected
    configs = GConfigs(backend=DummyBackend)
    configs.object_type_name
    configs.get
    configs.__call__
    configs.backend
    configs.output_fmt
    # iterator
    configs.iterator
    configs.__next__
    configs.__iter__
    # utilities
    configs.json
    configs.__contains__
    configs.__len__
    configs.__repr__

    assert configs.object_type_name == "KeyValue", (
        "'object_type_name' default value should be 'KeyValue'"
    )


def test_api_uses_the_right_backend(tmp_path, monkeypatch):
    monkeypatch.setenv("GCONFIGS_API_TEST", "from-env")
    assert gconfigs.envs()("GCONFIGS_API_TEST") == "from-env"

    (tmp_path / "custom.env").write_text("NAME=from-dotenv")
    assert gconfigs.dotenvs(tmp_path / "custom.env")("NAME") == "from-dotenv"

    (tmp_path / "custom.ini").write_text("[app]\nname=from-ini")
    assert gconfigs.ini_file(tmp_path / "custom.ini")("app.name") == "from-ini"

    (tmp_path / "custom.toml").write_text("name = 'from-toml'")
    assert gconfigs.toml_file(tmp_path / "custom.toml")("name") == "from-toml"

    (tmp_path / "PASSWORD").write_text("from-file\n")
    assert gconfigs.local_file()(str(tmp_path / "PASSWORD")) == "from-file"

    files = gconfigs.local_files(tmp_path, pattern="PASS*")
    assert files("PASSWORD") == "from-file"
    assert [item.key for item in files] == ["PASSWORD"]


def test_backend_instance_is_never_called():
    class CallableBackend(DummyBackend):
        def __call__(self):
            raise AssertionError("Only classes should be called.")

    backend = CallableBackend()
    assert GConfigs(backend=backend).backend is backend


def test_contains_ini_option_is_case_insensitive_like_get(tmp_path):
    (tmp_path / "settings.ini").write_text("[App]\nAPI_KEY = 1\n")
    ini = gconfigs.ini_file(tmp_path / "settings.ini")

    assert ini("App.API_KEY") == ini("App.api_key") == "1"
    assert "App.API_KEY" in ini
    assert "App.api_key" in ini
    assert "App.other" not in ini
    assert "invalid-key-format" not in ini
    assert None not in ini


def test_object_type_name():
    configs = GConfigs(backend=DummyBackend, object_type_name="DummyConfig")
    assert configs.object_type_name == "DummyConfig"
    configs.object_type_name = "DummyConfigChanged"
    assert configs.object_type_name == "DummyConfigChanged"


def test_get_configs_info():
    configs = GConfigs(backend=DummyBackend)
    # if given key is in configs (backend.keys())
    assert "CONFIG-1" in configs
    assert "NON-EXISTENT-CONFIG" not in configs
    assert len(configs) == len(configs.backend.data)
    assert configs("CONFIG-1") == "config-1"

    # Non existent config
    with pytest.raises(KeyError):
        configs("NON-EXISTENT-CONFIG")

    # Non existent config - return default instead
    assert configs("NON-EXISTENT-CONFIG", default="default") == "default"
    # default argument can be anything
    # achieved by using the `gconfigs.gconfigs.NOTSET`
    assert configs("NON-EXISTENT-CONFIG", default=None) is None
    assert configs("NON-EXISTENT-CONFIG", default=True) is True
    assert configs("NON-EXISTENT-CONFIG", default=False) is False


def test_len_with_generator_keys():
    class GeneratorKeysBackend:
        def keys(self):
            yield from ("A", "B", "C")

        def get(self, key, **kwargs):
            return key

    configs = GConfigs(backend=GeneratorKeysBackend)
    assert len(configs) == 3
    assert "B" in configs


def test_len_with_builtin_generator_backends():
    assert len(gconfigs.local_files("./tests/files/configs")) == 1
    assert len(gconfigs.ini_file("./tests/files/config-files/.ini")) == 4
    assert len(gconfigs.toml_file("./tests/files/config-files/.toml")) == 5


def test_get_is_keyword_only_for_default_and_options():
    """Check if `get` method is properly enforcing the keyword only arguments
    after the `key` argument."""
    configs = GConfigs(backend=DummyBackend)

    with pytest.raises(TypeError):
        configs.get("NON-EXISTENT-CONFIG", "default")


def test_get_formats_default_value_when_key_is_missing():
    configs = GConfigs(backend=DummyBackend)

    value = configs.get("NON-EXISTENT-CONFIG", default=" 1 ", cast=int, strip=True)

    assert value == 1


def test_get_default_none_is_not_casted():
    configs = GConfigs(backend=DummyBackend)

    assert configs.get("NON-EXISTENT-CONFIG", default=None, cast=int) is None
    assert configs.get("NON-EXISTENT-CONFIG", default=None, cast=list) is None
    assert (
        configs.get("NON-EXISTENT-CONFIG", use_instead="NOPE", default=None, cast=bool)
        is None
    )
    # other defaults are still casted
    assert configs.get("NON-EXISTENT-CONFIG", default="1", cast=int) == 1


def test_get_propagates_format_options_to_use_instead_fallback():
    class FallbackBackend:
        def keys(self):
            return ["ALT"]

        def get(self, key, **kwargs):
            if key == "ALT":
                return " 1 "
            raise KeyError(f"'{key}' not set")

    configs = GConfigs(backend=FallbackBackend)

    value = configs.get("PRIMARY", use_instead="ALT", cast=int, strip=True)

    assert value == 1


def test_get_propagates_backend_kwargs_to_use_instead_fallback():
    class BackendWithFallbackKwargs:
        def __init__(self):
            self.calls = []

        def keys(self):
            return ["SECONDARY"]

        def get(self, key, **kwargs):
            self.calls.append((key, kwargs))
            if key == "SECONDARY":
                return "ok"
            raise KeyError(f"'{key}' not set")

    backend = BackendWithFallbackKwargs()
    configs = GConfigs(backend=backend)

    value = configs.get("PRIMARY", use_instead="SECONDARY", profile="staging")

    assert value == "ok"
    assert backend.calls == [
        ("PRIMARY", {"profile": "staging"}),
        ("SECONDARY", {"profile": "staging"}),
    ]


def test_get_does_not_use_default_or_use_instead_on_success_path():
    class TrackingBackend:
        def __init__(self):
            self.calls = []

        def keys(self):
            return ["CONFIG-1", "FALLBACK"]

        def get(self, key, **kwargs):
            self.calls.append(key)
            if key == "CONFIG-1":
                return "config-1"
            if key == "FALLBACK":
                return "fallback"
            raise KeyError(f"'{key}' not set")

    backend = TrackingBackend()
    configs = GConfigs(backend=backend)

    value = configs.get("CONFIG-1", default="default", use_instead="FALLBACK")

    assert value == "config-1"
    assert backend.calls == ["CONFIG-1"]


def test_get_configs_use_instead():
    configs = GConfigs(backend=DummyBackend)

    # First key doesn't exist, use key/config "CONFIG-1" instead
    assert configs("NON-EXISTENT-CONFIG", use_instead="CONFIG-1") == "config-1"
    # neither key nor use_instead exist, so use the default
    assert (
        configs(
            "NON-EXISTENT-CONFIG", use_instead="NON-EXISTENT-CONFIG-2", default="abc"
        )
        == "abc"
    )

    # if we don't have a default value; and key and use_instead doesn't exist;
    # we get a KeyError about the use_instead key not found.
    with pytest.raises(KeyError, match=r".*'NON-EXISTENT-CONFIG-2' not set.*"):
        assert configs("NON-EXISTENT-CONFIG", use_instead="NON-EXISTENT-CONFIG-2")


def test_get_default_and_use_instead_when_file_is_missing(tmp_path):
    """File backends raise FileNotFoundError instead of KeyError."""
    (tmp_path / "NEW").write_text("new")
    files = gconfigs.local_files(tmp_path)
    file = gconfigs.local_file()

    assert files("OLD", default="default") == "default"
    assert files("OLD", use_instead="NEW") == "new"
    assert file(str(tmp_path / "OLD"), default="default") == "default"
    assert file(str(tmp_path / "OLD"), use_instead=str(tmp_path / "NEW")) == "new"


def test_get_use_instead_none_means_not_set():
    configs = GConfigs(backend=DummyBackend)
    with pytest.raises(KeyError, match=r".*'NOPE' not set.*"):
        configs("NOPE", use_instead=None)


def test_get_use_instead_attempts_only_once_then_raises_fallback_error():
    class FailingBackend:
        def __init__(self):
            self.calls = []

        def keys(self):
            return []

        def get(self, key, **kwargs):
            self.calls.append(key)
            raise KeyError(f"'{key}' not set")

    backend = FailingBackend()
    configs = GConfigs(backend=backend)

    with pytest.raises(KeyError, match=r".*'SECONDARY' not set.*"):
        configs.get("PRIMARY", use_instead="SECONDARY")

    assert backend.calls == ["PRIMARY", "SECONDARY"]


def test_get_forwards_backend_kwargs():
    class BackendWithKwargs:
        def __init__(self):
            self.seen = []

        def keys(self):
            return ["CONFIG-1"]

        def get(self, key, **kwargs):
            self.seen.append((key, kwargs))
            return "config-1"

    backend = BackendWithKwargs()
    configs = GConfigs(backend=backend)

    value = configs.get("CONFIG-1", profile="dev", region="sa-east-1")

    assert value == "config-1"
    assert backend.seen == [("CONFIG-1", {"profile": "dev", "region": "sa-east-1"})]


def test_get_calls_output_formatter_with_expected_arguments():
    """Check if `get` method is properly calling the `output_fmt.format_value`
    method with the expected arguments."""

    class SpyOutputFmt:
        def __init__(self):
            self.calls = []

        def format_value(self, value, strip, cast, list_sep, bool_values):
            self.calls.append((value, strip, cast, list_sep, bool_values))
            return "formatted-value"

    spy = SpyOutputFmt()
    configs = GConfigs(backend=DummyBackend, output_fmt=spy)
    bool_values = (("enabled", "disabled"),)

    value = configs.get(
        "CONFIG-1",
        strip=False,
        cast=str,
        list_sep=";",
        bool_values=bool_values,
    )

    assert value == "formatted-value"
    assert spy.calls == [("config-1", False, str, ";", bool_values)]


def test_get_propagates_formatter_errors():
    class ExplodingOutputFmt:
        def format_value(self, value, strip, cast, list_sep, bool_values):
            raise RuntimeError("format failed")

    configs = GConfigs(backend=DummyBackend, output_fmt=ExplodingOutputFmt())

    with pytest.raises(RuntimeError, match=r".*format failed.*"):
        configs.get("CONFIG-1")


def test_access_backend_class_from_gconfigs():
    class DummyBackendExample(DummyBackend):
        def example_method(self, example):
            pass

    configs = GConfigs(backend=DummyBackendExample)
    assert configs.backend.example_method


def test_iterator():
    configs = GConfigs(backend=DummyBackend)
    for config in configs:
        # Make sure the object is a namedtuple
        assert issubclass(config.__class__, tuple) and config._fields, (
            "Looks like the iterator is not returning a namedtuple anymore."
        )
        assert config
        assert config.key
        # guarantee the namedtuple is being properly created
        assert configs(config.key) == config.value, (
            "Looks like the namedtuple is not being properly created."
        )

    # after an iterate in forloops it should have nothing left for next()
    with pytest.raises(StopIteration):
        next(configs)

    # but it's possible to iterator as many as you can with `self.iterator()`
    iter_configs = configs.iterator()
    for config in iter_configs:
        assert config

    # iterating multiple times should always start from the first item again
    first_pass_keys = [config.key for config in configs]
    second_pass_keys = [config.key for config in configs]
    assert first_pass_keys == second_pass_keys
    assert first_pass_keys


def test_json():
    configs = GConfigs(backend=DummyBackend)
    json_ = configs.json()
    assert json_
    # let's turn the json_ into a dict so we can see if it preserved all the configs
    configs_data = json.loads(json_)
    assert all(key in configs.backend.data for key in configs_data)

    assert next(configs), (
        "If `configs` is not iterable after `configs.json()` it's because it's not using the iterator properly."
    )


def test_json_toml_dates(tmp_path):
    (tmp_path / "a.toml").write_text(
        "d = 2020-01-02\nt = 03:04:05\ndt = 2020-01-02T03:04:05Z\n"
    )
    assert json.loads(gconfigs.toml_file(tmp_path / "a.toml").json()) == {
        "d": "2020-01-02",
        "t": "03:04:05",
        "dt": "2020-01-02T03:04:05+00:00",
    }


def test_json_unsupported_type_tells_which_type():
    class ObjectBackend:
        def keys(self):
            return ("A",)

        def get(self, key):
            return object()

    with pytest.raises(TypeError, match=r".*type object.*"):
        GConfigs(backend=ObjectBackend).json()


# gconfigs.ValueOutput tests
# CASTING TYPES TESTS


def test_get_typed_configs():
    """Check if `ValueOutput` is properly preserving types and values."""
    out_fmt = ValueOutput()
    assert out_fmt.format_value("config-1") == "config-1"
    assert out_fmt.format_value(None) is None
    assert out_fmt.format_value(True) is True
    assert out_fmt.format_value(False) is False
    assert out_fmt.format_value(1) == 1
    assert out_fmt.format_value(1.1) == 1.1
    assert out_fmt.format_value([1, 1.1, "a"]) == [1, 1.1, "a"]
    assert out_fmt.format_value((1, 1.1, "a")) == (1, 1.1, "a")
    assert out_fmt.format_value({1, 1.1, "a"}) == {1, 1.1, "a"}
    assert out_fmt.format_value({"a": 1, "b": "b"}) == {"a": 1, "b": "b"}


def test_cast_boolean_based_on_BOOLEAN_VALUES():
    """Considering the default `BOOL_VALUES` in `ValueOutput`, check if the boolean values are properly casted.

    `gconfigs.BOOL_VALUES` is a tuple of tuples, where each inner tuple has the true and false values for that type.
    BOOL_VALUES = (
        ("true", "false"),
        ("1", "0"),
        ("yes", "no"),
        ("y", "n"),
        ("on", "off"),
    )
    """
    out_fmt = ValueOutput()

    assert out_fmt.format_value(True, cast=bool) is True
    assert out_fmt.format_value(False, cast=bool) is False
    assert out_fmt.format_value("true", cast=bool) is True
    assert out_fmt.format_value("false", cast=bool) is False
    # almost unecessary to test all the values, but let's do it anyway to guarantee the defaults:
    assert out_fmt.format_value("1", cast=bool) is True
    assert out_fmt.format_value("0", cast=bool) is False
    assert out_fmt.format_value("yes", cast=bool) is True
    assert out_fmt.format_value("no", cast=bool) is False
    assert out_fmt.format_value("y", cast=bool) is True
    assert out_fmt.format_value("n", cast=bool) is False
    assert out_fmt.format_value("on", cast=bool) is True
    assert out_fmt.format_value("off", cast=bool) is False

    with pytest.raises(ValueError, match=r".*Could not cast the value.*"):
        out_fmt.format_value("invalid", cast=bool)


def test_cast_boolean_custom_values():
    pair = (("enabled", "disabled"),)
    configs = GConfigs(backend=DummyBackend)
    assert configs("NOPE", default="Enabled", cast=bool, bool_values=pair) is True
    assert configs("NOPE", default="disabled", cast=bool, bool_values=pair) is False
    # the given values replace the default ones
    with pytest.raises(ValueError):
        configs("NOPE", default="true", cast=bool, bool_values=pair)


def test_cast_list_builtin_types():
    out_fmt = ValueOutput()
    assert out_fmt.format_value([1, 1.1, "a"], cast=list) == [1, 1.1, "a"]
    assert out_fmt.format_value((1, 1.1, "a"), cast=list) == [1, 1.1, "a"]
    _list = out_fmt.format_value({1, 1.1, "a"}, cast=list)
    # sets don't preserve order, so we need to check if all the values are in the list, instead of checking for equality
    assert all(value in _list for value in (1, 1.1, "a"))


def test_cast_list_list_separator():
    out_fmt = ValueOutput()
    assert out_fmt.format_value("1,1.1,a", cast=list) == ["1", "1.1", "a"]
    assert out_fmt.format_value("1;1.1;a", cast=list, list_sep=";") == ["1", "1.1", "a"]
    # if the value is not a string, it should just return the value as is, even if we pass a list_sep
    assert out_fmt.format_value([1, 1.1, "a"], cast=list, list_sep=";") == [1, 1.1, "a"]


def test_cast_list_separator_from_value_output():
    out_fmt = ValueOutput(list_sep="|")
    assert out_fmt.format_value("a|b,c", cast=list) == ["a", "b,c"]
    # the argument has precedence
    assert out_fmt.format_value("a|b,c", cast=list, list_sep=",") == ["a|b", "c"]


def test_cast_list_single_value_without_separator():
    out_fmt = ValueOutput()
    assert out_fmt.format_value("domain.com", cast=list) == ["domain.com"]
    assert out_fmt.format_value("  domain.com  ", cast=list) == ["domain.com"]
    assert out_fmt.format_value("a,b", cast=list, list_sep=";") == ["a,b"]


def test_cast_list_empty_value():
    out_fmt = ValueOutput()
    assert out_fmt.format_value("", cast=list) == []
    assert out_fmt.format_value("   ", cast=list) == []


def test_cast_list_malformed_json_style():
    out_fmt = ValueOutput()
    with pytest.raises(ValueError):
        out_fmt.format_value("[a, b", cast=list)


def test_cast_list_invalid_non_string_value():
    out_fmt = ValueOutput()
    with pytest.raises(ValueError, match=r".*Could not cast the value.*to list.*"):
        out_fmt.format_value(8080, cast=list)


def test_cast_list_single_value_default():
    configs = GConfigs(backend=DummyBackend)
    assert configs.get("NOT-EXISTENT-KEY", default="domain.com", cast=list) == [
        "domain.com"
    ]


def test_cast_list_value_json_style():
    """These tests won't be extensive, because we would just be testing the `json.loads` behavior."""
    out_fmt = ValueOutput()
    assert out_fmt.format_value('[1, 1.1, "a", null]', cast=list) == [1, 1.1, "a", None]

    # Common mistake: single quotes instead of double quotes in JSON style list
    with pytest.raises(ValueError, match=r".*Expecting value:*"):
        assert out_fmt.format_value("[1, 1.1, 'a']", cast=list)


def test_cat_tuple_builtin_types():
    out_fmt = ValueOutput()
    assert out_fmt.format_value((1, 1.1, "a"), cast=tuple) == (1, 1.1, "a")
    assert out_fmt.format_value([1, 1.1, "a"], cast=tuple) == (1, 1.1, "a")
    _tuple = out_fmt.format_value({1, 1.1, "a"}, cast=tuple)
    # sets don't preserve order, so we need to check if all the values are in the tuple, instead of checking for equality
    assert all(value in _tuple for value in (1, 1.1, "a"))


def test_cast_tuple_list_separator():
    out_fmt = ValueOutput()
    assert out_fmt.format_value("1,1.1,a", cast=tuple) == ("1", "1.1", "a")
    assert out_fmt.format_value("1;1.1;a", cast=tuple, list_sep=";") == (
        "1",
        "1.1",
        "a",
    )
    # if the value is not a string, it should just return the value as is, even if we pass a list_sep
    assert out_fmt.format_value((1, 1.1, "a"), cast=tuple, list_sep=";") == (
        1,
        1.1,
        "a",
    )


def test_cast_tuple_single_value_without_separator():
    out_fmt = ValueOutput()
    assert out_fmt.format_value("abc", cast=tuple) == ("abc",)


def test_cast_tuple_empty_value():
    out_fmt = ValueOutput()
    assert out_fmt.format_value("", cast=tuple) == ()


def test_cast_tuple_invalid_non_string_value():
    out_fmt = ValueOutput()
    with pytest.raises(ValueError, match=r".*Could not cast the value.*to tuple.*"):
        out_fmt.format_value(8080, cast=tuple)


def test_cast_tuple_value_json_style():
    """These tests won't be extensive, because we would just be testing the `json.loads` behavior.

    * There are no tuples in JSON, so we will just be testing if it can cast a JSON style list into a tuple.
    """
    out_fmt = ValueOutput()
    assert out_fmt.format_value('[1, 1.1, "a", null]', cast=tuple) == (
        1,
        1.1,
        "a",
        None,
    )

    # Common mistake: single quotes instead of double quotes in JSON style list
    with pytest.raises(ValueError, match=r".*Expecting value:*"):
        assert out_fmt.format_value("[1, 1.1, 'a']", cast=tuple)


def test_cast_set_builtin_types():
    out_fmt = ValueOutput()
    assert out_fmt.format_value({1, 1.1, "a"}, cast=set) == {1, 1.1, "a"}
    assert out_fmt.format_value((1, 1.1, "a"), cast=set) == {1, 1.1, "a"}
    assert out_fmt.format_value([1, 1.1, "a"], cast=set) == {1, 1.1, "a"}


def test_cast_set_list_separator():
    out_fmt = ValueOutput()
    assert out_fmt.format_value("1,1.1,a", cast=set) == {"1", "1.1", "a"}
    assert out_fmt.format_value("1;1.1;a", cast=set, list_sep=";") == {"1", "1.1", "a"}
    # if the value is not a string, it should just return the value as is, even if we pass a list_sep
    assert out_fmt.format_value({1, 1.1, "a"}, cast=set, list_sep=";") == {1, 1.1, "a"}


def test_cast_set_single_value_without_separator():
    out_fmt = ValueOutput()
    assert out_fmt.format_value("abc", cast=set) == {"abc"}


def test_cast_set_empty_value():
    out_fmt = ValueOutput()
    assert out_fmt.format_value("", cast=set) == set()


def test_cast_set_invalid_non_string_value():
    out_fmt = ValueOutput()
    with pytest.raises(ValueError, match=r".*Could not cast the value.*to set.*"):
        out_fmt.format_value(8080, cast=set)


def test_cast_set_value_json_style():
    """These tests won't be extensive, because we would just be testing the `json.loads` behavior."""
    out_fmt = ValueOutput()
    assert out_fmt.format_value('[1, 1.1, "a", null]', cast=set) == {1, 1.1, "a", None}

    # Common mistake: single quotes instead of double quotes in JSON style list
    with pytest.raises(ValueError, match=r".*Expecting value:*"):
        assert out_fmt.format_value("[1, 1.1, 'a']", cast=set)


def test_cast_dict_value():
    out_fmt = ValueOutput()
    assert out_fmt.format_value({"a": 1, "b": "b"}, cast=dict) == {"a": 1, "b": "b"}
    assert out_fmt.format_value('{"a": 1, "none": null}', cast=dict) == {
        "a": 1,
        "none": None,
    }
    with pytest.raises(ValueError, match=r".*Could not cast the value.*"):
        out_fmt.format_value("invalid", cast=dict)


def test_custom_cast_function():
    out_fmt = ValueOutput()

    def custom_cast(value):
        if value == "custom":
            return "casted"
        raise ValueError("Invalid value for custom cast")

    assert out_fmt.format_value("custom", cast=custom_cast) == "casted"
    with pytest.raises(ValueError, match=r".*to custom_cast.*raised ValueError.*"):
        out_fmt.format_value("invalid", cast=custom_cast)


def test_custom_cast_decimal():
    out_fmt = ValueOutput()

    from decimal import Decimal

    assert out_fmt.format_value("1.1", cast=Decimal) == Decimal("1.1")
    with pytest.raises(ValueError, match=r".*Could not cast the value.*"):
        out_fmt.format_value("invalid", cast=Decimal)


def assert_not_exposed(value, error):
    assert value not in "".join(traceback.format_exception(error))
    # not in tracebacks, but error trackers may look at these
    assert error.__context__ is None
    assert error.__cause__ is None
    assert not hasattr(error, "doc")


def _parse_port(value):
    return int(value)


@pytest.mark.parametrize("cast", [int, float, bool, dict, _parse_port])
@pytest.mark.parametrize("value", ["hunter2", "[hunter2", "{hunter2}", '["hunter2", x'])
def test_cast_errors_do_not_expose_the_value(cast, value):
    """Values may be secrets and exceptions usually end up in logs."""
    with pytest.raises(ValueError) as exc_info:
        ValueOutput().format_value(value, cast=cast)

    assert_not_exposed("hunter2", exc_info.value)


@pytest.mark.parametrize("cast", [list, tuple, set])
def test_cast_sequence_errors_do_not_expose_the_value(cast):
    value = '["hunter2", x'
    with pytest.raises(ValueError) as exc_info:
        ValueOutput().format_value(value, cast=cast)

    assert_not_exposed("hunter2", exc_info.value)


def test_cast_errors_tell_which_config_failed():
    configs = GConfigs(backend=DummyBackend)
    with pytest.raises(ValueError) as exc_info:
        configs("NON-EXISTENT-CONFIG", use_instead="CONFIG-1", cast=int)

    assert "Config key: 'CONFIG-1'" in "".join(
        traceback.format_exception(exc_info.value)
    )


def test_cast_json_style_errors_are_always_value_errors():
    out_fmt = ValueOutput()
    with pytest.raises(ValueError, match=r".*hashable.*"):
        out_fmt.format_value("[[1]]", cast=set)
    with pytest.raises(ValueError, match=r".*nested.*"):
        out_fmt.format_value("[" * 200_000, cast=list)


# STRIP TESTS
def test_strip_value_by_default():
    out_fmt = ValueOutput()
    assert out_fmt.strip is True

    # strip default: True
    assert out_fmt.format_value(" value ") == "value", (
        "Returning value should be stripped by default."
    )
    assert out_fmt.format_value("  ") == "", (
        "Returning value should be stripped by default, even if it's only blank spaces."
    )

    # override default
    assert out_fmt.format_value(" value ", strip=False) == " value ", (
        "Returning value should ALLOW blank spaces."
    )
    assert out_fmt.format_value("  ", strip=False) == "  ", (
        "Returning value should ALLOW blank spaces."
    )

    # after override default it should still be True
    assert out_fmt.strip is True, (
        "Default `strip` behavior should be True. Check if `ValueOutput` is being properly used."
    )


def test_do_not_strip_by_default():
    # no strip
    out_fmt = ValueOutput(strip=False)
    assert out_fmt.strip is False

    # strip default: False
    assert out_fmt.format_value(" value ") == " value ", (
        "Returning value should ALLOW blank spaces."
    )
    assert out_fmt.format_value("  ") == "  ", (
        "Returning value should ALLOW blank spaces."
    )


def test_strip_happens_before_cast():
    """Mounted secrets usually end with a newline, casting must still work."""
    out_fmt = ValueOutput()
    assert out_fmt.format_value("true\n", cast=bool) is True
    assert out_fmt.format_value('{"a": 1}\n', cast=dict) == {"a": 1}
    assert out_fmt.format_value(" a,b \n", cast=list) == ["a", "b"]

    received = []

    def custom_cast(value):
        received.append(value)
        return value

    out_fmt.format_value(" slug \n", cast=custom_cast)
    assert received == ["slug"]


def test_no_strip_passes_raw_value_to_cast():
    out_fmt = ValueOutput()
    with pytest.raises(ValueError, match=r".*Could not cast the value.*"):
        out_fmt.format_value("true\n", cast=bool, strip=False)
