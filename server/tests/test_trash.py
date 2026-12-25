"""Moving models to the Trash: only their own files, only after a yes, never one that is loaded."""

from __future__ import annotations

from pathlib import Path

import pytest

from hypergravity_server.localmodels import getting, words
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.getting import Asks, Getting, what_goes
from hypergravity_server.localmodels.library import Engines, Library
from test_local_models import lm, make_gguf, make_mlx


def found(path: Path, form: str = "gguf", **more: object) -> Found:
    files = [str(path)] if form == "gguf" else [str(f) for f in path.glob("*.safetensors")]
    return Found(str(path), form, **({"files": files} | more))  # type: ignore[arg-type]


def test_a_model_alone_in_its_folder_goes_with_it(tmp_path: Path) -> None:
    file = make_gguf(tmp_path / "models/maker/one/one.gguf")
    (file.parent / "README.md").write_text("about it")
    places = [tmp_path / "models"]
    assert what_goes(found(file), [], places) == [file.parent]
    folder = make_mlx(tmp_path / "models/maker/two")
    assert what_goes(found(folder, "mlx"), [], places) == [folder]
    # A folder that a person added is not a model's folder.
    alone = make_gguf(tmp_path / "models/three.gguf")
    assert what_goes(found(alone), [], places) == [alone]


def test_what_belongs_to_another_model_stays(tmp_path: Path) -> None:
    one = make_gguf(tmp_path / "maker/both/one.gguf")
    two = make_gguf(tmp_path / "maker/both/two.gguf")
    eyes = make_gguf(tmp_path / "maker/both/mmproj.gguf", "clip")
    first, second = found(one, eyes=str(eyes)), found(two, eyes=str(eyes))
    assert what_goes(first, [second], []) == [one]
    # Nobody else needs the part that sees, but something unknown is there.
    assert what_goes(first, [], []) == [one, eyes]
    two.unlink()
    assert what_goes(first, [], []) == [one.parent]
    (one.parent / "work").mkdir()
    assert what_goes(first, [], []) == [one, eyes]


def test_the_cache_of_hugging_face(tmp_path: Path) -> None:
    repo = tmp_path / "hub/models--maker--name"
    (repo / "blobs").mkdir(parents=True)
    files = []
    for name in ("a", "b"):
        blob = make_gguf(repo / f"blobs/{name * 8}")
        link = repo / f"snapshots/123/{name}.gguf"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(f"../../blobs/{blob.name}")
        files.append(link)
    first, second = map(found, files)
    assert what_goes(first, [second], []) == [files[0], (repo / "blobs/aaaaaaaa").resolve()]
    assert what_goes(first, [], []) == [repo]


async def test_a_person_is_asked_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = make_gguf(lm(tmp_path) / "maker/one/one.gguf", "qwen3")
    make_gguf(tmp_path / "settings/models/maker/two/two.gguf", "qwen3")
    library = Library(tmp_path / "settings", home=tmp_path / "home", env={}, use_spotlight=False)
    library.look()

    async def look() -> None:
        library.look()

    gone: list[Path] = []

    def trash(path: Path) -> bool:
        gone.append(path)
        return bool(path.rename(tmp_path / path.name))

    monkeypatch.setattr(getting, "move_to_trash", trash)
    here = Getting(library, Engines(), look)
    one, two = library.get("one"), library.get("two")
    assert one and two
    with pytest.raises(Asks, match="LM Studio also uses it") as asked:
        await here.trash(one, confirmed=False)
    assert asked.value.apps == ["LM Studio"] and not gone
    with pytest.raises(Asks, match="Move Two to the Trash"):
        await here.trash(two, confirmed=False)
    await here.trash(one, confirmed=True)
    assert gone == [file.parent] and library.get("one") is None and library.get("two")
    monkeypatch.setattr(getting, "move_to_trash", lambda path: False)
    with pytest.raises(OSError, match=words.TRASH_FAILED):
        await here.trash(two, confirmed=True)
    two.found.owners = ["Ollama"]
    with pytest.raises(PermissionError, match="belongs to Ollama"):
        await here.trash(two, confirmed=True)


def test_a_folder_with_files_of_the_person_stays(tmp_path: Path) -> None:
    folder = tmp_path / "Papers"
    model = make_gguf(folder / "one.gguf", "qwen3")
    one = Found(path=str(model), form="gguf", files=[str(model)])
    (folder / "README.md").write_text("About this model", "utf-8")
    assert what_goes(one, [], []) == [folder]
    (folder / "taxes.pdf").write_bytes(b"%PDF")
    assert what_goes(one, [], []) == [model]


def test_an_mlx_model_goes_without_what_else_is_in_its_folder(tmp_path: Path) -> None:
    models = []
    for name in ("maker/one", "maker/one-assistant"):
        folder = tmp_path / name
        folder.mkdir(parents=True)
        for file in ("model.safetensors", "config.json", "packed_quant_config.json"):
            (folder / file).write_text("{}", "utf-8")
        models.append(Found(path=str(folder), form="mlx", files=[str(folder / "model.safetensors")]))
    one, helper = models
    folder = Path(one.path)
    own = {folder / "model.safetensors", folder / "config.json"}
    # Both folders, although they lie beside each other.
    assert what_goes(one, [], [], helper) == [folder, Path(helper.path)]
    assert set(what_goes(one, [], [folder])) == own
    (folder / "notes.txt").write_text("mine", "utf-8")
    assert set(what_goes(one, [], [])) == own
