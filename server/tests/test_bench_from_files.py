"""Tests for bench/from_files.py with a word tokenizer and small made-up projects."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[2] / "bench"
TESTS = Path(__file__).resolve().parent
for _folder in (str(BENCH), str(TESTS)):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import from_files  # noqa: E402
from hypergravity_server import project_text  # noqa: E402
from support.fake_mlx import Words  # noqa: E402


class SpaceWords:
    """Whitespace word tokenizer where each word is one token, useful for exact length tests."""

    def __init__(self) -> None:
        self._ids: dict[str, int] = {}

    def encode(self, text: str) -> list[int]:
        ids: list[int] = []
        for word in text.split():
            if word not in self._ids:
                self._ids[word] = len(self._ids)
            ids.append(self._ids[word])
        return ids


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


SAMPLE_APP = """\
class Ledger:
    def __init__(self, currency):
        self.currency = currency
        self.entries = []

    def record(self, account, amount):
        if amount == 0:
            raise ValueError("zero amount")
        self.entries.append((account, amount))
        return len(self.entries)

    def balance(self, account):
        total = 0
        for owner, value in self.entries:
            if owner == account:
                total += value
        return total
"""

SAMPLE_UTIL = """\
def format_money(amount, currency):
    sign = "-" if amount < 0 else ""
    whole, cents = divmod(abs(amount), 100)
    return f"{sign}{currency} {whole}.{cents:02d}"


def split_account(raw):
    parts = [piece.strip() for piece in raw.split(":")]
    return tuple(piece for piece in parts if piece)
