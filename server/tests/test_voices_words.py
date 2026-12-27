"""How a text sounds before a voice speaks it: figures become words, and words become sounds."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hypergravity_server.voices.worker import saying
from hypergravity_server.voices.worker.figures import written_out

_WORKER = Path(saying.__file__).parent


@pytest.mark.parametrize(("written", "said"), [
    ("Took 2.5s, 58/61 passed.", "Took two point five seconds, fifty eight of sixty one passed."),
    ("1,139 passed in 0:13:24", "one thousand one hundred thirty nine passed in thirteen minutes twenty four seconds"),
    ("It ran 2h 5m, then 3m 20s and 1m.", "It ran two hours five minutes, then three minutes twenty seconds and one minute."),
    ("$4.50, $0.02 per call, $1.2M, $1, €20 and £5.01",
     "four dollars and fifty cents, two cents per call, one point two million dollars, one dollar, twenty euros and "
     "five pounds and one penny"),
    ("$0.0015 per request, $20/month, $5-10",
     "zero point zero zero one five dollars per request, twenty dollars per month, five to ten dollars"),
    ("At 14:05, 9:30 AM, 9:00, 5pm and 10:00-11:30.",
     "At fourteen oh five, nine thirty AM, nine o'clock, five PM and ten o'clock to eleven thirty."),
    ("On 2026-12-27, Dec 5 and 3 March 1905.",
     "On December twenty seventh, twenty twenty six, December fifth and March third, nineteen oh five."),
    ("In 2026 there were 1984 files.", "In twenty twenty six there were one thousand nine hundred eighty four files."),
    ("The 1990s, the 80s, and it took 90s.", "The nineteen nineties, the eighties, and it took ninety seconds."),
    ("v2.0.1, Version 3, Python 3.13",
     "version two point zero point one, Version three, Python three point one three"),
    ("330 MB, 1 GB, 5.5 GB/s, 12 tok/s, 60 fps",
     "three hundred thirty megabytes, one gigabyte, five point five gigabytes per second, twelve tokens per second, "
     "sixty frames per second"),
    ("3x faster, 1920x1080, 10k tokens", "three times faster, nineteen twenty by ten eighty, ten thousand tokens"),
    ("A 404, HTTP 500, port 8080 and 127.0.0.1:8765.",
     "A four oh four, HTTP five hundred, port eighty eighty and one twenty seven dot zero dot zero dot one, port "
     "eighty seven sixty five."),
    ("Lines 10-20 and 3–5, +12 -3.", "Lines ten to twenty and three to five, plus twelve minus three."),
    ("Between -5°C and 72°F, 45%.",
     "Between minus five degrees celsius and seventy two degrees fahrenheit, forty five percent."),
    ("~30, <5, >= 10, 1/2 and 3/4", "about thirty, less than five, at least ten, one half and three quarters"),
    ("The 1st, 22nd and 100th try.", "The first, twenty second and one hundredth try."),
    ("#12, e.g. the form, etc. Then more.", "number twelve, for example the form, etc. Then more."),
    ("A -> B, a && b, C#, C++, “so”", 'A to B, a and b, C sharp, C plus plus, "so"'),
    ("sha256, utf8 and M4", "sha two fifty six, utf eight and M four"),
    ("0042 and 1000000", "zero zero four two and one million"),
])
def test_figures(written: str, said: str) -> None:
    assert written_out(written) == said


def test_figures_in_britain() -> None:
    said = written_out("On 3/4/2026 it cost £12.50 for 1,250.", british=True)
    assert said == (
        "On the third of April, twenty twenty six it cost twelve pounds and fifty pence for one thousand two hundred "
        "and fifty."
    )


@pytest.fixture(scope="module", params=["us", "gb"])
def sayer(request):
    kind = request.param
    return saying.Sayer(
        _WORKER / "data" / f"{kind}.words", british=kind == "gb", guess=lambda words: [f"<{word}>" for word in words]
    )


_SAID = [
    # The little words depend on what comes after them.
    ("the test, the app", "ðə tˈɛst, ði ˈæp", "ðə tˈɛst, ði ˈap"),
    ("to do, to open, a list, an item", "tə dˈu, tʊ ˈOpᵊn, ɐ lˈɪst, ɐn ˈITəm", "tə dˈuː, tʊ ˈQpᵊn, ɐ lˈɪst, ɐn ˈItɪm"),
    ("the URL and the ID", "ðə jˌuˌɑɹˈɛl ænd ði ˌIdˈi", "ðə jˌuːˌɑːˈɛl and ði ˌIdˈiː"),
    # One spelling, two words.
    ("to record the record", "tə ɹəkˈɔɹd ðə ɹˈɛkəɹd", "tə ɹɪkˈɔːd ðə ɹˈɛkɔːd"),
    ("a live session can live", "ɐ lˈIv sˈɛʃən kæn lˈɪv", "ɐ lˈIv sˈɛʃᵊn kan lˈɪv"),
    ("Close it, it is close.", "klˈOz ɪt, ɪt ɪz klˈOs.", "klˈQz ɪt, ɪt ɪz klˈQs."),
    ("I read it, I can read it.", "ˌI ɹˈɛd ɪt, ˌI kæn ɹˈid ɪt.", "ˌI ɹˈɛd ɪt, ˌI kan ɹˈiːd ɪt."),
    ("the use case; it uses it", "ðə jˈus kˈAs; ɪt jˈuzᵻz ɪt", "ðə jˈuːs kˈAs; ɪt jˈuːzɪz ɪt"),
    # Endings, and two words in one.
    ("webhooks", "wˈɛbhˌʊks", "wˈɛbhˌʊks"),
    ("retried", "ɹitɹˈId", "ɹˌiːtɹˈId"),
    ("GitHub's", "ɡˈɪthˌʌbz", "ɡˈɪthˌʌbz"),
    # The American t between two vowels, with the sign that the voice knows.
    ("better", "bˈɛTəɹ", "bˈɛtə"),
    # Names out of programs, and letters.
    ("nginx and kubectl", "ˈɛnʤən ˈɛks ænd kjˈub kəntɹˈOl", "ˈɛnʤɪn ˈɛks and kjˈuːb kəntɹˈQl"),
    ("HTML", "ˌAʧtˌiˌɛmˈɛl", "ˌAʧtˌiːˌɛmˈɛl"),
    ("the iPhone", "ði ˈIfˌOn", "ði ˈIfˌQn"),
    ("getUserName", "ɡɛt jˈuzəɹ nˈAm", "ɡɛt jˈuːzə nˈAm"),
    # What nothing knows is guessed, once.
    ("zorble", "<zorble>", "<zorble>"),
]


@pytest.mark.parametrize(("written", "american", "british"), _SAID)
def test_words(sayer, written: str, american: str, british: str) -> None:
    assert sayer.say(written) == (british if sayer.british else american)


def test_every_sound_is_one_that_the_voice_knows() -> None:
    """The numbers of the signs stand in the part that needs MLX, so they are read from its text."""
    text = (_WORKER / "speaking.py").read_text()
    known = set(re.findall(r'\d+: "(.)"', text.split("}.items()")[0]))
    assert len(known) > 50
    for kind in ("us", "gb"):
        words = saying.Sayer(_WORKER / "data" / f"{kind}.words", british=kind == "gb")._list
        for word, entry in words.items():
            for sounds in entry.split("|"):
                used = set(sounds.rpartition("=")[2].replace("ɾ", "T").replace("ʔ", "t"))
                assert used <= known, (word, sounds)
    for word, own in saying._OWN.items():
        for sounds in re.findall(r"/([^/ ]+)", own):
            assert set(sounds.replace("ɾ", "T")) <= known, (word, own)


def test_every_name_of_our_own_can_be_said(sayer) -> None:
    for word in saying._OWN:
        said = sayer.say(f"The {word}.")
        assert "<" not in said and len(said) > 5, (word, said)


def test_nothing_strange_comes_out(sayer) -> None:
    """Any text gives signs that the voice knows, and never an error."""
    for text in ("", "   ", "!!!", "🙂", "日本語", "a", "I", "'", "''s", "x_y_z", "A.B.C", "--", "....", "(", "1", "%", "$",
                 "é à ü ß", "user's'", "O'Brien's", "rock 'n' roll", "\n\n", "a" * 400, "1/0/0", "99:99", "$.", "-"):
        said = sayer.say(text)
        assert "None" not in said and "=" not in said, (text, said)
