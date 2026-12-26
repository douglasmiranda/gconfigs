"""
gConfigs - Config and Secret parser for Python applications.

Nothing shows better than some snippets:

    ```python
    import gconfigs

    envs = gconfigs.envs()
    HOME = envs('HOME')
    DEBUG = envs('DEBUG', default=False, cast=bool)
    DATABASE_USER = envs('DATABASE_USER')
    secrets = gconfigs.local_file()
    DATABASE_PASS = secrets('/run/secrets/DATABASE_PASS')

    >>> import gconfigs
    >>> envs = gconfigs.envs()
    >>> HOME = envs('HOME')
    >>> HOME
    '/root'
    >>> for env in envs:
    ...     print(env)
    ...     print(env.key)
    ...     print(env.value)
    ...
    EnvironmentVariable(key='ENV_TEST', value='env-test-1')
    ENV_TEST
    env-test-1
    ...

    >>> 'ENV_TEST' in envs
    True

    >>> envs.json()
    '{"ENV_TEST": "env-test-1", "HOME": "/root", ...}'
    ```
"""

from importlib.metadata import PackageNotFoundError, version

from .api import (
    dotenvs,
    envs,
    ini_file,
    local_file,
    local_files,
    toml_file,
)
from .backends import Backend
from .gconfigs import CastError, GConfigs, ValueOutput

__all__ = [
    "Backend",
    "CastError",
    "GConfigs",
    "ValueOutput",
    "dotenvs",
    "envs",
    "ini_file",
    "local_file",
    "local_files",
    "toml_file",
]

try:
    __version__ = version("gconfigs")
except PackageNotFoundError:
    # The package was copied into a project instead of being installed.
    __version__ = "0+unknown"
