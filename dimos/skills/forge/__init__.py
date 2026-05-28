# Copyright 2025-2026 Dimensional Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Forge-authored skills container.

Forge writes mixin classes into sibling files in this package (one mixin per
file, each holding one or more ``@skill`` methods) and edits this module to
include them in ``ForgeSkills``'s bases.

Standalone Module classes that don't fit the mixin pattern (e.g. need their
own ``start``/``stop`` state) live under ``modules/`` and are registered in
``registry.py``.

The blueprint shim at
``dimos/robot/unitree/go2/blueprints/agentic/unitree_go2_agentic_forge.py``
imports ``FORGE_MODULES`` from ``registry.py`` and starts each as its own
worker — that shim is written once and never edited by forge.
"""

from dimos.core.core import rpc
from dimos.core.module import Module

# Forge adds mixin imports below this line, then adds the mixin to the
# ForgeSkills class bases.
# ---- MIXINS ----


class ForgeSkills(Module):
    @rpc
    def start(self) -> None:
        super().start()

    @rpc
    def stop(self) -> None:
        super().stop()


__all__ = ["ForgeSkills"]
