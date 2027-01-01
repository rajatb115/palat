# SPDX-License-Identifier: MIT
"""Skip the tests that execute queries on PostgreSQL or MySQL when no server is configured.

A server counts as configured when FLIP_PG_DSN / FLIP_MYSQL_SOCKET is set; a configured server
that cannot be reached makes the tests fail. Without the variable, a server at the default
location inside the repository is used if it runs."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from flipsql import validate  # noqa: E402


def _skip_without_server(backend, variable):
    enter = backend.__enter__

    def wrapped(self):
        try:
            return enter(self)
        except Exception as e:
            if variable in os.environ or 'OperationalError' not in type(e).__name__:
                raise
            pytest.skip(f'no {backend.name} server ({variable} is not set)')
    backend.__enter__ = wrapped


_skip_without_server(validate._Postgres, 'FLIP_PG_DSN')
_skip_without_server(validate._MySQL, 'FLIP_MYSQL_SOCKET')
