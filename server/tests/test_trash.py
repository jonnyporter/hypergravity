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


def put(repo: Path, version: str, name: str, content: str) -> Path:
    """A file as the tools of Hugging Face keep it."""
    blob, link = repo / f"blobs/{content}", repo / f"snapshots/{version}/{name}"
    if not blob.exists():
        make_gguf(blob)
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(f"../../blobs/{content}")
    return link


def test_the_cache_of_hugging_face(tmp_path: Path) -> None:
    repo = tmp_path / "hub/models--maker--name"
    first, second = put(repo, "123", "a.gguf", "aaaa"), put(repo, "123", "b.gguf", "bbbb")
    put(repo, "123", "README.md", "cccc")
    for others in ([found(second)], []):
        assert what_goes(found(first), others, []) == [first, (repo / "blobs/aaaa").resolve()]
    second.unlink()
    assert what_goes(found(first), [], []) == [repo]
    # Another version has the same description, and a model that nobody has asked about.
    put(repo, "456", "README.md", "cccc")
    put(repo, "456", "a.gguf", "dddd")
    assert what_goes(found(first), [], []) == [first.parent, (repo / "blobs/aaaa").resolve()]


def test_the_cache_of_hugging_face_with_mlx_models(tmp_path: Path) -> None:
    repo = tmp_path / "hub/models--maker--name"
    for version, weights in (("123", "aaaa"), ("456", "bbbb")):
        put(repo, version, "config.json", "cccc")
        put(repo, version, "model.safetensors", weights)
    folder = repo / "snapshots/123"
    assert what_goes(found(folder, "mlx"), [], []) == [folder, (repo / "blobs/aaaa").resolve()]
    (repo / "notes.txt").write_text("mine")
    for file in (repo / "snapshots/456").iterdir():
        file.unlink()
    blobs = sorted((repo / "blobs").resolve() / name for name in ("aaaa", "cccc"))
    assert what_goes(found(folder, "mlx"), [], []) == [folder, *blobs]


def test_a_link_goes_itself_and_not_what_it_leads_to(tmp_path: Path) -> None:
    models, elsewhere = tmp_path / "models", make_gguf(tmp_path / "backup/one.gguf")
    models.mkdir()
    (models / "one.gguf").symlink_to(elsewhere)
    assert what_goes(found(models / "one.gguf"), [], [models]) == [models / "one.gguf"]
    # A part of a large model that is a link to something else.
    secret, folder = tmp_path / "secret.txt", models / "maker/two"
    secret.write_text("private")
    parts = [make_gguf(folder / "two-00001-of-00002.gguf"), folder / "two-00002-of-00002.gguf"]
    parts[1].symlink_to(secret)
    (folder / "work").mkdir()
    two = Found(str(parts[0]), "gguf", files=[str(p) for p in parts])
    assert what_goes(two, [], [models]) == parts
    # Also when the drive with the file is away.
    elsewhere.unlink()
    assert what_goes(found(models / "one.gguf"), [], [models]) == [models / "one.gguf"]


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
    with pytest.raises(Asks, match="LM Studio will lose this model too") as asked:
        await here.trash(one, confirmed=False)
    assert asked.value.apps == ["LM Studio"] and not gone
    with pytest.raises(Asks, match="Move Two to the Trash"):
        await here.trash(two, confirmed=False)
    before = file.read_bytes()
    await here.trash(one, confirmed=True)
    assert gone == [file.parent] and library.get("one") is None and library.get("two")
    (tmp_path / file.parent.name).rename(file.parent)
    await look()
    assert library.get("one") and file.read_bytes() == before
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
