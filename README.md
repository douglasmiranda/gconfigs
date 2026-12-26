# gConfigs

Configuration helper for Python applications.

gConfigs provides a unified API to read configuration values from different sources:

- Environment variables
- Dotenv files
- INI files
- TOML files
- Local mounted files in a directory
- Individual local files

Why another config library?
> I made it for myself. That's it.

## Installation

Python 3.11+

```bash
pip install gconfigs
```

or with uv:

```bash
uv add gconfigs
```

Or even better. It's small enough, avoid the dependency entirely, and copy [gconfigs/](src/gconfigs/) into your project.

Extra effort to convince you to avoid dependencies: maybe all you need is just [os.environ](https://docs.python.org/3/library/os.html#os.environ).

## Quick Start

```python
import gconfigs

# 1) Environment variables
envs = gconfigs.envs()
debug = envs("DEBUG", default=False, cast=bool)
home = envs("HOME", default="/")

# 2) Mounted directory (for configs or secrets)
configs = gconfigs.local_files("/run/configs")
language_code = configs("LANGUAGE_CODE", default="en-us")

# 3) Single local file
secrets = gconfigs.local_file()
db_password = secrets("/run/secrets/DB_PASSWORD")

# 4) Dotenv file
dotenvs = gconfigs.dotenvs(".env")
project_name = dotenvs("PROJECT_NAME", default="my-app")

# 5) INI file
ini = gconfigs.ini_file("./config/settings.ini")
app_name = ini("app.name", default="my-app")

# 6) TOML file
toml = gconfigs.toml_file("./config/settings.toml")
db_port = toml("database.port", cast=int)
```

## API Overview

The package exposes six factory functions:

- gconfigs.envs() -> reads from process environment variables
- gconfigs.dotenvs(filepath=".env") -> reads from dotenv files
- gconfigs.ini_file(filepath=".ini") -> reads from INI files using section.option keys
- gconfigs.toml_file(filepath=".toml") -> reads from TOML files using dotted keys
- gconfigs.local_files(path="/run/configs", pattern="*") -> reads from files in a directory
- gconfigs.local_file() -> reads from a single file path provided at call time

Each factory returns a GConfigs instance, and all of them accept:

- output_fmt: a [ValueOutput](#output-formatting-with-valueoutput) to change the default formatting
- encoding (dotenvs, ini_file, local_files and local_file): files are read as
  UTF-8, with or without BOM, unless you say otherwise. TOML is always UTF-8.

Main call signature:

```python
GConfigs.get(key, *, default=NOTSET, use_instead=NOTSET, strip=None, cast=None, list_sep=None, bool_values=None, **backend_kwargs)
```

Misspelled options are not ignored: `envs("DEBUG", csat=bool)` raises `TypeError`.

The package is typed: `envs("PORT", cast=int)` is an `int` for your type checker,
and `envs("PORT", cast=int, default=None)` is an `int | None`.

## Usage

### Environment Variables

```python
import gconfigs

envs = gconfigs.envs()

home = envs("HOME")
workers = envs("WORKERS", default="2", cast=int)
debug = envs("DEBUG", default=False, cast=bool)
```

### Dotenv Files

```python
import gconfigs

dotenvs = gconfigs.dotenvs("./config/.env")
dsn = dotenvs("DATABASE_DSN")

# load another dotenv file with a different GConfigs instance
other = gconfigs.dotenvs("./config/another.env")
```

Dotenv parser behavior:

- Ignores lines starting with #, ;, and [section]
- Ignores lines without =
- Splits at the first = so values can contain =
- Strips key whitespace
- Accepts an optional `export ` prefix before the key (`export KEY=value`)
- Preserves the whitespace of values without quotes (except trailing newline characters)
- Values may be surrounded by single or double quotes (`KEY="value"` or `KEY='value'` -> `value`)
  - They can have multiple lines, e.g. a private key
  - The next quote of the same type closes the value. If the value contains
    quotes, surround it with the other type: `KEY='{"a": 1}'`
  - Only a comment is allowed after the closing quote (`KEY="value" # comment`)
  - A missing closing quote raises ValueError
- No escape sequences or variable expansion
- In values without quotes `#` is part of the value (`KEY=a#b`), but ` #` raises
  ValueError because it's ambiguous, other tools read it as a comment. Use quotes:
  `KEY="value" # comment` or `KEY="value # with hash"`
- Last duplicated key wins

### INI Files

```python
import gconfigs

ini = gconfigs.ini_file("./config/settings.ini")

app_name = ini("app.name")
db_host = ini("database.host")
db_port = ini("database.port", cast=int)
```

INI parser behavior:

- Keys use section.option format
- Option names are case insensitive, section names are not
- Section and option names may contain dots (e.g. `[app.db]` -> `app.db.host`)
- Values are read as strings by default
- Values are read literally, without interpolation (`%` and `%(name)s` are kept as is)
- Use cast to convert values
- Missing section/option raises KeyError

### TOML Files

```python
import gconfigs

toml = gconfigs.toml_file("./config/settings.toml")

app_name = toml("name")
db_host = toml("database.host")
db_port = toml("database.port", cast=int)
pool_size = toml("database.pool.size", cast=int)
```

TOML parser behavior:

- Keys use dotted access for nested tables
- Quoted keys containing dots also work (`[servers."alpha.example.com"]` -> `servers.alpha.example.com.ip`)
- Values preserve native TOML types (e.g. int, bool, list)
- Missing nested keys raise KeyError

### Local Mounted Files (Directory)

```python
import gconfigs

configs = gconfigs.local_files("/run/configs")
secrets = gconfigs.local_files("/run/secrets")

api_url = configs("API_URL")
api_key = secrets("API_KEY")
```

How it works:

- Relative file path is the config key
- File content is the config value
- Optional pattern argument filters which files are considered, both when listing and when reading a key
- Keys are file names directly inside the configured base path
- Reads are restricted to the configured base path (path traversal like `../secret` and symlinks to outside are blocked)
- Recursive access is intentionally not supported (nested paths like `nested/key.txt` are rejected)

```python
only_app = gconfigs.local_files("/run/configs", pattern="APP_*")
```

\* Uses fnmatch for pattern matching. [fnmatch docs](https://docs.python.org/3/library/fnmatch.html)

### Single Local File

```python
import gconfigs

secrets = gconfigs.local_file()
token = secrets("/run/secrets/SERVICE_TOKEN")
```

The key is a path and any readable file is accepted, so don't build it from
untrusted input. Use `local_files` when reads must stay inside a directory.

## Common Patterns

### Default Value

```python
port = envs("PORT", default="8000")
```

The default is used only when the config doesn't exist. Any other problem still
raises an exception, so a secret that exists but can't be read (permissions,
encoding, a failure in your backend) is never silently replaced:

```python
# PermissionError if the file exists but this user can't read it
password = secrets("DB_PASSWORD", default="dev-only")
```

The same is true for `use_instead`.

Defaults go through `strip` and `cast` like any other value, so
`envs("PORT", default="8000", cast=int)` returns `8000`. The exception is
`default=None`, which is returned as is, so optional settings work with any cast:

```python
sentry_dsn = envs("SENTRY_DSN", default=None)
timeout = envs("TIMEOUT", default=None, cast=int)  # None when TIMEOUT isn't set
```

### Fallback Key with use_instead

```python
host = envs("SERVICE_HOST", use_instead="HOST", default="127.0.0.1")
```

### Strip Control

By default, returned string values are stripped.

Stripping happens before casting, so values with surrounding whitespace or a
trailing newline (common in mounted secret files) can still be cast. With
`strip=False` the raw value is passed to the cast as is.

```python
value = envs("MY_KEY")  # strip=True by default
raw_value = envs("MY_KEY", strip=False)
debug = secrets("DEBUG", cast=bool)  # file content "true\n" -> True
```

### Django

```python
# settings.py
from pathlib import Path

import gconfigs

BASE_DIR = Path(__file__).resolve().parent.parent

envs = gconfigs.envs()

SECRET_KEY = envs("SECRET_KEY")
DEBUG = envs("DEBUG", default=False, cast=bool)
ALLOWED_HOSTS = envs("ALLOWED_HOSTS", default=[], cast=list)
SECURE_PROXY_SSL_HEADER = envs("SECURE_PROXY_SSL_HEADER", default=None, cast=tuple)
STATIC_ROOT = envs("STATIC_ROOT", default=BASE_DIR / "static", cast=Path)
```

- Settings without a default are required, Django doesn't start without them.
- To read a dotenv file use `gconfigs.dotenvs(BASE_DIR / ".env")`. A relative path
  like `".env"` depends on the directory where the process was started.
- For Docker secrets use `gconfigs.local_files("/run/secrets")`.

## Type Casting

Use cast in GConfigs.get (or by calling the instance directly) to convert values.

### Boolean

- Accepts native bool values
- Accepts case-insensitive string pairs from bool_values
- Default bool_values pairs:
  - ("true", "false")
  - ("1", "0")
  - ("yes", "no")
  - ("y", "n")
  - ("on", "off")

```python
debug = envs("DEBUG", default=False, cast=bool)
feature_enabled = envs(
    "FEATURE_X",
    cast=bool,
    bool_values=(("enabled", "disabled"),),
)
```

### int and float

- A boolean, e.g. `workers = true` in a TOML file, raises CastError
- Casting to int a number like 1.9 raises CastError instead of dropping the fractional part

### list, tuple, and set

- Accepts native iterable values for conversion between list/tuple/set
- Accepts JSON-style list strings like "[1, 2, 3]"
- Accepts separator-delimited strings using list_sep
- A string without the separator becomes a single-item collection (e.g. "domain.com" -> ["domain.com"])
- Empty items are dropped ("a.com, ,b.com," -> ["a.com", "b.com"]). Use the JSON style if you need them: '["a", ""]'
- An empty or whitespace-only string becomes an empty collection
- Strings starting with "[" must be valid JSON, otherwise a CastError is raised

```python
hosts = envs("ALLOWED_HOSTS", cast=list)
hosts_csv = envs("ALLOWED_HOSTS_CSV", cast=list, list_sep=",")
hosts_pipe = envs("ALLOWED_HOSTS_PIPE", cast=list, list_sep="|")

coords = envs("COORDS", cast=tuple)
labels = envs("LABELS", cast=set)
```

### dict

- Accepts native dict values
- Accepts JSON-style object strings like "{\"workers\": 2}"

```python
options = envs("APP_OPTIONS", cast=dict)
```

### Custom cast function or type

```python
from decimal import Decimal

price = envs("PRICE", cast=Decimal)


def normalize_slug(value):
    return str(value).strip().lower().replace(" ", "-")


slug = envs("PROJECT_NAME", cast=normalize_slug)
```

Raise `CastError` to explain what is wrong with a value:

```python
from gconfigs import CastError


def port(value):
    if not value.isdecimal() or not 0 < int(value) < 65536:
        raise CastError("must be between 1 and 65535")
    return int(value)


# CastError: Could not cast 'PORT' to port: must be between 1 and 65535
envs("PORT", cast=port)
```

The message of any other exception is not shown, because it usually contains the
value and it may be a secret: `Could not cast 'PORT' to port: it raised ValueError`.

## Output Formatting with ValueOutput

GConfigs delegates output conversion and strip behavior to ValueOutput.

Default behavior:

- strip=True
- list_sep=","
- bool_values as described in the casting section

Use output_fmt to change the defaults:

```python
import gconfigs
from gconfigs import ValueOutput

envs = gconfigs.envs(output_fmt=ValueOutput(list_sep="|"))
```

It also works with your own backend:

```python
from gconfigs import GConfigs, ValueOutput


class DictBackend:
    def __init__(self):
        self.data = {"DEBUG": "enabled", "HOSTS": "a|b|c"}

    def keys(self):
        return self.data.keys()

    def get(self, key):
        if key not in self.data:
            raise KeyError(f"{key} not set")
        return self.data[key]


output_fmt = ValueOutput(list_sep="|", bool_values=(("enabled", "disabled"),))
configs = GConfigs(backend=DictBackend, output_fmt=output_fmt)

debug = configs("DEBUG", cast=bool)
hosts = configs("HOSTS", cast=list)
```

## Iteration and Utilities

`GConfigs` implements container and iterator protocols.

```python
import gconfigs

envs = gconfigs.envs()

if "HOME" in envs:
    print("HOME exists")

print(len(envs))

for item in envs:
    print(item.key, item.value)

print(envs.json())
```

Notes:

- Iteration yields namedtuples with key and value fields
- Each iteration is independent, so nested loops over the same instance work
- `key in configs` agrees with reading the key, including TOML tables and paths in local_file

## Error Behavior

Typical exceptions you may see:

- KeyError for missing environment variables, or missing keys in dotenv, INI and TOML files
- FileNotFoundError for missing paths/files in file backends
- PermissionError for files that can't be read, and for symlinks to outside of a local_files directory
- CastError (a ValueError) for invalid cast values. The message tells the key and
  the type, but never the value, because it may be a secret
- ValueError for files with invalid syntax or encoding

Use default=... to avoid the exceptions about missing keys and files. The other
ones are never hidden.

## Custom Backend

You can plug your own backend into `GConfigs`.

Required backend methods:

- get(key: str): returns the value. When the config doesn't exist it must raise
  KeyError or FileNotFoundError, which is what makes `default` and `use_instead`
  work. Any other exception is a failure and always reaches the user
- keys(): returns an iterable with the available keys, or an empty one if that's not possible

Optional: implement `__contains__` if `key in configs` can't be answered by
looking for the key in `keys()`.

`get` may have its own keyword arguments, `GConfigs` passes to it the ones it
doesn't know: `configs("NAME", region="sa-east-1")` calls
`backend.get("NAME", region="sa-east-1")`.

There's nothing to inherit from. `gconfigs.Backend` is a `Protocol`, in case you
want a type checker to verify your class.

Example:

```python
from gconfigs import GConfigs


class DictBackend:
    def __init__(self):
        self.data = {"NAME": "my-app", "DEBUG": "false"}

    def additional_method(self):
        return "This is an additional method in the backend class."

    def keys(self):
        return self.data.keys()

    def get(self, key):
        if key not in self.data:
            raise KeyError(f"{key} not set")
        return self.data[key]


configs = GConfigs(backend=DictBackend)
name = configs("NAME")
debug = configs("DEBUG", cast=bool)

# You can access the backend instance directly from GConfigs instance
assert configs.backend.additional_method
```

## License

MIT. See [LICENSE-MIT](LICENSE-MIT).
