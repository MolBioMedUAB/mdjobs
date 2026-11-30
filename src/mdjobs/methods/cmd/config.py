"""The `cmd` method uses the shared Amber blocks only: system, md, sanity, gate. The 08_Long block arrives with M7."""

from __future__ import annotations

from mdjobs.blocks.amber.job import AmberJobConfig


class CmdConfig(AmberJobConfig):
    pass