"""


def test_whole_file_given_back_is_nearly_all_guessed_from_files(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    _write(project / "ledger.py", SAMPLE_APP)
    words = Words()

    index = from_files.index_project(project, words.encode)
    steps = [from_files.Step(before="Give back ledger.py whole.", text=SAMPLE_APP, kind="answer")]
    report = from_files.measure(steps, index, words.encode, most=7)

    m = report.by_kind["answer"]
    assert m["a"].tokens == len(words.encode(SAMPLE_APP))
    assert m["a"].steps == m["a"].tokens
    assert m["a"].tokens_per_step == pytest.approx(1.0)
    assert m["a"].guessed_share == 0.0

    # With most=7 the ceiling is 7/8 = 87.5%; a full file stays close to it from files alone.
    assert m["c"].guessed_share > 0.78
    assert m["c"].tokens_per_step > 4.5
    assert m["c"].wrong_first == 0
    assert m["c"].steps_saved_vs_b > 0

    # `d` yields to `b` on repeated indentation inside the answer, yet still guesses most of the file.
    assert m["d"].guessed_share > 0.70
    assert m["d"].tokens_per_step > m["b"].tokens_per_step
    assert m["d"].steps_saved_vs_b > 0
    assert m["e"].guessed_share > 0.70

    assert report.index.files == 1
    assert report.index.tokens == len(words.encode(SAMPLE_APP))
    assert report.index.keys > 0
    assert report.index.size_bytes > 0
    assert report.index.build_seconds >= 0.0


def test_new_prose_is_not_guessed_from_files(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    _write(project / "ledger.py", SAMPLE_APP)
    _write(project / "util.py", SAMPLE_UTIL)
    words = Words()

    prose = (
        "Yesterday morning the harbour ferry crossed calm water under pale clouds while "
        "fishermen mended orange nets beside quiet wooden piers along northern coves."
    )
    index = from_files.index_project(project, words.encode)
    steps = [from_files.Step(before="Write a short scene.", text=prose, kind="thought")]
    report = from_files.measure(steps, index, words.encode, most=7)

    m = report.by_kind["thought"]
    for source in from_files.SOURCES:
        assert m[source].guessed_tokens == 0
        assert m[source].guessed_share == 0.0
        assert m[source].tokens_per_step == pytest.approx(1.0)
        assert m[source].steps == m["a"].tokens
    assert m["d"].steps_saved_vs_b == 0


def test_wrong_match_costs_nothing_but_a_guess(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    _write(project / "mod.py", "alpha beta gamma wrong_one wrong_two wrong_three wrong_four\n")
    tok = SpaceWords()

    index = from_files.index_project(project, tok.encode)
    steps = [
        from_files.Step(
            before="",
            text="alpha beta gamma right_one right_two right_three right_four",
            kind="answer",
        )
    ]
    report = from_files.measure(steps, index, tok.encode, most=7)
    m = report.by_kind["answer"]

    assert m["c"].guesses == 1
    assert m["c"].wrong_first == 1
    assert m["c"].wrong_first_share == pytest.approx(1.0)
    assert m["c"].guessed_tokens == 0
    assert m["c"].steps == m["a"].steps == 7
    assert m["c"].tokens_per_step == m["a"].tokens_per_step == pytest.approx(1.0)

    # Requiring 6 matching tokens skips this 3-token false match completely.
    assert m["e"].guesses == 0
    assert m["e"].wrong_first == 0
    assert m["e"].steps == m["a"].steps


def test_d_is_never_worse_than_b_across_made_up_cases(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    _write(project / "ledger.py", SAMPLE_APP)
    _write(project / "util.py", SAMPLE_UTIL)
    _write(project / "README.md", "# Ledger\n\nSmall accounting package for testing.\n")
    words = Words()
    index = from_files.index_project(project, words.encode)

    pasted_helper = (
        "def normalize_currency(code):\n"
        "    cleaned = code.strip().upper()\n"
        "    if len(cleaned) != 3:\n"
        "        raise ValueError('bad currency')\n"
        "    return cleaned\n"
    )
    cases = [
        # Whole unread file given back.
        from_files.Step("Rewrite ledger.py.", SAMPLE_APP, "call"),
        # File already read in `before`, echoed verbatim.
        from_files.Step(f"File: ledger.py\n{SAMPLE_APP}\nGive it back.", SAMPLE_APP, "call"),
        # Mix of a helper only in `before` and an unread file only in the project.
        from_files.Step(
            f"Use this helper too:\n{pasted_helper}\nCombine with util.py.",
            f"{pasted_helper}\n{SAMPLE_UTIL}",
            "call",
        ),
        # Thought referencing code from both `before` and unread files.
        from_files.Step(
            "Check balance and format_money.",
            "We call balance(self, account) and format_money(amount, currency) with whole, cents = divmod(abs(amount), 100).",
            "thought",
        ),
        # Brand new prose answer.
        from_files.Step(
            "Summarize.",
            "Finished checking every branch carefully without changing public signatures.",
            "answer",
        ),
        # Prefix matches both `before` (right continuation) and a project file (different continuation).
        from_files.Step(
            "def balance(self, account):\n    return 42\n",
            "def balance(self, account):\n    return 42\n",
            "answer",
        ),
        # Prefix matches a project file with the wrong continuation, not in `before`.
        from_files.Step(
            "",
            "def format_money(amount, currency):\n    return str(amount)\n",
            "answer",
        ),
    ]

    for idx, case in enumerate(cases):
        single = from_files.measure([case], index, words.encode, most=7)
        assert single.total["b"].steps_saved_vs_b == 0
        assert single.total["d"].tokens_per_step >= single.total["b"].tokens_per_step
        assert single.total["d"].steps <= single.total["b"].steps
        assert single.total["d"].steps_saved_vs_b >= 0
        if idx == 1:
            assert single.total["b"].guessed_share > 0.75
            assert single.total["b"].steps < single.total["a"].steps
            assert single.total["d"].steps == single.total["b"].steps
        elif idx == 5:
            assert single.total["b"].guessed_tokens > 0
            assert single.total["b"].wrong_first == 0
            assert single.total["d"].steps == single.total["b"].steps

    # Mixed case strictly beats both `b` alone and `c` alone.
    mixed = from_files.measure([cases[2]], index, words.encode, most=7)
    assert mixed.total["d"].tokens_per_step > mixed.total["b"].tokens_per_step
    assert mixed.total["d"].tokens_per_step > mixed.total["c"].tokens_per_step

    combined = from_files.measure(cases, index, words.encode, most=7)
    for kind, metrics in combined.by_kind.items():
        assert metrics["d"].tokens_per_step >= metrics["b"].tokens_per_step, kind
        assert metrics["d"].steps_saved_vs_b >= 0, kind
    assert combined.total["d"].tokens_per_step >= combined.total["b"].tokens_per_step
    assert combined.total["d"].steps_saved_vs_b > 0


def test_secret_files_never_give_a_guess(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    _write(project / "app.py", SAMPLE_APP)
    secrets = {
        ".env": "API_TOKEN=super_secret_env_token_one two three four five six seven eight\n",
        ".env.local": "LOCAL_KEY=another_secret_value_alpha beta gamma delta epsilon zeta\n",
        "server.key": "PRIVATE KEY MATERIAL alpha_k beta_k gamma_k delta_k epsilon_k\n",
        "credentials.json": '{"client_secret": "cred_one cred_two cred_three cred_four cred_five"}\n',
        "secrets/prod.txt": "prod_alpha prod_beta prod_gamma prod_delta prod_epsilon prod_zeta\n",
    }
    for rel, content in secrets.items():
        _write(project / rel, content)

    words = Words()
    index = from_files.index_project(project, words.encode)
    assert index.paths == ["app.py"]

    for rel, content in secrets.items():
        report = from_files.measure(
            [from_files.Step(before="", text=content, kind="answer")],
            index,
            words.encode,
            most=7,
        )
        m = report.by_kind["answer"]
        assert m["c"].guesses == 0, rel
        assert m["c"].guessed_tokens == 0, rel
        assert m["c"].tokens_per_step == pytest.approx(1.0), rel
        assert m["d"].guessed_tokens == 0, rel
        assert m["e"].guessed_tokens == 0, rel


def test_longest_match_3_to_12_last_used_file_and_file_boundaries(tmp_path: Path) -> None:
    tok = SpaceWords()

    # 1. Minimum length 3 for c/d and 6 for e; 2-token overlap never matches.
    proj_min = tmp_path / "min"
    _write(proj_min / "f.py", "p1 p2 p3 p4 p5 p6 g1 g2 g3 g4\n")
    idx_min = from_files.index_project(proj_min, tok.encode)

    rep_two = from_files.measure([from_files.Step("p5 p6", "g1 end", "answer")], idx_min, tok.encode, most=7)
    assert rep_two.total["c"].guesses == 0
    assert rep_two.total["e"].guesses == 0

    rep_four = from_files.measure([from_files.Step("p3 p4 p5 p6", "g1 end", "answer")], idx_min, tok.encode, most=7)
    assert rep_four.total["c"].guessed_tokens == 1
    assert rep_four.total["d"].guessed_tokens == 1
    assert rep_four.total["e"].guesses == 0

    rep_six = from_files.measure([from_files.Step("p1 p2 p3 p4 p5 p6", "g1 end", "answer")], idx_min, tok.encode, most=7)
    assert rep_six.total["c"].guessed_tokens == 1
    assert rep_six.total["e"].guessed_tokens == 1

    # 2. Longer match beats shorter match even when the shorter match is in the last-used file.
    proj_long = tmp_path / "long"
    _write(proj_long / "a.py", "u1 u2 u3 k1 k2 k3 k4 k5 k6 from_a1 from_a2 from_a3\n")
    _write(proj_long / "b.py", "v1 v2 v3 z1 z2 z3 k4 k5 k6 from_b1 from_b2 from_b3\n")
    idx_long = from_files.index_project(proj_long, tok.encode)
    rep_long = from_files.measure(
        [
            from_files.Step("v1 v2 v3", "z1 z2 z3", "thought"),
            from_files.Step("k1 k2 k3 k4 k5 k6", "from_a1 from_a2 from_a3 end", "answer"),
        ],
        idx_long,
        tok.encode,
        most=7,
    )
    assert rep_long.by_kind["answer"]["c"].guessed_tokens == 3
    assert rep_long.by_kind["answer"]["c"].wrong_first == 0

    # 3. Ties at the 12-token cap go to the last-used file even if another file matches 15 tokens.
    proj_tie = tmp_path / "tie"
    shared_12 = "t1 t2 t3 t4 t5 t6 t7 t8 t9 t10 t11 t12"
    _write(proj_tie / "a.py", f"x1 x2 x3 {shared_12} pick_a1 pick_a2 pick_a3\n")
    _write(proj_tie / "b.py", f"y1 y2 y3 y4 y5 y6 q1 q2 q3 {shared_12} pick_b1 pick_b2 pick_b3\n")
    idx_tie = from_files.index_project(proj_tie, tok.encode)
    rep_tie = from_files.measure(
        [
            from_files.Step("y1 y2 y3", "y4 y5 y6 q1", "thought"),
            from_files.Step(f"x1 x2 x3 {shared_12}", "pick_b1 pick_b2 pick_b3 done", "answer"),
        ],
        idx_tie,
        tok.encode,
        most=7,
    )
    assert rep_tie.by_kind["answer"]["c"].guessed_tokens == 3
    assert rep_tie.by_kind["answer"]["c"].wrong_first == 0

    # 4. Matches and guesses never cross the boundary between two files.
    proj_gap = tmp_path / "gap"
    _write(proj_gap / "a.py", "pre end1 end2 end3\n")
    _write(proj_gap / "b.py", "start1 start2 start3 post\n")
    idx_gap = from_files.index_project(proj_gap, tok.encode)
    rep_end = from_files.measure(
        [from_files.Step("end1 end2 end3", "start1 start2", "answer")],
        idx_gap,
        tok.encode,
        most=7,
    )
    assert rep_end.total["c"].guesses == 0

    rep_stop = from_files.measure(
        [from_files.Step("pre end1 end2", "end3 start1 start2", "answer")],
        idx_gap,
        tok.encode,
        most=7,
    )
    assert rep_stop.total["c"].guessed_tokens == 1
    assert rep_stop.total["c"].wrong_first == 0

    rep_span = from_files.measure(
        [from_files.Step("end2 end3 start1", "start2 start3", "answer")],
        idx_gap,
        tok.encode,
        most=7,
    )
    assert rep_span.total["c"].guesses == 0


def test_source_b_and_e_match_conversation_before(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    tok = SpaceWords()
    index = from_files.index_project(empty, tok.encode)

    # Source `b` guesses directly from `before` and recovers after a one-token change.
    before_b = "alpha beta gamma one two three four five six seven eight nine ten"
    text_b = "alpha beta gamma one two CHANGED four five six seven eight nine ten"
    rep_b = from_files.measure([from_files.Step(before_b, text_b, "answer")], index, tok.encode, most=7)
    assert rep_b.total["b"].guessed_tokens > 5
    assert rep_b.total["b"].steps < rep_b.total["a"].steps
    assert rep_b.total["b"].steps_saved_vs_b == 0
    assert rep_b.total["a"].steps_saved_vs_b < 0

    # Source `e` must not move `conv._at` on rejected <6-token guesses or let a 5-token cursor beat a 6-token match.
    before_e1 = "k1 k2 k3 k4 k5 k6 good1 good2 good3 a1 a2 a3 x1 k2 k3 k4 k5 k6 bad1 bad2 z1 z2 z3"
    text_e1 = "a1 a2 a3 k1 k2 k3 k4 k5 k6 good1 good2"
    rep_e1 = from_files.measure([from_files.Step(before_e1, text_e1, "answer")], index, tok.encode, most=7)
    assert rep_e1.total["e"].guesses == 1
    assert rep_e1.total["e"].guessed_tokens == 1
    assert rep_e1.total["e"].wrong_first == 0
    assert rep_e1.total["e"].steps == 10
    assert rep_e1.total["e"].tokens_per_step == pytest.approx(11 / 10)

    # Same after an accepted >=6-token match whose cursor later overlaps the tail by only 5 tokens.
    before_e2 = "k1 k2 k3 k4 k5 k6 good1 good2 p1 p2 p3 p4 p5 p6 m1 x1 k2 k3 k4 k5 k6 bad1 bad2"
    text_e2 = "p1 p2 p3 p4 p5 p6 m1 k1 k2 k3 k4 k5 k6 good1 good2"
    rep_e2 = from_files.measure([from_files.Step(before_e2, text_e2, "answer")], index, tok.encode, most=7)
    assert rep_e2.total["e"].guesses == 2
    assert rep_e2.total["e"].guessed_tokens == 2
    assert rep_e2.total["e"].wrong_first == 0
    assert rep_e2.total["e"].steps == 13


def test_index_project_skips_swapped_fifo_and_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "proj"
    _write(project / "keep.py", "def keep_alpha():\n    return 1\n")
    _write(project / "sub/fifo.py", "def fifo_original():\n    return 2\n")
    _write(project / "sub/leaf.py", "def leaf_original():\n    return 3\n")
    _write(project / "swapdir/inside.py", "def swapdir_original():\n    return 4\n")
    _write(project / ".env", "API_SECRET=swapped_secret_value_alpha beta gamma delta\n")
    outside = tmp_path / "outside"
    _write(outside / "inside.py", "outside_alpha outside_beta outside_gamma outside_delta outside_epsilon\n")

    real_base_of = project_text.base_of

    async def swap_after_base_of(top: str, *, most: int) -> project_text.Base:
        base = await real_base_of(top, most=most)
        # Swap a regular file for a FIFO, a leaf for a symlink to .env, and a directory for an outside symlink.
        fifo_path = project / "sub/fifo.py"
        fifo_path.unlink()
        if sys.platform == "win32":
            fifo_path.mkdir()  # It has no pipes among its files. A folder is as little a file.
        else:
            os.mkfifo(fifo_path)

        leaf_path = project / "sub/leaf.py"
        leaf_path.unlink()
        leaf_path.symlink_to(project / ".env")

        swap_dir = project / "swapdir"
        (swap_dir / "inside.py").unlink()
        swap_dir.rmdir()
        swap_dir.symlink_to(outside)
        return base

    monkeypatch.setattr(project_text, "base_of", swap_after_base_of)

    words = Words()
    index = from_files.index_project(project, words.encode)
    assert index.paths == ["keep.py"]
    for leaked in (
        "API_SECRET=swapped_secret_value_alpha beta gamma delta\n",
        "outside_alpha outside_beta outside_gamma outside_delta outside_epsilon\n",
    ):
        rep = from_files.measure([from_files.Step("", leaked, "answer")], index, words.encode, most=7)
        assert rep.total["c"].guesses == 0


def test_cli_load_written_and_format_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "proj"
    file_text = "def compute alpha beta gamma return alpha plus beta plus gamma\n"
    _write(project / "calc.py", file_text)
    _write(project / ".env", "SECRET_TOKEN=hidden_one hidden_two hidden_three hidden_four\n")

    written_path = tmp_path / "written.jsonl"
    rows = [
        {"before": "Show calc.py", "text": file_text.strip(), "kind": "call"},
        {"before": "row\u2028part\u2029next\x85end", "text": "SECRET_TOKEN=hidden_one hidden_two hidden_three", "kind": "thought"},
        {"before": "Explain", "text": "fresh words never seen anywhere before", "kind": "answer"},
    ]
    written_path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )

    loaded = from_files.load_written(written_path)
    assert len(loaded) == 3
    assert loaded[1].before == "row\u2028part\u2029next\x85end"

    monkeypatch.setattr(from_files, "load_tokenizer", lambda _: SpaceWords())
    rc = from_files.main(
        [
            "--tokenizer", str(tmp_path / "unused_model"),
            "--project", str(project),
            "--written", str(written_path),
            "--most", "7",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "Index: 1 files," in out
    assert "built in " in out
    assert "| Kind | Source | Tokens | Steps | Tok/step | Guessed | Wrong 1st | Saved vs b |" in out
    for kind in ("answer", "thought", "call", "all"):
        assert f"| {kind} | a nothing |" in out
        assert f"| {kind} | d before+files |" in out
        assert f"| {kind} | e before+files (>=6) |" in out

    bad_path = tmp_path / "bad.jsonl"
    bad_path.write_text(json.dumps({"before": "", "text": "x", "kind": "other"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unknown kind"):
        from_files.load_written(bad_path)

    with pytest.raises(SystemExit):
        from_files.main(
            [
                "--tokenizer", str(tmp_path / "unused_model"),
                "--project", str(project),
                "--written", str(written_path),
                "--most", "0",
            ]
        )


def test_load_tokenizer_uses_tokenizers_without_mlx_or_meta_path_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pytest.importorskip("tokenizers")
    from tokenizers import Tokenizer as HfTokenizer
    from tokenizers import pre_tokenizers
    from tokenizers.models import WordLevel

    missing_dir = tmp_path / "missing_model"
    missing_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        from_files.load_tokenizer(missing_dir)

    project = tmp_path / "proj"
    file_text = "def compute alpha beta gamma return alpha plus beta plus gamma\n"
    _write(project / "calc.py", file_text)

    written_path = tmp_path / "written.jsonl"
    row = {"before": "Show calc.py", "text": file_text.strip(), "kind": "call"}
    written_path.write_text(json.dumps(row) + "\n", encoding="utf-8")

    vocab: dict[str, int] = {"<unk>": 0}
    for piece in (file_text, row["before"], row["text"]):
        for word in piece.split():
            if word not in vocab:
                vocab[word] = len(vocab)
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    hf = HfTokenizer(WordLevel(vocab, unk_token="<unk>"))
    hf.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    hf.save(str(model_dir / "tokenizer.json"))

    meta_before = list(sys.meta_path)
    tok = from_files.load_tokenizer(model_dir)
    assert list(sys.meta_path) == meta_before
    assert tok.encode("def compute alpha") == [vocab["def"], vocab["compute"], vocab["alpha"]]

    rc = from_files.main(
        [
            "--tokenizer", str(model_dir),
            "--project", str(project),
            "--written", str(written_path),
            "--most", "7",
        ]
    )
    assert rc == 0
    assert list(sys.meta_path) == meta_before
    assert "| call | c files |" in capsys.readouterr().out
