"""Opens mlx-vlm for its networks only.

Its front door brings in servers, downloads and training. Its networks stand beside code for pictures
and sound that wants five more packages. We use none of that, so those packages get stand-ins:
their names can be imported and inherited from, which is all that happens to them while a network loads.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from importlib.util import find_spec
from types import ModuleType
from typing import Any

_NOT_NEEDED = {"transformers", "huggingface_hub", "requests", "mlx_audio", "mlx_lm"}


class _Name(type):
    """The kind of a class that stands for anything."""

    def __getattr__(cls, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return _name(name)


def _name(name: str) -> Any:
    def refuse(self: Any, *_: Any, **__: Any) -> None:
        raise ImportError(f"{name} belongs to a package that is not part of this engine")

    def inherit(cls: type, **_: Any) -> None:
        pass

    return _Name(name, (), {"__init__": refuse, "__init_subclass__": classmethod(inherit)})


class _Empty(ModuleType):
    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        value = _name(name)
        setattr(self, name, value)
        return value


class _StandIns(MetaPathFinder, Loader):
    def find_spec(self, fullname: str, path: Sequence[str] | None = None, target: ModuleType | None = None) -> ModuleSpec | None:
        return ModuleSpec(fullname, self, is_package=True) if fullname.partition(".")[0] in _NOT_NEEDED else None

    def create_module(self, spec: ModuleSpec) -> ModuleType:
        return _Empty(spec.name)

    def exec_module(self, module: ModuleType) -> None:
        pass


def open_networks() -> None:
    if "mlx_vlm" in sys.modules:
        return
    if (spec := find_spec("mlx_vlm")) is None:
        raise ImportError("mlx_vlm is not installed")
    sys.meta_path.insert(0, _StandIns())
    front = ModuleType("mlx_vlm")
    front.__path__, front.__version__ = list(spec.submodule_search_locations or []), "0"  # type: ignore[attr-defined]
    sys.modules["mlx_vlm"] = front
