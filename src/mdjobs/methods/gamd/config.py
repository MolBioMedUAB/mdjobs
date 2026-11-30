"""The `gamd` method: the shared Amber blocks plus the `gamd:` block (Gaussian accelerated MD)."""

from __future__ import annotations

from mdjobs.blocks.amber.config import GamdConfig
from mdjobs.blocks.amber.job import AmberJobConfig


class GamdMethodConfig(AmberJobConfig):
    gamd: GamdConfig = GamdConfig()
