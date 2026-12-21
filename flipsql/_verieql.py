# SPDX-License-Identifier: MIT
"""Import shim for VeriEQL, whose modules are top-level (``constants``, ``environment``...)."""
import os
import sys

VERIEQL_DIR = os.environ.get(
    'VERIEQL_DIR',
    os.path.join(os.path.dirname(__file__), '..', '..', 'external', 'verieql'),
)
VERIEQL_DIR = os.path.abspath(VERIEQL_DIR)
if VERIEQL_DIR not in sys.path:
    sys.path.insert(0, VERIEQL_DIR)

import constants as vq_constants  # noqa: E402
import utils as vq_utils  # noqa: E402
import environment as vq_environment  # noqa: E402
from scope import Scope  # noqa: E402
from formulas.tables.order_by_table import FOrderByTable  # noqa: E402

Environment = vq_environment.Environment
DIALECT = vq_constants.DIALECT
Z3_CONTEXT = vq_constants.Z3_CONTEXT
And = vq_constants.And
Or = vq_constants.Or
Not = vq_constants.Not
Implies = vq_constants.Implies

from . import _patches  # noqa: E402,F401  (corrections to the query encoding, finding F13)
