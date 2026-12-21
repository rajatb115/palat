# SPDX-License-Identifier: MIT
"""flipsql: minimal integrity-constraint edits that flip SQL query equivalence."""
from . import atoms
from .checker import FlipChecker, UnsupportedPair, Witness
from .relax import RelaxResult, minimal_relax

__all__ = ['atoms', 'FlipChecker', 'UnsupportedPair', 'Witness', 'RelaxResult', 'minimal_relax']
