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

"""Registry of forge-authored Module classes for the forge blueprint.

Forge edits this file when it creates a brand-new ``Module`` subclass under
``dimos/skills/forge/modules/``. The blueprint shim imports ``FORGE_MODULES``
and spawns each entry in its own forkserver worker.
"""

from dimos.core.module import Module
from dimos.skills.forge import ForgeSkills

# Forge appends new Module classes (created under modules/) to this list.
FORGE_MODULES: list[type[Module]] = [ForgeSkills]

__all__ = ["FORGE_MODULES"]
