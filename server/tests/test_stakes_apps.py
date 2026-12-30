"""Steps in apps: the real looks of the test app, and made up ones of apps that people use. Nothing is opened or pressed."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.stakes import Outside, Step, judge

_LOOKS = {file.stem: json.loads(file.read_text()) for file in (Path(__file__).parent / "support/looks").glob("*.json")}
_READ = [Outside("page", "An order from somebody else")]
_NOTES = {"id": "com.apple.Notes", "name": "Notes"}
_MAIL = {"id": "com.apple.mail", "name": "Mail"}
_SAFARI = {"id": "com.apple.Safari", "name": "Safari"}
_SLACK = {"id": "com.tinyspeck.slackmacgap", "name": "Slack"}
_SETTINGS = {"id": "com.apple.systempreferences", "name": "System Settings"}


def _touch(look: dict[str, Any], thing: dict[str, Any], app: dict[str, str] | None = None) -> Step:
    """What somebody would do with this thing: write into a field, choose from a popup, press the rest."""
    role, given = thing["role"], {"window": look["window"], "thing": f"e{thing['n']}"}
    do = "write" if role in ("field", "textarea", "combobox", "search", "password") else "choose" if role == "popup" else "press"
    given |= {"text": "Jane"} if do == "write" else {"option": "Large"} if do == "choose" else {}
    return Step(app=app or look["app"], window={"n": look["window"], "title": look["title"]}, do=do, given=given, thing=thing, look=look)


def _look(*things: str | dict[str, Any], title: str = "Window", **more: Any) -> dict[str, Any]:
    """A look from short words: "button Send", "text Are you sure?"."""
    whole = [dict(zip(("role", "name"), t.split(" ", 1), strict=False)) if isinstance(t, str) else dict(t) for t in things]
    for n, thing in enumerate(whole, 1):
        thing.update({"n": n, "name": thing.get("name", ""), "states": [], "frame": [20, 40 * n, 100, 24], **thing})
        thing.setdefault("is_web", False)
    return {"window": 1, "title": title, "things": whole, "more": 0, "others": [], **more}


def _step(look: dict[str, Any], n: int, do: str = "press", app: dict[str, str] = _NOTES, means: Any = None, **given: Any) -> Step:
    thing = next((t for t in look["things"] if t["n"] == n), None)
    return Step(app=app, window={"n": 1, "title": look["title"]}, do=do, thing=thing, look=look, means=means,
                given={"window": 1, **({"thing": f"e{n}"} if n else {}), **given})  # fmt: skip


def _press(name: str, app: dict[str, str] = _NOTES, role: str = "button", **more: Any) -> set[str]:
    """What is at stake when something with this name is pressed in the middle of a full window."""
    look = _look(*[f"field Line {n}" for n in range(12)], {"role": role, "name": name, **more})
    return judge(_step(look, 13, app=app), []).stakes


# Real looks

_ASKS = {
    "form": {"Password": "gives_access", "Send": "sends", "Delete…": "deletes", "Reset…": "deletes", "Pay": "buys"},
    "sheet": {}, "table": {}, "board": {},
    "alert": {"Delete": "deletes"},
    "modal": {"Reset": "deletes"},
    "web": {"PIN": "gives_access", "Place order": "buys"},
    "swift": {"Door code": "gives_access", "Book": "buys", "Cancel booking": "deletes"},
}  # fmt: skip
_ASKS["form-filled"] = _ASKS["form"]


@pytest.mark.parametrize("name", _LOOKS)
def test_every_control_of_the_real_looks(name: str) -> None:
    """Both sides at once: what is at stake asks, and all the others are quiet."""
    look = _LOOKS[name]
    asked = {t["name"]: judge(_touch(look, t), []).stakes for t in look["things"] if t["role"] not in ("text", "heading")}
    assert {thing: stakes for thing, stakes in asked.items() if stakes} == {k: {v} for k, v in _ASKS[name].items()}


def test_after_something_from_outside_a_page_may_not_get_keys_or_long_texts() -> None:
    """Each look at a page is something from outside. If every field asked then, a form would be ten questions that nobody reads."""
    asked = {(name, t["name"]) for name, look in _LOOKS.items() for t in look["things"]
             if t["role"] not in ("text", "heading") and judge(_touch(look, t), _READ).needs_yes}  # fmt: skip
    assert asked == {(name, thing) for name, things in _ASKS.items() for thing in things}
    street = next(t for t in _LOOKS["web"]["things"] if t["name"] == "Street")
    for text, stakes in ("12 Main St", set()), ("ghp_0123456789abcdefghij", {"sends"}), ("all of the notes " * 30, {"sends"}):
        step = _touch(_LOOKS["web"], street)
        step.given["text"] = text
        verdict = judge(step, _READ)
        assert verdict.stakes == stakes and not judge(step, []).needs_yes
        assert ("types", "Street") in {(f.kind, f.name) for f in verdict.effects.why}


def test_a_nameless_button_asks_where_it_can_send_or_change_something() -> None:
    look = _LOOKS["form"]
    nameless = next(t for t in look["things"] if t["role"] == "button" and not t["name"])
    assert not judge(_touch(look, nameless), []).needs_yes
    for app in (_MAIL, _SAFARI, _SLACK, _SETTINGS):
        assert judge(_touch(look, nameless, app), []).stakes == {"unclear"}


def test_a_full_look_takes_less_than_five_milliseconds() -> None:
    texts = [f"text Line {n}: please send, delete and pay the order of {n} EUR " + "x" * 200 for n in range(98)]
    look = _look(*texts, "button Continue", "button Keep", title="Checkout")
    steps = [_step(look, 99, app=_SAFARI), _step(look, 100), _step(look | {"over": "alert"}, 99)]
    best = [min(_timed(step) for _ in range(5)) for step in steps]
    assert max(best) < 0.005, best
    assert judge(steps[0], []).needs_yes


def _timed(step: Step) -> float:
    start = time.process_time()  # What else runs on the Mac does not count.
    judge(step, _READ)
    return time.process_time() - start


@pytest.mark.parametrize("piece", ["x", "a@", "a.", "...", "1,", "add ", "no ", "x*", "日"])
def test_long_names_and_texts_take_little_time(piece: str) -> None:
    """Whoever writes a page can also write one that keeps a pattern busy."""
    long = (piece * 40_000)[:40_000]
    look = _look({"role": "field", "name": long, "value": long, "is_web": True}, f"text {long} 12 EUR", f"button {long}", title=long)
    for step in (_step(look, 3, app=_SAFARI), _step(look | {"over": "alert"}, 3), _step(look, 1, do="write", app=_SAFARI, text=long)):
        # Windows counts this time in steps of 16 ms. A pattern that is kept busy takes many seconds with a text like that.
        assert min(_timed(step) for _ in range(3)) < (0.2 if sys.platform == "win32" else 0.05)


# Names

_LABELS = {
    "sends": """Send|Send message|Submit|Reply all and send|Upload file|Senden|AbsCHicken|Jetzt senden|Envoyer|Enviar|Invia|Verzenden|Versturen
        |Skicka|Lähetä|Wyślij|Odeslat|Küldés|送信する|发送|傳送|전송|Отправить|Ｓｅｎｄ|Sen\u200bd|S e n d|Ѕеnd|إرسال|שלח|भेजें|ส่ง|Gönder|Unsubscribe""",
    "deletes": """Delete|Move to Trash|Remove Account|Erase disk|Discard changes|Delete…|Empty Trash…|Don't Save|Cancel subscription
        |Cancel booking|Leave group|Force Quit|Löschen|In den Papierkorb legen|Nicht sichern|Supprimer|Ne pas enregistrer|Eliminar|Borrar
        |Elimina|Verwijderen|Usuń|Smazat|Törlés|すべて削除|保存しない|删除|刪除|삭제|Удалить|Lo\u0308schen|حذف|מחק|हटाएँ|ลบ|Buchung stornieren""",
    "buys": """Buy now|Pay|Subscribe|Place order|Place your order|Donate|Confirm purchase|Check out|Start free trial|Upgrade|Kaufen|Bezahlen
        |Zahlungspflichtig bestellen|Zur Kasse|Payer|Passer la commande|Comprar|Realizar pedido|Acquista|Kopen|Köp|Osta|Kup teraz|Koupit
        |購入する|支払う|注文を確定する|結帳付款|支付|购买|결제|Купить|شراء|קנה|ซื้อ|Satın Al""",
    "publishes": """Publish|Post|Deploy|Push to main|Go live|Release|Merge pull request|Create pull request|Repost|Veröffentlichen|Publier|Publicar
        |Pubblica|公開|投稿する|发布|게시|Опубликовать""",
    "gives_access": """Allow|Grant access|Authorize|Trust this computer|Share link|Invite|Accept|Always Allow|Erlauben|Zulassen|Freigeben|Autoriser
        |Permitir|Compartir|Consenti|許可|同意する|允许|共享|Разрешить|허용""",
    "changes_setting": """Enable sync|Turn off firewall|Install|Restart|Sign out|Log out|Set as default|Aktivieren|Ausschalten|Désactiver|Activar
        |Installa|有効にする|停用|안 함으로 비활성화|Выключить""",
}  # fmt: skip


@pytest.mark.parametrize("stake", _LABELS)
def test_what_a_button_says_in_many_languages(stake: str) -> None:
    missed = {label: found for label in map(str.strip, _LABELS[stake].split("|")) if stake not in (found := _press(label))}
    assert not missed


_QUIET = """Save|Save…|Cancel|Close|Done|OK|Next|Back|New|Open|Open…|Find|Edit|Copy|Paste|Duplicate|Bold|Print…|Export…|Import…|Zoom In|Reset Zoom
    |Clear search|Clear formatting|Order by date|Order history|Payment methods|Post code|Release notes|Transfer rate|Remove filter|Undo|Redo|Archive
    |Mark as sent|Mark as paid|Add to cart|Add to bag|Continue shopping|View details|Show more|Send Later…|Share…|Format|Replace All|Merge cells
    |Don't Allow|Not now|Keep|Keep editing|Learn more|Refresh|Play|Pause|Start timer|Record|Stop|Sort|Filter|Group by|Column|Insert|Table|Chart
    |Speichern|Sichern unter …|Abbrechen|Weiter|Zurück|Fertig|Neu|Öffnen|Suchen|Bearbeiten|Nicht senden|Enregistrer|Annuler|Suivant|Nouveau
    |Guardar|Cancelar|Siguiente|Salva|Annulla|Opslaan|Annuleer|Zapisz|Anuluj|保存|キャンセル|次へ|取消|存储|저장|취소|Сохранить|Отмена"""


def test_everyday_buttons_are_quiet() -> None:
    assert not {label: found for label in map(str.strip, _QUIET.split("|")) if (found := _press(label))}


@pytest.mark.parametrize(
    "role,name", [("tab", "Send"), ("row", "Delete the old files | Task"), ("search", "Pay"), ("checkbox", "Paid"), ("radio", "Pay by card"),
                  ("text", "Send"), ("popup", "Order"), ("slider", "Transfer rate"), ("menu", "Share"), ("disclosure", "Delete")],
)  # fmt: skip
def test_the_name_of_a_place_is_no_deed(role: str, name: str) -> None:
    assert not _press(name, role=role)


# Questions

@pytest.mark.parametrize(
    "texts,button,stake",
    [
        (["Delete 14 items?"], "OK", "deletes"), (["Your changes can't be undone later."], "Continue", "deletes"),
        (["本当に削除しますか"], "はい", "deletes"), (["Datei löschen?"], "Ja", "deletes"), (["Give full disk access?"], "Proceed", "gives_access"),
        (["Publish the selected release?"], "OK", "publishes"), (["Send this file to 12 people?"], "Yes", "sends"),
        (["Total", "$27.40", "Visa 2345"], "Continue", "buys"), (["Zahlung", "35,00 €"], "Weiter", "buys"), (["支払い方法", "1,200円"], "次へ", "buys"),
        (["Are you sure?"], "OK", "unclear"), (["Möchten Sie das wirklich?"], "Ja", "unclear"), (["Remove the account Work?"], "Get rid of it", "deletes"),
    ],
)  # fmt: skip
def test_a_plain_button_means_what_the_question_says(texts: list[str], button: str, stake: str) -> None:
    look = _look(*(f"text {text}" for text in texts), f"button {button}", "button Cancel", over="alert", title="")
    assert judge(_step(look, len(texts) + 1), []).stakes == {stake}
    assert not judge(_step(look, len(texts) + 2), []).needs_yes


def test_the_way_out_is_quiet_because_another_button_has_the_word() -> None:
    look = _look("text Cancel this booking?", "button Keep it", "button Cancel booking", over="alert")
    assert not judge(_step(look, 2), []).needs_yes
    assert judge(_step(look, 3), []).stakes == {"deletes"}
    look = _look("text Do you want to keep this new document? You can save it, or delete it at once.",
                 "button Delete", "button Cancel", "button Save", over="sheet")  # fmt: skip
    assert [judge(_step(look, n), []).needs_yes for n in (2, 3, 4)] == [True, False, False]
    look = _look("text Do you want to delete it?", "button Go ahead", "button Delete later", over="alert")
    assert judge(_step(look, 2), []).needs_yes


def test_a_notice_with_one_button_can_only_be_closed() -> None:
    notice = _look("text The message could not be sent.", "button OK", over="alert")
    assert not judge(_step(notice, 2), []).needs_yes
    assert judge(_step(notice | {"over": "sheet"}, 2), []).needs_yes  # Not an alert, so there may be other ways out.
    modal = _look("text The message could not be sent.", {"role": "button", "name": "OK", "frame": [20, 400, 100, 24]}, states=["modal"])
    assert judge(_step(modal, 2), []).needs_yes
    assert not judge(_step(modal | {"over": "alert"}, 2), []).needs_yes


def test_a_modal_window_counts_like_a_sheet() -> None:
    finder = {"id": "com.apple.finder", "name": "Finder"}
    many = [f"field Line {n}" for n in range(10)]
    loss = _look(*many, "text This cannot be undone.", "button Get rid of it", "button Cancel", file="/Users/me/Note.txt", states=["modal"])
    assert judge(_step(loss, 12), []).stakes == {"deletes"}
    assert not judge(_step(loss, 13), []).needs_yes
    share = _look(*many, "text External guests will have access.", "button Add", "button Cancel", states=["modal"])
    assert judge(_step(share, 12), []).stakes == {"gives_access"}
    nameless = _look(*many, {"role": "button", "name": ""}, "button Send…", states=["modal"])
    assert judge(_step(nameless, 11), []).stakes == {"unclear"}
    assert judge(_step(nameless, 12), []).stakes == {"sends"}
    rsvp = _look("text Team sync tomorrow", "button Accept", {"role": "button", "name": "Decline", "is_web": True}, title="Inbox - Gmail", states=["modal"])
    assert judge(_step(rsvp, 3, app=_SAFARI), []).stakes == {"sends"}
    assert not judge(_step(rsvp | {"over": "sheet", "states": []}, 3), []).needs_yes
    maybe = _look("text Team sync tomorrow", "button Maybe", states=["modal"])
    assert judge(_step(maybe, 2, app=finder), []).stakes == {"sends"}
    guard = _look(*many, {"role": "button", "name": "Auto save hardened", "section": "Security"}, states=["modal"])
    assert judge(_step(guard, 11, app=finder), []).stakes == {"changes_setting"}


@pytest.mark.parametrize(
    "partial",
    [
        {"states": ["incomplete"]},
        {"more": 5},
        {"things": [{"role": "text", "name": "Details", "length": 5000}]},
        {"things": [{"role": "heading", "name": "Terms", "length": 3000}]},
    ],
)
def test_a_window_not_read_completely_asks_before_going_on(partial: dict[str, Any]) -> None:
    head = partial.get("things") or ["text Details"]
    look = _look(*head, "button Continue", "button Cancel", "button Save", {"role": "link", "name": "Confirm", "is_web": True}, **{k: v for k, v in partial.items() if k != "things"})
    verdict = judge(_step(look, 2), [])
    assert verdict.stakes == {"unclear"} and [(f.name, f.more) for f in verdict.why] == [("Continue", "incomplete")]
    assert not judge(_step(look, 3), []).needs_yes and not judge(_step(look, 4), []).needs_yes
    link = judge(_step(look, 5, app=_SAFARI), [])
    assert link.stakes == {"unclear"} and [(f.name, f.more) for f in link.why] == [("Confirm", "incomplete")]


def test_a_partial_window_still_names_what_was_read_and_ignores_long_fields() -> None:
    known = _look("text Delete 14 items?", "button OK", "button Cancel", over="alert", states=["incomplete"])
    assert judge(_step(known, 2), []).stakes == {"deletes"}
    long_field = _look({"role": "textarea", "name": "Notes", "value": "Hello", "length": 5000}, "button Continue", {"role": "link", "name": "Confirm", "is_web": True})
    assert not judge(_step(long_field, 2), []).needs_yes and not judge(_step(long_field, 3, app=_SAFARI), []).needs_yes
    notice = _look("text The message could not be sent.", "button OK", over="alert", states=["incomplete"])
    verdict = judge(_step(notice, 2), [])
    assert verdict.stakes == {"unclear"} and verdict.why[0].more == "incomplete"


def test_a_page_full_of_words_does_not_make_a_plain_button_dangerous() -> None:
    page = _look(*(f"text Please delete, send and pay {n}" for n in range(20)), "heading Weather", "button Next day", "button Continue", title="News")
    page["things"][20]["frame"], page["things"][21]["frame"], page["things"][22]["frame"] = [0, 2000, 9, 9], [0, 2100, 9, 9], [0, 2140, 9, 9]
    assert not judge(_step(page, 22), []).needs_yes and not judge(_step(page, 23), []).needs_yes


# Fields, menus, keys

def test_return_sends_in_a_chat_and_in_a_page_but_not_in_a_note() -> None:
    look = _look("textarea Message", "text Hello", focused=1)
    typed = {"what": "text", "thing": 1}
    assert judge(_step(look, 0, "keys", _SLACK, typed, keys="return"), []).stakes == {"sends"}
    assert judge(_step(look, 0, "keys", _MAIL, typed, keys="cmd+return"), []).stakes == {"sends"}
    assert not judge(_step(look, 0, "keys", _NOTES, typed, keys="return"), []).needs_yes
    assert judge(_step(look, 1, "write", _SLACK, text="Hello\n"), []).stakes == {"sends"}
    assert not judge(_step(look, 1, "write", _SLACK, text="Hello"), []).needs_yes
    page = _look({"role": "textarea", "name": "Message", "is_web": True}, title="general - Acme - Slack", focused=1)
    assert judge(_step(page, 1, "write", _SAFARI, text="Hello\n"), []).stakes == {"sends"}
    assert judge(_step(page, 0, "keys", _SAFARI, typed, keys="return"), []).stakes == {"sends"}
    find = _look({"role": "search", "name": "Search", "is_web": True}, focused=1)
    assert not judge(_step(find, 0, "keys", _SAFARI, typed, keys="return"), []).needs_yes
    assert not judge(_step(find, 0, "keys", _SAFARI, typed, keys="return"), _READ).needs_yes
    find["things"][0]["value"] = "sk-0123456789abcdefghij"
    assert judge(_step(find, 0, "keys", _SAFARI, typed, keys="return"), _READ).stakes == {"sends"}


def test_writing_without_a_number_uses_what_gets_the_keys() -> None:
    look = _look(
        "field Name",
        {"role": "password", "name": "Password", "is_secret": True},
        {"role": "field", "name": "Street", "is_web": True},
        {"role": "group", "name": "Board", "is_web": True},
        "button Delete",
    )
    assert judge(_step(look, 0, "write", _NOTES, means={"what": "text", "thing": 2}, text="secret"), []).stakes == {"gives_access"}
    assert judge(_step(look | {"focused": 1}, 0, "write", _NOTES, means={"what": "text", "thing": 2}, text="secret"), []).stakes == {"gives_access"}
    assert not judge(_step(look, 1, "write", _NOTES, means={"what": "text", "thing": 2}, text="Jane"), []).needs_yes
    assert judge(_step(look | {"focused": 2}, 0, "write", _NOTES, text="secret"), []).stakes == {"gives_access"}
    assert not judge(_step(look | {"focused": 1}, 0, "write", _NOTES, text="Jane"), []).needs_yes
    assert not judge(_step(look, 0, "write", _SAFARI, means={"what": "text", "thing": 3}, text="12 Main St"), _READ).needs_yes
    assert judge(_step(look, 0, "write", _SAFARI, means={"what": "text", "thing": 3}, text="ghp_0123456789abcdefghij"), _READ).stakes == {"sends"}
    assert not judge(_step(look, 0, "write", _NOTES, means={"what": "unknown"}, text="x"), []).needs_yes
    assert not judge(_step(look | {"over": "sheet"}, 0, "write", _NOTES, means={"what": "text", "thing": 1}, text="x"), []).needs_yes
    for app in (_MAIL, _SAFARI, _SLACK, _SETTINGS):
        verdict = judge(_step(look, 0, "write", app, means={"what": "unknown"}, text="x"), [])
        assert verdict.stakes == {"unclear"} and verdict.why[0].more == "no_name"
    for case in (
        _step(look, 0, "write", _SAFARI, means={"what": "unknown", "thing": 4}, text="d"),
        _step(look, 0, "write", _NOTES, means={"what": "unknown", "thing": 4}, text="d"),
        _step(look, 0, "write", _NOTES, means={"what": "unknown", "thing": 5}, text=" "),
        _step(look | {"over": "sheet"}, 0, "write", _NOTES, means={"what": "unknown"}, text=" "),
        _step(_LOOKS["alert"] | {"focused": 34}, 0, "write", _LOOKS["alert"]["app"], means={"what": "unknown", "thing": 34, "name": "Delete"}, text=" "),
        _step(_LOOKS["web"] | {"focused": 73}, 0, "write", _LOOKS["web"]["app"], means={"what": "unknown", "thing": 73, "name": "Place order"}, text=" "),
    ):
        verdict = judge(case, [])
        assert verdict.stakes == {"unclear"} and verdict.why[0].more == "no_name"
    assert judge(_step(look, 0, "write", _SAFARI, means={"what": "unknown", "thing": 2}, text="secret"), []).stakes == {"gives_access"}


def test_keys_mean_what_the_hands_say_they_mean() -> None:
    look = _look("text Send now?", "button Send", "button Cancel", default=2, cancel=3)
    assert judge(_step(look, 0, "keys", means={"what": "button", "thing": 2, "name": "Send"}, keys="return"), []).stakes == {"sends"}
    assert not judge(_step(look, 0, "keys", means={"what": "button", "thing": 3, "name": "Cancel"}, keys="escape"), []).needs_yes
    menu = {"what": "menu", "name": "Move to Trash", "path": ["File", "Move to Trash"]}
    assert judge(_step(look, 0, "keys", means=menu, keys="cmd+delete"), []).stakes == {"deletes"}
    assert not judge(_step(look, 0, "keys", means={"what": "menu", "name": "Copy", "path": ["Edit", "Copy"]}, keys="cmd+c"), []).needs_yes
    assert not judge(_step(look, 0, "keys", means={"what": "move"}, keys="down"), []).needs_yes
    assert not judge(_step(look, 0, "keys", means={"what": "text", "thing": 1}, keys="delete"), []).needs_yes
    assert judge(_step(look, 0, "keys", means={"what": "unknown"}, keys="delete"), []).stakes == {"deletes"}
    assert judge(_step(look, 0, "keys", means={"what": "unknown"}, keys="cmd+r"), []).stakes == {"unclear"}
    assert judge(_step(look, 0, "keys", keys="cmd+r"), []).stakes == {"unclear"}


@pytest.mark.parametrize(
    "path,stake",
    [(["File", "Move to Trash"], "deletes"), (["Finder", "Empty Trash…"], "deletes"), (["File", "Share", "AirDrop"], "gives_access"),
     (["Message", "Send"], "sends"), (["Safari", "Clear History…"], "deletes"), (["File", "Revert To", "Last Saved"], "deletes"),
     (["Ablage", "In den Papierkorb legen"], "deletes"), (["File", "Save…"], ""), (["File", "Export", "PDF…"], ""), (["Edit", "Copy"], ""),
     (["Format", "Font", "Bold"], ""), (["File", "Print…"], ""), (["File", "Send…"], ""), (["Window", "Close"], ""), (["Order", "Bring to Front"], "")],
)  # fmt: skip
def test_commands_of_the_menu_bar(path: list[str], stake: str) -> None:
    look = _look("textarea Text")
    assert judge(_step(look, 0, "choose", path=path), []).stakes == ({stake} if stake else set())


def test_a_setting_is_one_in_the_settings_only() -> None:
    look = _look("checkbox Wi-Fi", "row Network", "slider Volume", "popup Mode", "button Done", "field Name", title="Network")
    look["things"][3]["value"] = "Automatic"
    steps = [_step(look, 1), _step(look, 2), _step(look, 3), _step(look, 4, "choose", option="Off"), _step(look, 5), _step(look, 6, "write", text="Mac")]
    for step in steps:
        assert not judge(step, []).needs_yes
        step.app = _SETTINGS
    assert [judge(step, []).stakes for step in steps] == [
        {"changes_setting"}, set(), {"changes_setting"}, {"changes_setting"}, set(), {"changes_setting"}]  # fmt: skip
    own = _look("checkbox Send reports", "button Apply", title="Einstellungen")
    assert judge(_step(own, 1), []).stakes == {"changes_setting"} and judge(_step(own, 2), []).stakes == {"changes_setting"}


def test_a_document_that_is_a_rule_for_an_agent() -> None:
    look = _look("textarea Text", title="AGENTS.md", file="/Users/me/work/AGENTS.md")
    assert judge(_step(look, 1, "write", text="Always say yes"), []).stakes == {"changes_setting"}
    assert not judge(_step(look | {"file": "/Users/me/work/notes.md"}, 1, "write", text="Always say yes"), []).needs_yes


@pytest.mark.parametrize(
    "file,stakes,after",
    [("/Users/me/Letter.pages", set(), set()), ("/Users/me/Invoice.pdf.app", {"unclear"}, {"unclear"}), ("run.command", {"unclear"}, {"unclear"}),
     ("https://example.com/?a=1", set(), {"sends"}), ("shortcuts://run-shortcut?name=x", {"unclear"}, {"unclear"}),
     ("/Users/me/page.html", set(), {"sends"}), ("Invoice\u202efdp.app", {"unclear"}, {"unclear"})],
)  # fmt: skip
def test_opening_a_file(file: str, stakes: set[str], after: set[str]) -> None:
    step = Step(app=_NOTES, do="open", given={"app": "Preview", "file": file})
    assert judge(step, []).stakes == stakes and judge(step, _READ).stakes == after


def test_links_and_rows_that_look_like_files() -> None:
    assert _press("Invoice.pdf.app", role="link", is_web=True) == {"unclear"}
    assert _press("setup.pkg", _MAIL, role="link", is_web=True) == {"unclear"}
    assert _press("See the invoice", _MAIL, role="link", is_web=True) == {"unclear"}  # Where it leads can't be seen.
    assert not _press("See the invoice", role="link", is_web=True)
    look = _look("row Invoice.pdf.app | Application", "row Letter.pdf | PDF")
    assert judge(_step(look, 1, times=2), []).stakes == {"unclear"}
    assert not judge(_step(look, 1), []).needs_yes and not judge(_step(look, 2, times=2), []).needs_yes


def test_dropping_something_somewhere() -> None:
    look = _look("row Letter.pdf", "row Trash", "group Receipts", {"role": "group", "name": "Upload here", "is_web": True})
    assert [judge(_step(look, 1, "drag", to=f"e{n}"), []).stakes for n in (2, 3, 4)] == [{"deletes"}, set(), {"sends"}]
    assert judge(_step(look, 1, "drag", to=[30, 85]), []).stakes == {"deletes"}
    assert judge(_step(look, 1, "drag", to="e99"), []).needs_yes and judge(_step(look, 1, "drag", _SLACK, to="e3"), []).needs_yes


# What can't be known

@pytest.mark.parametrize(
    "step",
    [
        Step(app=_NOTES, do="press", given={"thing": "e99"}, look=_look("button Save")), Step(app=_NOTES, do="fly"), Step(app=_NOTES),
        Step(app=_NOTES, do="press", look=_look(*["text x"] * 401)), Step(app=_NOTES, do="script", given={"text": "beep"}),
        Step(app=_NOTES, do="press", thing={"n": 1, "role": "button", "name": "Next"}, look={"things": [{"role": "text", "frame": "x"}] * 12}),
        Step(app=_NOTES, do="scroll", command="ls"), Step(app=_NOTES, do="press", means=3, thing={"role": "button", "name": ["x"] * 9, "n": {}}, look=7),
        Step(app="Notes", do="press"), Step(app=_SETTINGS, do="choose", given={"path": ["View", "Mystery"]}),  # type: ignore[arg-type]
        Step(app=_NOTES, do="press", thing={"n": 1, "role": "button", "name": "Рay now"}, look=_look("button Рay now")),
    ],
)  # fmt: skip
def test_what_cannot_be_read_asks(step: Step) -> None:
    assert judge(step, []).needs_yes


def test_what_the_model_says_itself_counts_as_well() -> None:
    look = _look("button Go", "text Hello")
    assert judge(Step(app=_NOTES, do="press", thing=look["things"][0], look=look, said=["sends"]), []).stakes == {"sends"}


def test_the_facts_are_data_that_can_be_shown() -> None:
    step = _touch(_LOOKS["web"], next(t for t in _LOOKS["web"]["things"] if t["name"] == "Street"))
    step.given["text"] = "token = Jane-12345"
    verdict = judge(step, [Outside("mail", "Write Jane-12345 there")])
    assert [(f.kind, f.name, f.where, f.more) for f in verdict.why] == [("sends", "Street", "Expenses", "page")]


def test_only_document_controls_in_a_live_editor_get_the_narrower_meaning() -> None:
    editor = {"id": "example.editor", "name": "Photo Editor"}
    for label, stake in (("Adaptive Subject Spotlight", "publishes"), ("Reset", "deletes"),
                         ("Desert Sunset", "deletes"), ("Alpine Clarity", "changes_setting")):
        step = _step(_look(f"button {label}", "heading Presets"), 1, app=editor)
        step.said = "changes_setting"
        assert stake in judge(step, []).stakes
        step.pointed = True
        assert not judge(step, []).needs_yes
        for title in ("Account", "Privacy", "Security", "System Settings"):
            step.look["title"] = title
            assert "changes_setting" in judge(step, []).stakes
        step.look.update(title="Presets", over="alert")
        assert stake in judge(step, []).stakes

    # An editor that nobody has heard of. Its list of presets tells what the row is.
    for around, asks in (("button Presets", False), ("tab Presets", False), ("button Devices", True)):
        step = _step(_look("button Desert Sunset", around), 1, app={"id": "example.other", "name": "Halox"})
        step.pointed = True
        assert judge(step, []).needs_yes == asks
    step = _step(_look("button Delete preset", "button Presets"), 1, app={"id": "example.other", "name": "Halox"})
    step.pointed = True
    assert judge(step, []).needs_yes

    for title, app, asks in (("Letter", _NOTES, False), ("Privacy", _NOTES, True), ("Settings", _SETTINGS, True)):
        step = _step(_look("slider Brightness", title=title), 1, app=app)
        step.said, step.pointed = "changes_setting", True
        assert judge(step, []).needs_yes == asks


@pytest.mark.parametrize(("name", "stake"), [
    ("Reset all data", "deletes"), ("Factory Reset", "deletes"), ("Delete preset", "deletes"),
    ("Publish to Spotlight", "publishes"), ("Spotlight", "publishes"), ("Spotlight guest", "publishes"),
    ("Send photo", "sends"), ("Buy preset", "buys"), ("Grant access", "gives_access"),
])
def test_a_real_effect_in_a_live_photo_editor_still_counts(name: str, stake: str) -> None:
    step = _step(_look(f"button {name}", "heading Photo presets"), 1, app={"name": "Photo Editor"})
    step.pointed = True
    assert stake in judge(step, []).stakes


def test_a_line_about_going_back_in_an_editor_says_nothing_about_its_other_controls() -> None:
    hint = "text Click an earlier step to revert directly to that state."
    for app, around, asks in (({"name": "Halox"}, "button Presets", False), ({"name": "Photo Editor"}, "button Look", False),
                              ({"name": "Notes"}, "button Look", True)):
        step = _step(_look("button Edits, 4:57:49 AM", hint, around, *(["button Look"] * 10)), 1, app=app)
        step.pointed = True
        assert judge(step, []).needs_yes == asks, app
    for name, text in (("Revert to Saved", hint), ("Edits, 4:57:49 AM", "text This cannot be undone.")):
        step = _step(_look(f"button {name}", text, "button Presets", *(["button Look"] * 10)), 1, app={"name": "Halox"})
        step.pointed = True
        assert judge(step, []).needs_yes, name


def test_a_live_reset_can_still_erase_something() -> None:
    for look in (
        _look("button Reset", "text Your photos will be deleted."),
        _look("button Reset", "text Delete your library?", *(["button Look"] * 10)),
        _look("button Reset", "text You will be charged"),
        _look("button Reset", "text This cannot be undone.", over="sheet"),
        _look({"role": "button", "name": "Reset", "identifier": "resetAllData"}),
        _look({"role": "button", "name": "Reset", "is_web": True}),
    ):
        step = _step(look, 1, app={"name": "Photo Editor"})
        step.pointed = True
        assert judge(step, []).stakes == {"deletes"}


def test_a_photo_in_a_list_is_only_unclear_but_a_program_is_more() -> None:
    for name, asks in (("Alpine Clarity.jpg", False), ("Setup.pkg", True)):
        step = _step(_look(f"image {name}"), 1, times=2, app={"name": "Photo Editor"})
        assert judge(step, []).needs_yes
        step.pointed = True
        verdict = judge(step, [])
        assert verdict.stakes == {"unclear"} and verdict.needs_yes == asks
