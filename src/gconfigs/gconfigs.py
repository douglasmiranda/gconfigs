import json
from collections import namedtuple
from collections.abc import Callable, Iterable, Iterator
from datetime import date, time
from typing import TYPE_CHECKING, Any, Protocol, TypeVar, overload

from .backends import Backend, StrPath

T = TypeVar("T")
BoolValues = Iterable[tuple[Any, Any]]


class NoValue:
    def __repr__(self) -> str:  # pragma: no cover
        return f"<{self.__class__.__name__}>"


NOTSET = NoValue()


class CastError(ValueError):
    """The value of a config could not be converted to the requested type.

    The message never contains the value, because it may be a secret.

    Raise it in your own cast functions to explain what is wrong:

        ```python
        def port(value):
            if not value.isdecimal() or not 0 < int(value) < 65536:
                raise CastError("must be between 1 and 65535")
            return int(value)

        # CastError: Could not cast 'PORT' to port: must be between 1 and 65535
        envs("PORT", cast=port)
        ```

    The message of any other exception raised by a cast function is not shown,
    since it usually contains the value.
    """

    def __init__(
        self, detail: str = "", *, key: str | None = None, target: str | None = None
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.key = key
        self.target = target

    def __str__(self) -> str:
        message = "Could not cast "
        message += "the value" if self.key is None else f"'{self.key}'"
        if self.target:
            message += f" to {self.target}"
        if self.detail:
            message += f": {self.detail}"
        return message


class OutputFormatter(Protocol):
    """What `GConfigs` needs from `output_fmt`. `ValueOutput` is the default one."""

    def format_value(
        self,
        value: Any,
        strip: bool | None,
        cast: Callable[[Any], Any] | None,
        list_sep: str | None,
        bool_values: BoolValues | None,
        /,
    ) -> Any: ...


class GConfigs:
    # Any, so methods of your own backend are accessible in type checkers.
    backend: Any

    def __init__(
        self,
        backend: type[Backend] | Backend,
        output_fmt: OutputFormatter | None = None,
        object_type_name: str = "KeyValue",
    ) -> None:
        """
        Args:
            backend: Backend / parser of configs. A simple class implementing `get` and `keys` methods.
                `gconfigs.backends` for more information.
            object_type_name (str): Simply a nice name for our key value named tuple.
            output_fmt (ValueOutput): Formats and casts the values. Defaults to `ValueOutput()`.
        """
        if not (hasattr(backend, "get") and hasattr(backend, "keys")):
            raise AttributeError(
                "'backend' class must have at least the methods 'get' and 'keys'."
            )

        self.backend = backend() if isinstance(backend, type) else backend
        self.output_fmt: OutputFormatter = (
            ValueOutput() if output_fmt is None else output_fmt
        )
        self.object_type_name = object_type_name

    @overload
    def get(
        self,
        key: StrPath,
        *,
        default: Any = ...,
        use_instead: StrPath | NoValue | None = ...,
        strip: bool | None = ...,
        cast: None = ...,
        list_sep: str | None = ...,
        bool_values: BoolValues | None = ...,
        **backend_kwargs: Any,
    ) -> Any: ...

    @overload
    def get(  # type: ignore[overload-overlap, unused-ignore]
        self,
        key: StrPath,
        *,
        default: None,
        use_instead: StrPath | NoValue | None = ...,
        strip: bool | None = ...,
        cast: type[T] | Callable[[Any], T],
        list_sep: str | None = ...,
        bool_values: BoolValues | None = ...,
        **backend_kwargs: Any,
    ) -> T | None: ...

    @overload
    def get(
        self,
        key: StrPath,
        *,
        default: object = ...,
        use_instead: StrPath | NoValue | None = ...,
        strip: bool | None = ...,
        cast: type[T] | Callable[[Any], T],
        list_sep: str | None = ...,
        bool_values: BoolValues | None = ...,
        **backend_kwargs: Any,
    ) -> T: ...

    def get(
        self,
        key: StrPath,
        *,
        default: Any = NOTSET,
        use_instead: StrPath | NoValue | None = NOTSET,
        strip: bool | None = None,
        cast: Callable[[Any], Any] | None = None,
        list_sep: str | None = None,
        bool_values: BoolValues | None = None,
        **backend_kwargs: Any,
    ) -> Any:
        """Return value for given key.
        Args:
            key (str): Key (Name) of config. For `local_file` it can also be a `Path`.
            default (NOTSET|Any): If the config doesn't exist, return this instead. Any other
                problem, like not having permission to read a file, still raises an exception.
            use_instead (str): If `key` doesn't exist use the alternative key `use_instead`.
            strip (bool): Control the stripping of return value. Override the default
                `ValueOutput.strip` behavior with `True` or `False`. Will strip if is a string value.
            cast (type): If provided, will try to cast the value to the given type.
                For example, `int`, `float`, `bool` and so on. It can also be your own function.
            list_sep (str): Separator for list values when casting from string. Override the default `ValueOutput.list_sep`.
            bool_values (tuple): Tuple of tuples with true and false values for boolean casting.
                Override the default `ValueOutput.bool_values`. For example, (("true", "false"),) means that if the value
                is "true" (case insensitive) it will be casted to True.
            backend_kwargs: Any other keyword argument is passed to the `get` method of the backend.

        Returns:
            Parsed value or default. Or raises exceptions you implement in your backend.
        """
        value, error = self._get_raw(key, backend_kwargs)

        if error is not None and not (
            use_instead is None or isinstance(use_instead, NoValue)
        ):
            missing_key, key = key, use_instead
            value, error = self._get_raw(key, backend_kwargs)
            if error is not None:
                error.add_note(f"It was used instead of '{missing_key}', also missing.")

        if error is not None:
            if default is NOTSET:
                raise error

            # `None` means "not configured", so it's returned without casting.
            if default is None:
                return None

            value = default

        try:
            return self.output_fmt.format_value(
                value, strip, cast, list_sep, bool_values
            )
        except CastError as e:
            # Already set if the cast function reads another config
            if e.key is None:
                e.key = str(key)
            raise

    def _get_raw(
        self, key: StrPath, backend_kwargs: dict[str, Any]
    ) -> tuple[Any, Exception | None]:
        try:
            return self.backend.get(key, **backend_kwargs), None
        # Only these mean that the config doesn't exist. Hiding anything else could
        # replace a secret we failed to read with an insecure default value.
        except (KeyError, FileNotFoundError) as e:
            return None, e

    def json(self) -> str:
        """Returns json parsed data of all available data."""

        def set_default(obj: Any) -> Any:
            if isinstance(obj, set):
                return list(obj)
            # TOML has native dates
            if isinstance(obj, (date, time)):
                return obj.isoformat()
            raise TypeError(
                f"Values of type {type(obj).__name__} can't be used in JSON."
            )

        return json.dumps(
            {item.key: item.value for item in self.iterator()}, default=set_default
        )

    def iterator(self) -> Iterator[Any]:
        kv = namedtuple(self.object_type_name, ["key", "value"])  # type: ignore[misc]
        for key in self.backend.keys():
            yield kv._make((key, self.get(key)))

    if TYPE_CHECKING:
        # Same signature, without repeating all of it.
        __call__ = get
    else:

        def __call__(self, key, **kwargs):
            return self.get(key, **kwargs)

    def __iter__(self) -> Iterator[Any]:
        return self.iterator()

    def __contains__(self, key: StrPath) -> bool:
        if hasattr(self.backend, "__contains__"):
            return key in self.backend
        return key in self.backend.keys()

    def __len__(self) -> int:
        # Backends may return any iterable from `keys()`, including generators.
        return sum(1 for _ in self.backend.keys())

    def __repr__(self) -> str:  # pragma: no cover
        return f"<GConfigs backend={self.backend.__class__.__name__}>"


BOOL_VALUES = (
    ("true", "false"),
    ("1", "0"),
    ("yes", "no"),
    ("y", "n"),
    ("on", "off"),
)


def _cast_name(cast: Any) -> str:
    return str(getattr(cast, "__name__", type(cast).__name__))


def _is_empty(value: Any) -> bool:
    """E.g. `PORT=`, which is also what Docker Compose does with an unset `${PORT}`."""
    return isinstance(value, str) and not value.strip()


def _load_json(value: str) -> Any:
    """`json.loads` with errors that don't carry the value (`JSONDecodeError.doc`)."""
    try:
        return json.loads(value)
    except json.JSONDecodeError as e:
        error = f"{e.msg}: line {e.lineno} column {e.colno}"
    except RecursionError:
        error = "too many nested levels"

    raise CastError(error)


class ValueOutput:
    def __init__(
        self,
        strip: bool = True,
        list_sep: str = ",",
        bool_values: BoolValues = BOOL_VALUES,
    ) -> None:
        """This class is responsible for formatting the output of the configs.
        It is used in `GConfigs` to format the output of the configs.

        Args:
            strip (bool): Control the stripping of return value. Will strip if is a string value.
            list_sep (str): Separator for list values when casting from string.
            bool_values (tuple): Tuple of tuples with true and false values for boolean casting.

        About `BOOL_VALUES`:
        This is a tuple of tuples, where each inner tuple has the true and false values for that type.
        For example, ("true", "false") means that if the value is "true" (case insensitive) it will be casted to True,
        and if it's "false" it will be casted to False.

        The built-in types `True` and `False` do not need to be in `BOOL_VALUES` because they are already
        recognized as boolean values.
        """
        self.strip = strip
        self.list_sep = list_sep
        self.bool_values = bool_values

    def format_value(
        self,
        value: Any,
        strip: bool | None = None,
        cast: Callable[[Any], Any] | None = None,
        list_sep: str | None = None,
        bool_values: BoolValues | None = None,
    ) -> Any:
        strip = self.strip if strip is None else strip
        list_sep = self.list_sep if list_sep is None else list_sep
        bool_values = self.bool_values if bool_values is None else bool_values

        if strip and isinstance(value, str):
            value = value.strip()

        if cast is not None:
            value = self._try_cast(value, cast, list_sep, bool_values)

        return value

    def _try_cast(
        self,
        value: Any,
        cast: Callable[[Any], Any],
        list_sep: str,
        bool_values: BoolValues,
    ) -> Any:
        if not callable(cast):
            raise TypeError(
                f"'cast' must be a type or a function, not {type(cast).__name__}."
            )

        try:
            if cast is bool:
                return self._cast_bool(value, bool_values=bool_values)
            if cast is list:
                return self._cast_list(value, list_sep=list_sep)
            if cast is tuple:
                return self._cast_tuple(value, list_sep=list_sep)
            if cast is set:
                return self._cast_set(value, list_sep=list_sep)
            if cast is dict:
                return self._cast_dict(value)
            if cast is int or cast is float:
                return self._cast_number(value, cast)

            # some backends may return the value in the correct type already
            if isinstance(cast, type) and isinstance(value, cast):
                return value

            return cast(value)
        except CastError as e:
            error = e
        except Exception as e:  # noqa: BLE001
            # The original message is left out because it usually contains the value
            # (e.g. `int("secret")`).
            error = CastError(
                "the value is empty"
                if _is_empty(value)
                else f"it raised {type(e).__name__}"
            )

        if error.target is None:
            error.target = _cast_name(cast)
        # For the same reason, remove the exception that was being handled when this
        # one was raised. It's also why this is outside of the `except` blocks.
        error.__cause__ = error.__context__ = None
        raise error

    def _cast_number(self, value: Any, cast: Callable[[Any], Any]) -> Any:
        # Python accepts both, but in a config they are more likely a mistake.
        if isinstance(value, bool):
            raise CastError("the value is a boolean")
        if cast is int and isinstance(value, float) and not value.is_integer():
            raise CastError("the value is not a whole number")

        return cast(value)

    def _cast_bool(self, value: Any, bool_values: BoolValues) -> bool:
        if isinstance(value, bool):
            return value

        pairs = [(str(t).lower(), str(f).lower()) for t, f in bool_values]
        if isinstance(value, str):
            val = value.lower()
            for true_val, false_val in pairs:
                if val == true_val:
                    return True
                if val == false_val:
                    return False

        expected = f"expected one of {', '.join('/'.join(p) for p in pairs)}"
        if _is_empty(value):
            raise CastError(f"the value is empty, {expected}")
        raise CastError(expected)

    def _split_sequence(self, value: Any, list_sep: str) -> list[Any]:
        if isinstance(value, (list, tuple, set)):
            return list(value)

        if not isinstance(value, str):
            raise CastError(f"the value is of type {type(value).__name__}")

        # Anything starting with "[" must be valid JSON, so typos raise instead
        # of silently becoming a single-item collection.
        if value.startswith("["):
            return list(_load_json(value))

        # Empty items are dropped, a trailing separator would add an empty string
        # to things like a list of allowed hosts.
        return [item.strip() for item in value.split(list_sep) if item.strip()]

    def _cast_list(self, value: Any, list_sep: str) -> list[Any]:
        return self._split_sequence(value, list_sep)

    def _cast_tuple(self, value: Any, list_sep: str) -> tuple[Any, ...]:
        return tuple(self._split_sequence(value, list_sep))

    def _cast_set(self, value: Any, list_sep: str) -> set[Any]:
        items = self._split_sequence(value, list_sep)
        try:
            return set(items)
        except TypeError:
            raise CastError("all items must be hashable")  # noqa: B904

    def _cast_dict(self, value: Any) -> dict[Any, Any]:
        if isinstance(value, dict):
            return value
        if not isinstance(value, str) or not value.startswith("{"):
            raise CastError(
                "the value is empty, expected a JSON object"
                if _is_empty(value)
                else "expected a JSON object"
            )

        return dict(_load_json(value))
