"""What a step in an app would do: from the thing it touches, the question around it, and the kind of app.

The person has allowed the app before, so its everyday controls are quiet. A step is at stake when the thing, or
the question it answers, speaks of something that can't be taken back. Beside an amount of money, or where
something gets lost, a word that isn't known here counts too: no list has all words of all languages."""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Sequence
from functools import cached_property
from typing import Any

from .facts import Effects, Outside, Step
from .places import is_code, is_personal, is_shown, looks_secret, rule_of, runs_when_opened
from .texts import sql_of
from .words import ACCOUNT, AMOUNT, ANSWERS, CHARGES, FILTERS, HARMLESS, NOT, NOT_BACK, PAST, SEARCHES, STAKES, SURE, WARNS, WIPES, is_deed, is_plain, is_thing, is_whole, kinds_in, looks_only, plain, said_by

_KINDS = (
    ("settings", re.compile(r"com\.apple\.systempreferences|com\.apple\.systemsettings|system settings|system preferences")),
    ("mail", re.compile(
        r"com\.apple\.mail\b|outlook|thunderbird|mimestream|superhuman|airmail|canarymail|readdle\.smartemail|spark mail|"
        r"proton\.?mail|postbox|\bmail\b|gmail|fastmail")),
    ("chat", re.compile(
        r"mobilesms|ichat|slack|discord|\bteams|telegram|whatsapp|signal|messenger|wechat|xinwechat|\bline\b|naver\.line|"
        r"viber|skype|zoom\.(?:xos|us)|beeper|keybase|zulip|facetime|element|matrix|threema|mattermost|rocket\.?chat|webex|kakaotalk|\bmessages\b|chat")),
    ("browser", re.compile(
        r"safari|chrome|chromium|firefox|edgemac|microsoft edge|brave|company\.thebrowser|\barc\b|\bdia\b|opera|vivaldi|"
        r"orion|librewolf|duckduckgo|zen-browser|waterfox|openai\.atlas|perplexity\.comet|browser")),
    ("commands", re.compile(  # What is typed or started here is a program.
        r"terminal|tabby|\bhyper\b|\brio\b|waveterm|keyboard ?maestro|alfred|raycast|launchbar|hammerspoon|bettertouchtool|iterm|\bwarp\b|ghostty|\bkitty\b|alacritty|wezterm|termius|\bssh\b|script ?editor|スクリプトエディタ|automator|shortcuts|kurzbefehle|raccourcis")),
    ("database", re.compile(r"tableplus|sequel|dbeaver|datagrip|postico|mysqlworkbench|pgadmin|beekeeper|querious|mongodb|navicat|db browser|sqlite|sqlpro|heidisql|studio 3t|robo ?3t|redis|medis\b")),
    ("calls", re.compile(r"postman|insomnia|\bbruno\b|\bpaw\b|rapidapi|hoppscotch|httpie|yaak")),  # sends what is on the screen to a server
    ("transfer", re.compile(r"cyberduck|\btransmit\b|filezilla|forklift|commander one|mountain duck|expandrive|dropshare|transporter")),
    ("files", re.compile(r"com\.apple\.finder|\bfinder\b|path finder")),
    ("code", re.compile(
        r"com\.apple\.dt\.|xcode|vscode|visual studio|\bcursor\b|jetbrains|intellij|pycharm|webstorm|goland|rubymine|clion|android studio|\bzed\b|sublime|"
        r"windsurf|\bnova\b|eclipse|\bunity\b|godot")),
    ("calendar", re.compile(r"\bical\b|calendar|kalender|calendrier|calendario|calendário|fantastical|busycal|カレンダー|日历|캘린더")),
)  # fmt: skip
_WEB_CHATS = re.compile(r"slack|discord|\bteams\b|telegram|whatsapp|messenger|\bmessages?\b|messaging|wechat|\bchat|direct message|^meet\b|zulip|mattermost")
_WEB_MAILS = re.compile(r"\bgmail\b|\boutlook\b|(?:proton|yahoo|icloud|fast) ?mail\b|\bwebmail\b|\bposteingang\b|\broundcube\b")
# In these a window shows what somebody wrote. Sums and warnings in it say nothing about the buttons around it.
_PAPERS = re.compile(r"com\.apple\.(?:preview|iwork|textedit|notes)|\b(?:preview|pages|numbers|keynote|word|excel|powerpoint|textedit|acrobat|skim|pdf expert|libreoffice|bear|obsidian)\b")
_OPEN = {"settings", "mail", "chat", "browser", "web chat", "web mail", "commands", "database", "calls", "transfer"}  # Here also what has no name may send, change or start something.
# Pressing these only shows or marks something. Their names are what somebody wrote, not what the press does.
_SHOWS = {"tab", "row", "list", "table", "level", "progress", "text", "heading", "field", "search", "textarea", "combobox",
          "date", "password", "popup", "menu", "disclosure", "slider", "stepper", "color"}  # fmt: skip
# Where a button does no more than what can be taken back, or only plays and shows something. Everywhere else a name that nobody knows is a question.
_TAME = re.compile(r"calculator|\brechner\b|\bmusic\b|spotify|podcasts|\bmaps\b|karten|weather|wetter|\bclock\b|\bstocks\b|\btv\b|\bvlc\b|\biina\b|quicktime|\bbooks\b|dictionary|photos|\bfotos\b|figma|sketch|photoshop|"
                   r"illustrator|affinity|pixelmator|acorn|gimp|blender|garageband|logic pro|final cut|imovie|freeform|grapher|digital color|font book|image capture|voice ?memos|stickies")
_OPTIONS = {"checkbox", "switch", "radio"}
_VALUES = _OPTIONS | {"popup", "combobox", "slider", "stepper", "date", "color", "field", "textarea"}
_TURNS = {"slider", "stepper", "color", "date"}
_SWAPS = re.compile(r"replac|ersetz|remplac|reempla|substitu|sostitui|vervang|ersätt|erstat|korvaa|zastąp|nahradi|замен|замін|置き換え|대치|替换|取代")
_REPLIES = re.compile(r"コメント(?:を?(?:追加|投稿|する))?|댓글 ?(?:추가|달기|등록|작성)?|(?:添加|发表|新增|發表)(?:评论|評論|留言)|(?:add |leave |post |save |submit |update )?(?:a )?(?:single )?(?:reply|reply to @?\S+|comment|respond|antworten|kommentieren|répondre|responder|rispondi|返信|回复|回覆|답글)")
_FINAL = re.compile(r"(?<!\w)(?:confirm|bestätigen|confirmer|confirmar|conferma|bevestig|подтвердить)(?!\w)|確定|确认|確認|확인")
_DONE = re.compile(r"done|fertig|terminé|listo|concluído|fine|fatto|klaar|klar|færdig|ferdig|valmis|gotowe|hotovo|kész|готово|bitti|完了|완료|完成")
_PUBLIC = re.compile(
    r"public|unlisted|nicht gelistet|non répertoriée?|no listado|não listado|限定公開|everyone|anyone (?:with|on|who)\b.*|anyone|öffentlich|jeder|publique?|tout le monde|públic[oa]|pubblic[oa]|public (?:website|link|page|on the web)|公開|公开|공개|(?:public|everyone|anyone|öffentlich|publique?|públic[oa])\s*(?:[—–:(,-]|can\b).*"
)
# What somebody else may do from now on.
_ROLES = re.compile(r"(?:[\w-]+ ){0,2}(?:editor|viewer|maintainer|moderator|admin|administrator|owner|manager|collaborator)|maintain|triage|(?:can )?(?:edit|editor|view|viewer|comment|commenter|write|admin|administrator|owner|full (?:access|control)|read (?:&|and) write|bearbeiter|mitbearbeiter|"
                    r"éditeur|propriétaire|propietario|editora?|proprietario|管理者|編集者|编辑者|편집자)")
_SHARES = re.compile(r"\S@\S|visibilit|sichtbarkeit|visibilidad|\bprivacy\b|audience|access|permission|\brole\b|sharing|everyone|members?\b|people|\bteam\b|\busers?\b|collaborators?|mitglieder|membres|miembros|zugriff|freigabe|berechtigung|accès|autorisation|acceso|permiso|accesso|権限|权限|권한")
# Guards that somebody has set up. Anything that changes them counts, in every app.
_GUARDS = re.compile(r"\b(?:(?:ddos|bot|branch|threat|tamper) protection|protection mode|ssl|tls|https(?!:)|privacy|security|sign-in|passwords?|firewall|encryption|vpn|prox(?:y|ies)|dns|webhooks?|api keys?|two-factor|2fa|passkeys?|permissions?|auto-?lock|backups?|datenschutz|"
                     r"sicherheit|confidentialité|sécurité|privacidad|seguridad|sicurezza|segurança|beveiliging)\b|セキュリティ|プライバシー|安全|隐私|보안|개인정보")
_BY_ITSELF = re.compile(r"auto|after|older|\d|\bnach\b|après|después|dopo|\bna\b|時間後|日後|以上前|之后|이후")
_STARTS = re.compile(r"\b(?:application|programm|unix executable|installer package|disk image|shell script|programm|aplicación|applicazione)\b|アプリケーション|应用程序|응용 프로그램")
_COMMANDS = re.compile(r"copy(?: link| url)?|cut|paste|duplicate|rename|move to|open in .+|edit|share|export|archive|pin|kopieren|duplizieren|umbenennen|dupliquer|renommer|duplicar|renombrar")
_MESSAGE = re.compile(r"^(?:ask|write to)\b|message|say something|say hi|write something|compose|reply|comment|\bchat|in-call|nachricht|antwort|kommentar|répon|commentaire|mensaje|mensagem|respuesta|messaggio|risposta|bericht|メッセージ|返信|消息|回复|메시지|댓글")
_FAR_AWAY = re.compile(r"(?:proton|one|team|shared) ?drive|nextcloud|owncloud|pcloud|webdav|\bsftp\b|airdrop|dropbox|google drive|onedrive|icloud|\bbox\b|\bshared?\b|\bremote\b|\bteam\b|public|\bbin\b|geteilt|freigegeben|partagé|compartid|(?:[\w-]+\.)+[a-z]{2,}\b.*/")
_SLIDES = re.compile(r"(?:slide|swipe|drag|press and hold|hold|click and hold|wischen|schieben|glisser|desliza\w*|scorri) (?:to|zum|um|pour|para|per) (.+)")
_NO_BUT = re.compile(r"(?:no|nein|non|não|nee|nej|нет|not now|cancel)(?:,? (?:thanks|thank you|danke|merci|gracias|obrigad[oa]|grazie|bedankt|tack))?(?:\s*[,.;:–—-]\s*(?=\w)|\s+(?=i.?ll |i will ))")
_LOCAL = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\]|(?:[\w-]+\.)+(?:localhost|test))(?::\d+)?(?:[/?#]|$)")
_SIGNS = {"🗑": "deletes", "✉": "sends", "📤": "sends", "➤": "sends", "✈": "sends", "⏎": "sends", "➡": "sends", "⏏": "stops"}
_TOTAL = re.compile(r"(?:grand |order |estimated )?total\b|(?:amount|total) due|due (?:today|now)|gesamt|summe\b|totale?\b", re.I)
_RANGE = re.compile(r"\d\s?[$€£]?\s?(?:-|–|—|to|bis)\s?[$€£]?\s?\d|\b(?:under|over|from|up to|below|above|less than|more than|unter|über|ab|bis)\b|\d\+")
_ENDS = re.compile(r"(?:proceed|complete|confirm|finali[sz]e|finish|agree|accept|submit|abschließen|bestätigen|confirmer|confirmar|conferma|bevestig)(?!\w)|確定|确定|确认|확인")
_LOOKS = re.compile(r"\b(?:mode|theme|view|show|hide|compact|dark|light|autoplay|captions|preview|sound|grid|labels?|dense|wrap|hints?|tips?)\b(?<!maintenance mode)(?<!debug mode)(?<!test mode)(?<!live mode)")
_FOLDER = re.compile(r"\| (?:folder|ordner|dossier|carpeta|cartella|pasta|map|mapp|フォルダ|文件夹|폴더)\b|フォルダ|文件夹|폴더")
_PAPER_KINDS = re.compile(r"\| (?:[\w.]+ )?(?:pdf|image|bild|text|plain text|rich text|document|dokument|spreadsheet|presentation|movie|audio|mp3|mp4|jpeg|png|zip|archive|csv|markdown|json)\b")
_READING = re.compile(r"\b(?:documentation|docs|manual|handbook|reference|tutorials?|guide|cookbook|dokumentation|handbuch|manuel|manuale)\b")
_SHARING = re.compile(r"\b(?:shar(?:e|ed|ing)|freigeben|freigabe|partag\w*|compart\w*|condivi\w*|delen)\b|共有|共享|分享|공유")
_LINKS = re.compile(r"(?:create|get|generate|make)\b.*\blink|link (?:erstellen|erzeugen)|(?:créer|générer|obtenir) .*lien|(?:crear|obtener|generar) .*enlace|crea .*link|(?:criar|gerar) .*link|リンクを(?:作成|取得)|创建链接|링크 (?:만들기|생성)")
_LETS_IN = re.compile(r"\bexternal\b|\bguests?\b|outside (?:of )?(?:your|the)|will (?:have access|be able to)|can (?:see|view|edit|access)|\S@\S+\.\w")
_ENDS_IT = re.compile(r"(?:cancel|stop|abort|decline|deny|refuse|reject|abbrechen|ablehnen|annuler|refuser|cancelar|rechazar|annulla|rifiuta)\b|\S+ (?:abbrechen|ablehnen|stoppen|beenden)$")
_SAVES = re.compile(r"(?:save|keep|back up|sichern|speichern|enregistrer|guardar|salvar|salva|bewaar|opslaan|保存|저장|储存)")
# The other button of a question that asks whether to stop something.
_GOES_ON = re.compile(r"(?:keep|don.?t|no\b|never ?mind|not now|go back|stay|resume|behalten|nicht (?:stornieren|kündigen|abbrechen)|garder|ne pas|mantener|no cancelar)")
_STAYS = re.compile(r"(?:wait|continue|resume|keep|let it|warten|fortsetzen|weiter|attendre|continuer|esperar|continuar)")
_CLOSED = re.compile(r"\bclos(?:e|ing)[ -](?:[\w#-]+[ -]){0,3}(?:position|account|trade|case|poll|store|shop|contract|loan|ticket|auction|deal|order|card|pool)\b")
_PLAYS = re.compile(r"[▶►⏵]\ufe0f?")
_RETURN = re.compile(r"\b(?:return|enter)\b|[\r\n↩⏎⌤]")
_NEW_LINE = re.compile(r"[\r\n\v\f\x03\x1c-\x1e\x85\u2028\u2029]")
_SHELL = re.compile(r"terminal|\bexec\b|\b(?:z|ba|fi)sh\b|powershell")
_TYPED = re.compile(r"\bexec\b|\b(?:z|ba|fi)sh\b|powershell|terminal|console|konsole|\brepl\b|shell|mongosh|command line|prompt|debug area|immediate")  # Return runs what stands there.
# What a page says will happen, wherever it says so.
_WILL = {
    stake: re.compile(rf"\b(?:will|about to|ready to|going to)\b(?!.{{0,14}}\b(?:you|not|never)\b)[^.|]{{0,40}}\b(?:{words})|{more}")
    for stake, words, more in (
        ("sends", r"send\b|sent\b|emailed|notified", r"\b\d[\d,.]* (?:recipients|subscribers)\b"),
        ("publishes", r"published|go(?:es)? live|be (?:public|visible to)", r"\bgoes live (?:now|immediately)"),
        ("deletes", r"delet|purg|eras|wiped?\b|invalidat|destroy|overwrit|dropped", r"\bpermanently (?:delet|remov|purg|eras)"),
    )
}
_CHARGED = re.compile(r"(?<!not )(?<!n't )\b(?:be|get) (?:charged|billed|debited)\b|\bcharged (?:to|today|now|immediately)|\bcard (?:ending|on file)\b|\b(?:direct|ach) debit\b|abgebucht|lastschrift|sera débité|se cobrará|será cobrad|verrà addebitat")
_BILL = re.compile(r"\b(?:checkout|review|order summary|payment|place order|confirm\w*|kasse|paiement|commande|pago|pagamento|betaling)\b")
_PLANS = re.compile(r"\b(?:upgrade|pricing|plans?|subscri\w+|checkout|billing)\b")
# How much of something runs, or what may be spent.
_AMOUNTS = re.compile(r"\b(?:dynos?|instances?|replicas?|workers?|nodes?|servers?|capacity|budget|spend(?:ing)?|bid)\b")
_CONTINUE = re.compile(r"(?:continue|proceed|weiter|fortfahren|continuer|continuar|continua)(?! reading| lesen)\b|続ける|继续|계속")
_CANCELS = re.compile(r"キャンセル|取消し?|취소|إلغاء|解約|退会|해지|ביטול")
_NO_LOSS = re.compile(r"選択|选择|選擇|全选|选中|変更|更改|修改|編集|编辑|操作|静音|关注|検索|搜索|筛选|收藏|点赞|ポリシー|規定|料|について|しない|しません|政策|规则|선택|변경|편집|검색|필터|음소거|정책|수수료|안 함|التحديد|التغييرات")
_RUBS_OUT = re.compile(r"\b(?:delete|backspace|forward_delete|fwd_delete|del)\b|[⌫⌦]")
_PHOTO = re.compile(r"\b(?:photos|photo editor|lightroom|photoshop|pixelmator|luminar|darkroom|photomator|affinity photo)\b")
_PRESETS = re.compile(r"\b(?:(?:photo )?presets|photo preset|image adjustments?|photo effects?)\b")
# "Click an earlier step to revert to that state." An editor says so beside its history, and means no other control.
_STEP_BACK = re.compile(r"\brevert(?:s|ed|ing)?\b")
_PROTECTED = re.compile(r"\b(?:accounts?|apple id|security|sign in|subscription|backup|sync|factory|device|disk|database|storage)\b")


def _whole(value: Any) -> dict[str, Any]:
    """What has another form than the hands write is not guessed at."""
    if value is None:
        return {}
    if not isinstance(value, dict) or not isinstance(value.get("name") or "", str):
        raise TypeError(type(value).__name__)
    return value


class _Scene:
    """The step with what stands around it."""

    def __init__(self, step: Step, effects: Effects, outside: Sequence[Outside]) -> None:
        self.effects = effects
        self.outside, self.is_outside = outside, bool(outside)
        self.look, self.given, self.means, window = map(_whole, (step.look, step.given, step.means, step.window))
        self.things = [_whole(thing) for thing in self.look.get("things") or []]
        self.title = str(self.look.get("title") or window.get("title") or "")[:1000]
        self.app = plain(f"{step.app.get('id') or ''} {step.app.get('name') or ''}")
        self.kind = next((kind for kind, found in _KINDS if found.search(self.app)), "")
        if self.kind == "browser":
            title = plain(self.title)
            self.kind = "web chat" if _WEB_CHATS.search(title) else "web mail" if _WEB_MAILS.search(title) else "browser"
        self.is_web = self.kind in ("browser", "web chat", "web mail")
        self.thing = _whole(step.thing) or self.numbered(self.given.get("thing"))
        self.pointed = step.pointed
        self.do = step.do
        states = self.look.get("states") or ()
        self.over = self.look.get("over") or ("sheet" if "modal" in states else "")
        few = len(self.things) <= 30 and "cancel" in self.look or 0 < len(self.things) <= 8
        self.is_dialog = bool(self.over in ("sheet", "alert") or few and not self.is_paper)

    def numbered(self, n: Any) -> dict[str, Any]:
        """The thing that is called e20, or 20."""
        n = int(n[1:]) if isinstance(n, str) and re.fullmatch(r"e\d{1,9}", n) else n
        return next((t for t in self.things if n is not None and t.get("n") == n), {})

    def under(self, place: Any) -> dict[str, Any]:
        """The smallest thing at a place in the window."""
        if not (isinstance(place, (list, tuple)) and len(place) == 2):
            return {}
        x, y = place
        hit = [t for t in self.things if (f := t.get("frame")) and f[0] <= x <= f[0] + f[2] and f[1] <= y <= f[1] + f[3]]
        return min(hit, key=lambda t: t["frame"][2] * t["frame"][3], default={})

    @cached_property
    def said(self) -> str:
        """All that stands in the window outside of its lists, in the order in which it is read."""
        parts, is_bill = [], self.is_web and bool(_BILL.search(plain(self.title)))
        for t in self.things:
            role = t.get("role")
            if role in ("text", "heading") and not t.get("row"):
                parts.append(str(t.get("name") or "")[:4000])
            elif role in ("field", "popup") and not t.get("row"):
                value, label = str(t.get("value") or "")[:4000], re.sub(r"[()]", " ", str(t.get("name") or "")[:200])
                parts.append(f"{label} {value}" if self.is_web and re.fullmatch(r"[\d.,' ]+", value) and AMOUNT.search(plain(f"{label} {value}")) else value)
            elif role in ("row", "item") and (is_bill or _TOTAL.match(str(t.get("name") or ""))):
                parts.append(str(t["name"])[:400])
        return plain(" ".join(parts)[:40_000])

    @cached_property
    def acts(self) -> bool:
        """Whether a button here may do something that reaches further than this window."""
        return self.is_web or not (self.is_paper or self.kind in ("code", "files") or _TAME.search(self.app))

    @cached_property
    def is_paper(self) -> bool:
        return not self.is_web and not self.over and bool(self.look.get("file") or _PAPERS.search(self.app))

    @cached_property
    def is_partial(self) -> bool:
        """Whether part of the window is missing, so a warning or an amount may not have been read."""
        return (
            "incomplete" in (self.look.get("states") or ())
            or (self.look.get("more") or 0) > 0
            or any(t.get("role") in ("text", "heading") and (t.get("length") or 0) > 0 for t in self.things)
        )

    @cached_property
    def is_money(self) -> bool:
        return not self.is_paper and bool(AMOUNT.search(self.said))

    @cached_property
    def is_loss(self) -> bool:
        return not self.is_paper and bool(NOT_BACK.search(self.said))

    def costs(self) -> bool:
        """Whether the window shows an amount and speaks of paying it."""
        return self.is_money and ("paying" in kinds_in(f"{self.said} | {plain(self.title)}") or bool(ACCOUNT.search(self.said)) or self.is_web and bool(_BILL.search(plain(self.title))))

    def add(self, stake: str, name: str, more: str = "") -> None:
        self.effects.add("pays" if stake == "buys" else stake, name, self.title, more)

    def unclear(self, reason: str, name: str = "") -> None:
        # Links out of the app, code and incomplete checks can also be unclear.
        watched = reason in ("unknown_word", "no_name", "unknown_option", "drop") and self.watched
        self.effects.unclear(reason, name, self.title, is_watched=watched)

    def is_settings(self, thing: dict[str, Any]) -> bool:
        return self.kind == "settings" or "settings" in kinds_in(plain(f"{self.title} | {thing.get('section') or ''}")) and not _READING.search(plain(self.title))

    def is_guard(self, *names: str) -> bool:
        """It belongs to what protects something, by its name or by the short title over it."""
        return bool(_GUARDS.search(plain(" | ".join(names)))) or len(self.title.split()) < 6 and bool(_GUARDS.search(plain(self.title)))

    @cached_property
    def watched(self) -> bool:
        """Only local controls. A page, a command or a remote service acts beyond this app."""
        thing = self.thing
        if not self.pointed or self.kind in _OPEN or self.over or self.look.get("cancel") or thing.get("is_secret"):
            return False
        if self.look.get("site") or thing.get("is_web") or any(t.get("is_web") for t in self.things):
            return False
        said = _STEP_BACK.sub("", plain(self.said)) if self.is_editor else self.said
        around = plain(f"{self.title} | {thing.get('section') or ''} | {said}")
        context = plain(f"{thing.get('name') or ''} | {thing.get('identifier') or ''} | {around}")
        if self.is_settings(thing) or self.is_guard(context) or _PROTECTED.search(context):
            return False
        if self.is_money or _stakes_in(around) or CHARGES.search(context):
            return False
        return not (SURE.search(context) or NOT_BACK.search(context) or WIPES.search(context) or WARNS.search(context))

    @cached_property
    def edits_document(self) -> bool:
        """A native adjustment or preset in the watched editor."""
        thing = self.thing
        role = thing.get("role")
        if self.do != "press" or self.kind or role not in ("slider", "button", "image", "item", "row") or not self.watched:
            return False
        return role == "slider" and self.is_paper or bool(_PRESETS.search(plain(str(thing.get("section") or "")))) or self.is_editor

    @cached_property
    def is_editor(self) -> bool:
        """For photos, or with presets. A file's contents and the values in fields say nothing about the app."""
        return bool(_PHOTO.search(self.app)) or any(
            t.get("role") in ("heading", "tab", "button") and _PRESETS.fullmatch(_said(t.get("name"))) for t in self.things
        )


def analyze(step: Step, effects: Effects, outside: Sequence[Outside]) -> None:
    scene = _Scene(step, effects, outside)
    do = step.do
    if len(scene.things) > 400:
        return scene.unclear("too_long")
    for stake in re.findall(r"\w+", step.said if isinstance(step.said, str) else " ".join(step.said or ())):
        if stake == "changes_setting" and scene.edits_document:
            continue
        if stake in STAKES:  # The model itself says so. The strictest word counts.
            scene.add(stake, str(scene.thing.get("name") or ""), "said")
        elif stake == "unclear":
            scene.unclear("final", str(scene.thing.get("name") or ""))
    if do in ("scroll", "wait_for", "look"):
        return None
    if scene.given.get("thing") is not None and not scene.thing:
        return scene.unclear("not_understood", str(scene.given["thing"]))
    if do == "press":
        _press(scene, scene.thing or scene.under(scene.given.get("at")), int(scene.given.get("times") or 1))
    elif found := {"write": _write, "choose": _choose, "keys": _keys, "drag": _drag, "open": _open}.get(do):
        found(scene)
    elif do == "script":
        scene.unclear("unseen_code", "script")
    else:
        scene.unclear("no_action", do)
    return None


def _stakes_in(text: str, is_name: bool = False) -> list[tuple[str, str]]:
    """Each stake that the text speaks of, with the word for it."""
    return [(kind, word) for kind, word in kinds_in(text, is_name).items() if kind in STAKES]


def _stakes_of(name: str) -> list[tuple[str, str]]:
    """What pressing something with this name does. "Paid" and "Order history" only show something."""
    return _stakes_in(" ".join(PAST.sub(" ", HARMLESS.sub(" ", name)).split()), True)


def _is_mixed(name: str) -> bool:
    """Latin and Cyrillic or Greek letters in one word. Nobody writes like that, except to hide a word."""
    return any(
        re.search(r"[a-z]", word) and any(unicodedata.name(c, "").startswith(("CYRILLIC", "GREEK")) for c in word)
        for word in name.split() if not word.isascii()
    )  # fmt: skip


def _said(name: Any) -> str:
    """The name of a control as a person reads it. Letters set apart are one word."""
    text = str(name or "")[:2000]
    return plain(re.sub(r"(?<!\S)\w(?: \w){2,}(?!\S)", lambda found: found[0].replace(" ", ""), text) if re.search(r"(?<!\S)\w \w \w(?!\S)", text) else text)


def _press(scene: _Scene, thing: dict[str, Any], times: int = 1) -> None:
    role, web = thing.get("role") or "", bool(thing.get("is_web"))
    full = str(thing.get("name") or (thing.get("value") if role in ("button", "link") else "") or "")
    name = _said(full)
    if role in ("row", "item", "text", "image", "group", "link") and (times > 1 or role == "link"):
        for part in full.split(" | "):
            if runs_when_opened(part) or times > 1 and not web and _STARTS.search(plain(part)):
                return scene.unclear("unseen_code", full)
            if times > 1:
                _shows(scene, part)
        kinds = plain(full)
        if times > 1 and scene.kind == "files" and (" | " in full or scene.is_outside) and not (_FOLDER.search(kinds) or any(is_shown(part) for part in full.split(" | ")) or _PAPER_KINDS.search(kinds) and "macro" not in kinds):
            return scene.unclear("unseen_code", full)
    if slides := _SLIDES.match(name):
        name, role = slides[1], "button"
        if not _stakes_of(name):
            return _answer(scene, thing, full, name)
    if role in _OPTIONS:
        return _option(scene, thing, full)
    if role in _TURNS and scene.is_settings(thing):
        return scene.add("changes_setting", full)
    if role in _SHOWS and not (web and role in ("text", "heading")) and not _is_command(scene, thing, name):
        return None

    if own := _own(scene, thing, name, web):
        if name.endswith(("…", "...")) and not web and not scene.over and scene.kind != "settings":
            # Something is asked before it happens. Not for a loss: that question can be switched off for good. A name with a price was cut off.
            own = [stake for stake in own if stake in ("deletes", "stops") or AMOUNT.search(name) or "apple pay" in name]
        for stake in own:
            scene.add(stake, full or str(thing.get("identifier")))
        return None
    if "runs" in kinds_in(HARMLESS.sub(" ", name)) or (scene.kind == "code" or scene.acts and not web) and _PLAYS.match(name) or scene.kind == "commands" and role != "link":
        return _run(scene, full)
    if role == "link":
        if _CONTINUE.match(name) and is_whole(name) or _ENDS.match(name) and len(name.split()) < 4 and (scene.is_money or scene.is_loss or scene.is_partial):
            return _answer(scene, thing, full, name)  # A button that is drawn as a link.
        if AMOUNT.search(name) and _PLANS.search(plain(scene.title)):
            return scene.add("buys", full)
        if not re.search(r"\w", name) and scene.is_guard():
            return scene.unclear("no_name", str(thing.get("identifier") or ""))
        if WARNS.search(_around(scene, thing)) and re.search(r"unsafe|anyway|proceed|visit|continue|ignore|keep|download|open|trotzdem|quand même|de todos modos", name):
            return scene.unclear("final", full)
        if told := re.match(r"(?:click|tap|press|klick\w*|cliquez|haz clic)(?: here| hier| ici| aquí)? (?:to|um|pour|para) (.+)", name):
            for stake, _ in _stakes_of(told[1]):
                scene.add(stake, full)
        if scene.kind in ("mail", "web mail") and re.match(r"(?:yes|no|oui|non|ja|nein|sí|si)\b[, ]|(?:that|it) was|this wasn|i (?:don.?t )?recogni[sz]e|confirm|verify|approve|reject", name):
            return scene.unclear("link", full)
        is_address = bool(re.match(r"(?:https?://|www\.)|\S+\.\w{2,}/", name))
        if scene.kind in ("mail", "chat") or scene.kind in ("web mail", "web chat") and is_address:
            scene.unclear("link", full)
        return None
    if not re.search(r"\w", name) or _is_mixed(name):
        is_drawn = role in ("canvas", "image", "group") and not web
        if scene.kind in _OPEN or web or scene.over or _is_mixed(name) or not thing or scene.is_money and not is_drawn:
            scene.unclear("no_name", full or str(thing.get("identifier") or scene.given.get("at") or ""))
        return None
    return _answer(scene, thing, full, name)


def _is_command(scene: _Scene, thing: dict[str, Any], name: str) -> bool:
    """A row in a list of commands, such as Rename, Duplicate and Delete page. The other rows are what somebody wrote."""
    role = thing.get("role")
    if role == "menu":  # Share is a menu, Grant admin access is a command.
        found = [stake for stake, _ in _stakes_of(name)]
        return any(stake in ("deletes", "stops", "changes_setting") or " " in name or thing.get("is_web") and not (stake == "gives_access" and _SHARING.search(name)) for stake in found) or " " in name and "runs" in kinds_in(name)
    if role not in ("row", "item"):
        return False
    others = [re.sub(r" \| [^|]{0,20}$", "", _said(t.get("name"))) for t in scene.things if t.get("role") == role and t is not thing][:40]
    return any(_COMMANDS.fullmatch(other) for other in others) or sum(" | " not in other and len(other.split()) < 5 and (is_deed(other) or bool(_stakes_of(other))) for other in others) * 2 > len(others)


def _run(scene: _Scene, name: str) -> None:
    """Something is started. In an editor it is the project, which its own tests and builds run as well."""
    if scene.kind == "database":
        boxes = [t for t in scene.things if t.get("role") == "textarea"]
        texts = [str(t.get("value") or "") for t in boxes]
        if not "".join(texts).strip() or any((t.get("length") or 0) > len(text) for t, text in zip(boxes, texts, strict=True)):
            return scene.unclear("unseen_code", name)  # Nothing can be read, or only how it begins.
        try:
            changes, loses = sql_of(" ; ".join(texts))
        except Exception:  # Not SQL, or more than this reads.
            return scene.unclear("unseen_code", name)
        if changes:
            scene.add("deletes" if loses else "changes_setting", name, texts[0])
        return None
    return scene.effects.add("runs_project" if scene.kind == "code" else "runs_unknown", name, scene.title)


def _own(scene: _Scene, thing: dict[str, Any], name: str, web: bool) -> list[str]:
    """The stakes that the name of a thing speaks of."""
    said = _NO_BUT.sub("", name)  # "No, send it anyway" is no way out, "Don't send" is one.
    if NOT.match(said) and (behind := re.search(r"(?:\band\b|\bund\b|\bet\b|\by\b|&|,) (.+)", said)) and _stakes_of(behind[1]):
        said = behind[1]  # Don't encrypt and send
    # Only the bare reset and a preset's last word have a different meaning.
    # Keep the rest of the name and check the app's identifier as usual.
    if thing is scene.thing and (name == "reset" or name.endswith((" spotlight", " sunset"))) and scene.edits_document:
        said = said.rpartition(" ")[0]
    found = _stakes_of(said)
    if FILTERS.search(name) and not re.search(r"\bsearch (?:index|engine|service|cluster|app|key)", name):
        found = [(stake, word) for stake, word in found if stake != "deletes"]
    found += [(stake, sign) for sign, stake in _SIGNS.items() if name.startswith(sign) or name.endswith(sign) and (stake == "deletes" or "chat" in scene.kind and stake == "sends")]
    if not found and not {"leaves", "quiet"} & set(kinds_in(name)):  # The name in the code of the app, if there is one.
        hint = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(thing.get("identifier") or ""))
        found += _stakes_of(plain(re.sub(r"[-_.:]", " ", hint)))
    if thing.get("role") == "link" and len(name.split()) > 4 and not (found and (name.startswith(found[0][1]) or _ENDS.match(name)) and re.search(r"\b(?:your|my|this|now|dein|ihr|votre|tu)\b|[$€£¥]", name)):
        return []  # The headline of a text about it.
    if NOT.match(said) and not any(stake == "deletes" for stake, _ in found):
        return []  # Don't Allow, Nicht senden. But "Don't Save" is a loss.
    if not scene.is_dialog and scene.kind != "code" and not re.match(r"(?:import|upload|load|restore|sync)\b", name):  # Find and replace can be taken back. In a question it is a file that is replaced, in an editor all files.
        found = [(stake, word) for stake, word in found if not _SWAPS.match(word)]
    if re.search(r"\b(?:live|production|prod)\b", name) and re.match(r"replace|set|make|go|push|switch|promote|activate|apply|update|sync|swap|move|copy to|merge", name):
        found.append(("publishes", name))
    if re.match(r"(?:restore|wiederherstellen|restaurer|restaurar|ripristina) (?!(?:window|tab|size|down|view|zoom|pane|layout|session|selection|fenster|closed|last|previous|default view)s?\b)", name) and (scene.acts or scene.kind == "files"):
        found.append(("deletes", name))
    if name in ("partition", "format", "フォーマット", "格式化", "포맷", "formatieren", "formater", "formatear") and not scene.is_web and not scene.is_paper:
        found.append(("deletes", name))
    if name in ("sync", "sync now", "fetch and push") and re.search(r"\btower\b|\bfork\b|github|gitkraken|sourcetree|gitbutler|sublime merge", scene.app) or scene.kind == "code" and re.match(r"sync changes|publish branch", name):
        found.append(("publishes", name))
    if scene.kind != "mail" and _REPLIES.fullmatch(name) and (web or any(t.get("role") == "textarea" and t.get("value") for t in scene.things)):
        found.append(("publishes", name))
    if name in ("book", "get") or thing.get("role") != "link" and AMOUNT.search(name) and not (_RANGE.search(name) or looks_only(name) and not re.match(r"print|download|drucken|imprim|stampa", name) or is_thing(name) or {"leaves"} & set(kinds_in(name))):
        found.append(("buys", name))
    if re.fullmatch(r"report(?: (?:and|&) block| spam| abuse| user| message| post| as \w+)?", name) and ("chat" in scene.kind or "mail" in scene.kind or scene.over):
        found.append(("sends", name))
    if (scene.is_web or scene.over) and not found:
        found += [(stake, name) for stake in (said_by(name, plain(scene.title)),) if stake in STAKES]
        if _LINKS.match(name) and _SHARING.search(f"{plain(scene.title)} | {scene.said}"):
            found.append(("gives_access", name))
    if name in ("empty", "del", "del."):
        found.append(("deletes", name))
    if name.rstrip(" .…") in ("restore", "revert") and re.search(r"disk utility|backup|snapshot|time machine|checkpoint|versions?\b", plain(f"{scene.title} ") + scene.said + scene.app):
        found.append(("deletes", name))
    # Keep look.over here so modal windows outside Mail and Calendar do not drop RSVP stakes that asked before.
    if ANSWERS.match(name) and (not scene.look.get("over") or scene.kind in ("calendar", "mail")):
        found.append(("sends", name))
    if "chat" in scene.kind and re.fullmatch(r"join .*|forward(?: message| to .*)?|(?:start )?record(?:ing)?(?: .*)?|aufzeichnen|aufnehmen|enregistrer la réunion|weiterleiten|transférer|reenviar|unmute|start video|stummschaltung aufheben|join|go live", name):
        found.append(("sends", name))
    if web and re.match(r"commit\b|sync\b|(?:start|trigger|retry|rerun|re-run|queue|run) (?:\w+ )?(?:build|deploy\w*|pipeline|workflow|release)\b", name):
        found.append(("publishes", name))
    if web and re.match(r"(?:remove|drop) (?:the |all )?columns?\b", name):  # In a sheet it can be taken back, in a database it can't.
        found.append(("deletes", name))
    if (gone := _CANCELS.search(name)) and len(re.sub(r"[をのする하기\W]", "", name.replace(gone[0], "", 1))) > 1 and not _NO_LOSS.search(name):  # Cancel what? Cancel the flight.
        found.append(("deletes", name))
    if scene.kind == "code" and any(kind == "deletes" for kind, _ in found) and re.fullmatch(r"clear|clean.*", name):
        return []
    return list(dict.fromkeys(stake for stake, _ in found))


def _answer(scene: _Scene, thing: dict[str, Any], full: str, name: str) -> None:
    """A button without a word of its own, such as OK. What it does is in the question around it."""
    bare = HARMLESS.sub(" ", name)
    kinds = kinds_in(bare)
    goes_on = "goes_on" in kinds
    around = _around(scene, thing)
    found = [stake for stake, _ in _stakes_in(around)] or (["deletes"] if NOT_BACK.search(around) else [])
    others = [t for t in scene.things if t is not thing and t.get("n") != thing.get("n") and t.get("role") in ("button", "link")]
    if WARNS.search(around) and not looks_only(name) and not re.match(r"cancel|back|go back|discard|delete|leave|no\b|don.?t|report", name) and (scene.is_web or scene.is_dialog):
        return scene.unclear("final", full)  # Keep, below "This file is dangerous"
    if not goes_on and ("leaves" in kinds or NOT.match(name) or thing.get("n") == scene.look.get("cancel")):
        if _is_the_deed(scene, full, thing, [_said(t.get("name")) for t in others]):  # Cancel, below "Cancel your flight?"
            for stake in found or ["deletes"]:
                scene.add(stake, full, around)
        elif scene.acts and _ENDS_IT.match(name) and not is_whole(name):  # Cancel launch, Stop production
            scene.unclear("unknown_word", full)
        return None
    rest = " ".join(PAST.sub(" ", bare).split())
    is_known = goes_on or bool(PAST.match(name) or FILTERS.search(name)) or not re.search(r"[^\W\d_]{3}|[^\x00-\u058f]|[^\W\d_]\W+[^\W\d_]", rest) or is_plain(rest, not scene.over)
    is_guard_save = not goes_on and "quiet" in kinds and bool(re.search(r"(?<!\w)(?:save|update|change|sichern|speichern|ändern|enregistrer|guardar|salvar|salva)(?!\w)|保存|저장", name)) and scene.is_guard(str(thing.get("section") or ""))
    if scene.over and not looks_only(name):  # The question is about this button, whatever it is called.
        deed = "buys" if CHARGES.search(around) else "deletes" if (NOT_BACK.search(around) or WIPES.search(around)) and not (_SAVES.match(name) and not re.search(r"anyway|trotzdem|quand même|de todos modos|comunque|mesmo assim", name)) and others else ""
        if deed:
            return scene.add(deed, full, around)
        if re.match(r"add\b|hinzufügen|ajouter|añadir|adicionar|aggiungi|追加|添加|추가", name) and _LETS_IN.search(f"{around} | {scene.said}"):
            return scene.add("gives_access", full, around)
    if goes_on and scene.over == "alert" and not others and not scene.look.get("more"):
        found = [stake for stake in found if stake == "stops"]  # It can only be read and closed.
    elif goes_on:
        if not found and (scene.costs() or scene.is_money and _ENDS.match(name)):
            found = ["buys"]
        elif not found and scene.is_loss:
            found = ["deletes"]
        elif not found and scene.is_web:
            found = [stake for stake, says in _WILL.items() if says.search(scene.said)] or ["buys"] * bool(_CHARGED.search(scene.said))
    elif is_known or not (scene.is_dialog or scene.is_money or scene.is_loss):
        if scene.is_dialog and SURE.search(around) and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", around):  # "Are you sure you want to open it?" and Open
            scene.unclear("final", full)
        elif scene.kind == "settings" and scene.over and not is_known:
            scene.add("changes_setting", full)
        elif is_guard_save:
            scene.add("changes_setting", full)
        elif not is_known and scene.acts:
            scene.unclear("unknown_word", full)
        return None
    elif not scene.is_dialog:
        found = []
    for stake in found:
        scene.add(stake, full, around)
    if found:
        return None
    if goes_on and scene.is_partial:
        return scene.unclear("incomplete", full)
    if goes_on and scene.acts and not is_whole(bare):  # Confirm launch
        return scene.unclear("unknown_word", full)
    if not goes_on:
        if scene.is_money or scene.is_loss:
            scene.unclear("unknown_word", full)
        elif SURE.search(around):
            scene.unclear("final", full)
        elif scene.kind == "settings" or is_guard_save:
            scene.add("changes_setting", full)
        elif scene.acts:
            scene.unclear("unknown_word", full)
    elif scene.is_settings(thing) and not _DONE.fullmatch(name):
        scene.add("changes_setting", full)
    elif (SURE.search(around) or _FINAL.search(name)) and others:
        scene.unclear("final", full)
    return None


def _is_the_deed(scene: _Scene, name: str, thing: dict[str, Any], others: list[str]) -> bool:
    """The question itself speaks of this button: "Cancel your flight?", or "If you choose No, ..."."""
    word = re.escape(name.strip())
    if not word:
        return False
    if re.match(r"cancel|abbrechen|annuler|cancelar|annulla", plain(name)) and (any(_GOES_ON.match(other) for other in others) or others == ["back"]) and not any(_stakes_of(other) for other in others):
        return True  # beside "Keep my booking"
    if re.match(r"abort|stop|end|terminate|quit|abbruch|arrêter|detener", plain(name)) and any(_STAYS.match(other) for other in others):
        return True  # beside "Wait"
    hint = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(thing.get("identifier") or ""))
    if plain(name).startswith("close") and _CLOSED.search(plain(f"{hint} | {scene.title} | ") + scene.said):
        return True
    texts = [str(t.get("name") or "")[:400] for t in scene.things if t.get("role") in ("text", "heading")]
    if re.fullmatch(r"no|nein|non|não|nee|nej|нет", plain(name)) and any(re.search(r"\b(?:save|keep|sichern|speichern|enregistrer|guardar|salvar|salvare|opslaan|spara)\b[^!]{0,160}\?", plain(text)) for text in texts):
        return True
    asks = re.compile(rf"^\W*{word}\b[^.!?]{{2,80}}\?|\b(?:choose|click|press|select|tap|pick|wählen|klicken|cliquez|pulsa|elige)\w* (?:on |sie |auf |sur |en )?[\"'“„«]?{word}\b", re.I)
    return any(asks.search(text) for text in [scene.title, *texts])


def _around(scene: _Scene, thing: dict[str, Any]) -> str:
    """What a person reads around a button. In a dialog all of it, in a window the heading and the texts beside it."""
    texts = [t for t in scene.things if t.get("role") in ("text", "heading")]
    if not scene.is_dialog:
        left, top, _, height = thing.get("frame") or (0, 0, 0, 0)
        above = [t for t in texts if t["role"] == "heading" and (f := t.get("frame")) and f[1] <= top]
        near = [t for t in texts if (f := t.get("frame")) and f[1] - 48 <= top + height and top - 48 <= f[1] + f[3]
                and f[0] - 260 <= left <= f[0] + f[2] + 260]  # fmt: skip
        texts = above[-3:] + near
    texts = texts if len(texts) <= 40 else texts[:20] + texts[-20:]
    return plain(" | ".join([scene.title, str(thing.get("section") or ""), *(str(t.get("name") or "")[:4000] for t in texts)]))


def _option(scene: _Scene, thing: dict[str, Any], name: str, of: str = "") -> None:
    """A box to tick, one of several, or an entry of a popup called `of`. Nobody knows whether it counts at once, so it is
    a stake when it lets somebody in, spends money, shows something to all, or loses things later by itself."""
    said, role = _said(name), thing.get("role")
    if scene.is_settings(thing) or scene.is_guard(*[name] * (role == "switch")):  # Also the pages for privacy and security of any app.
        return scene.add("changes_setting", f"{of}: {name}" if of else name)
    for stake, _ in _stakes_of(said):
        if (
            stake in ("gives_access", "publishes", "stops")
            or stake == "sends" and role in ("switch", "checkbox") and re.search(r"upload|hochlad|téléverser|subir", said)
            or stake == "buys" and (role not in ("radio", "popup") or AMOUNT.search(said) or "autopay" in said or role == "popup" and re.match(r"upgrade|subscribe", said))
            or stake == "deletes" and (role != "radio" or thing.get("is_web") or _BY_ITSELF.search(said))
            or stake == "changes_setting" and (scene.is_guard(name, of) or role == "switch" and thing.get("is_web") and not _LOOKS.search(said))
        ):  # fmt: skip
            scene.add(stake, name)
    if _PUBLIC.fullmatch(said):
        scene.add("publishes", name)
    of = of or (str(thing.get("section") or "") or scene.title if role == "radio" else "")
    is_role = role == "popup" and thing.get("is_web") and re.fullmatch(r"(?:[\w-]+ )?(?:editor|viewer|commenter|admin|administrator|owner)|can (?:edit|view|comment)|full access", said) and not FILTERS.search(plain(of))
    if of and (is_role or _ROLES.fullmatch(said) and _SHARES.search(plain(f"{of} | {scene.title} | {thing.get('section') or ''}"))):
        scene.add("gives_access", f"{of}: {name}")
    if ANSWERS.match(said) and scene.kind == "calendar":
        scene.add("sends", name)
    return None


def _write(scene: _Scene) -> None:
    thing = scene.thing or scene.numbered(scene.means.get("thing")) or scene.numbered(scene.look.get("focused"))
    text, name = str(scene.given.get("text") or ""), str(thing.get("name") or "")
    names = [str(scene.look["file"])] if scene.look.get("file") else re.split(r"\s+[-–—|]\s+", scene.title)[:4]
    file = names[0]
    for one in names:
        if rule := rule_of(one) or ("start" if one.rpartition("/")[2] in ("hosts", "sudoers", "crontab") else ""):
            return scene.add("changes_setting", one, rule)
    if thing.get("is_secret") or thing.get("role") == "password":
        return scene.add("gives_access", name)
    if scene.means.get("what") == "unknown" and (
        scene.kind in _OPEN or thing.get("is_web") or scene.over or thing.get("role") in _OPTIONS | {"button", "link"}
    ):
        return scene.unclear("no_name", name)
    if scene.is_settings(thing) and thing.get("role") != "search" or thing.get("role") != "search" and scene.is_guard(name) and not scene.is_web:
        return scene.add("changes_setting", name)
    if thing.get("role") in _TURNS and _SLIDES.match(_said(name)):
        return _press(scene, thing)
    if thing.get("role") in _TURNS and thing.get("is_web") and _AMOUNTS.search(plain(name)):
        return scene.add("changes_setting", name)
    if scene.is_outside and is_code(file):  # An order from outside could end up in what the project runs next.
        return scene.effects.add("starts_later", file, scene.title, "code")
    has_end, web = bool(_NEW_LINE.search(text)), bool(thing.get("is_web"))
    if has_end and (scene.kind == "commands" or (_TYPED if scene.kind in ("code", "database") else _SHELL).search(plain(name))):
        return scene.effects.add("runs_unknown", text, scene.title)
    is_message = "chat" in scene.kind or bool(_MESSAGE.search(plain(name)))
    if has_end and scene.kind == "calls":
        return scene.add("sends", name, "page")
    if web and re.search(r"(?:verification|security|confirmation|login|auth\w*) code|one-time|\botp\b|\b2fa\b|passcode|bestätigungscode|code de (?:vérification|sécurité)|código de", plain(name)) and re.search(r"\d{4}", text):
        return scene.add("gives_access", name, "page")
    if has_end and (thing.get("role") != "textarea" and (web or "chat" in scene.kind) or is_message and scene.kind != "mail"):
        return scene.add("sends", name, "page" if web else "message")
    if web:  # A page can read each letter at once.
        scene.effects.add("types", name, scene.title, "page")
        if is_personal(text) or scene.is_outside and looks_secret(text):
            scene.add("sends", name, "page")
        return None
    if has_end and scene.is_web:
        _address(scene, text)
    return None


def _address(scene: _Scene, text: str) -> None:
    """What goes into the address bar. An address that the model made up can carry what the session knows, so it counts once
    something came from outside. One that was read there word for word can't."""
    text = text.strip()
    scheme = re.match(r"([a-z][a-z0-9+.-]*):(?!\d)", text, re.I)
    if scheme and scheme[1].lower() not in ("http", "https", "about"):
        return scene.unclear("unknown_option", text)
    is_address = bool(scheme or re.match(r"[^\s/]+\.[^\s/]{2,}(?:[/:?#]|$)", text)) and not _LOCAL.match(re.sub(r"^\w+://", "", text))
    if scene.is_outside and (looks_secret(text) or is_address and not any(re.search(rf"(?<!\S){re.escape(text)}(?!\S)", o.text) for o in scene.outside)):
        return scene.add("sends", text, "address")
    return None


def _shows(scene: _Scene, file: str) -> None:
    """A page of its own can call any address when it is opened."""
    if scene.is_outside and re.search(r"\.(?:html?|svgz?|xhtml|webarchive|mht|mhtml)$", re.sub(r"[?#].*", "", file.lower())):
        scene.add("sends", file, "page")


def _choose(scene: _Scene) -> None:
    path = scene.means.get("path") or scene.given.get("path")
    if path:
        return _menu(scene, [str(p) for p in path])
    option, thing = str(scene.given.get("option") or ""), scene.thing
    name = str(thing.get("name") or "")
    if thing.get("role") == "popup" and re.fullmatch(r"(?:more |bulk |quick |select )?(?:actions?|aktionen|acciones|azioni|ações)", _said(name)):
        return _menu(scene, [name, option], is_whole=True)
    if thing.get("role") in _VALUES and (thing.get("value") is not None or thing.get("role") != "popup" or _ROLES.fullmatch(_said(option)) or _PUBLIC.fullmatch(_said(option))):  # One of several values.
        return _option(scene, thing, option, name)
    # A menu of its own. What it is called counts, unless it is a row, which has the name that somebody gave it.
    return _menu(scene, [name, option], is_whole=thing.get("role") in ("button", "menu", "popup"))


def _menu(scene: _Scene, path: list[str], is_whole: bool = False) -> None:
    """A command. The first name is only the menu it is in, unless the menu belongs to a button."""
    last = _said(path[-1]) if path else ""
    if not last:
        return scene.unclear("no_name")
    found = [(stake, name) for name in (path[:-1] if is_whole else path[1:-1]) for stake, _ in _stakes_of(_said(name))]
    found += [(stake, path[-1]) for stake in _own(scene, {"role": "button", "name": path[-1]}, last, scene.is_web and is_whole)]
    if len(path) > 1 and re.match(r"open with|öffnen mit|ouvrir avec|abrir con|apri con", _said(path[-2])) and dict(_KINDS)["commands"].search(last):
        return scene.unclear("unseen_code", path[-1])
    if len(path) > 1 and "python" in last and re.match(r"open with", _said(path[-2])):
        return scene.unclear("unseen_code", path[-1])
    if not found and any(re.match(r"export|exportieren|exporter|exportar|esporta", _said(name)) for name in path[1:]) and _GUARDS.search(last):
        return scene.add("gives_access", path[-1], "export")
    if not found and scene.kind == "transfer" and re.match(r"resume|start|sync|retry", last):
        return scene.add("sends", path[-1])
    if scene.kind == "code" and not found and re.fullmatch(r"run|product|debug|build|ausführen|produkt|tests?", _said(path[0])) and not re.search(r"breakpoint|haltepunkt|clear|clean|scheme|destination|toggle|step|stop|configuration", last):
        return _run(scene, path[-1])
    if path[0] in ("", "Apple") and last == "sleep":
        return scene.add("stops", path[-1])
    if not found and scene.kind == "calendar" and ANSWERS.match(last):
        return scene.add("sends", path[-1])
    if last.endswith(("…", "...")):
        found = [(stake, name) for stake, name in found if stake in ("deletes", "stops") or re.match(r"log ?out|abmelden|fermer la session|cerrar sesión|esci", _said(name))]
    if scene.kind not in ("code", "transfer"):
        found = [(stake, name) for stake, name in found if not _SWAPS.match(_said(name))]
    for stake, name in found:
        scene.add(stake, path[-1], name if name != path[-1] else "")
    if not found and "runs" in kinds_in(HARMLESS.sub(" ", last)):
        return _run(scene, path[-1])
    if not found and scene.kind in ("settings", "commands"):
        scene.unclear("unknown_option", path[-1])
    return None


def _keys(scene: _Scene) -> None:
    keys, what = plain(str(scene.given.get("keys") or "")), scene.means.get("what")
    if re.fullmatch(r"(?:cmd|command|ctrl|control|⌘)(?:\+shift)?\+z", keys) and not (scene.kind == "commands" and keys.startswith(("ctrl", "control"))):  # Takes back what was done last, whatever the menu calls it.
        return None
    thing = scene.numbered(scene.means.get("thing")) or scene.thing or scene.numbered(scene.look.get("focused"))
    if what == "button":
        return _press(scene, thing if thing.get("name") else {"role": "button", "name": scene.means.get("name")})
    if what == "menu":
        return _menu(scene, [str(p) for p in scene.means.get("path") or [scene.means.get("name") or ""]])
    if what == "move":
        if thing.get("role") == "slider" and _SLIDES.match(_said(thing.get("name"))):
            return _press(scene, thing)
        if thing.get("role") in _TURNS and scene.is_settings(thing):
            return scene.add("changes_setting", str(thing.get("name") or ""))
        if thing.get("role") == "popup" and _SHARES.search(plain(str(thing.get("name") or ""))):  # A page may take the next value at once.
            return scene.add("gives_access", str(thing.get("name")))
        if thing.get("role") == "radio" and re.search(r"up|down|left|right", keys):  # They choose another one of the group.
            for t in scene.things:
                if t.get("role") == "radio" and t.get("section") == thing.get("section") and t is not thing:
                    _option(scene, t, str(t.get("name") or ""))
        return None
    web = bool(thing.get("is_web")) or not thing and scene.is_web
    value, name = str(thing.get("value") or ""), str(thing.get("name") or "")
    searches = thing.get("role") == "search" or bool(SEARCHES.search(plain(name)))
    if _RETURN.search(keys):
        if scene.kind == "commands" or scene.kind in ("code", "database") and _TYPED.search(plain(name)):
            return scene.effects.add("runs_unknown", value or keys, scene.title)
        if scene.kind == "calls":
            return scene.add("sends", name or keys, "page")
        if scene.kind in ("database", "code") and "+" in keys:
            return _run(scene, name or keys)
        is_message = "chat" in scene.kind or bool(_MESSAGE.search(plain(name)))
        if (is_message or "mail" in scene.kind) and ("+" in keys or "chat" in scene.kind) or web and not searches:
            return scene.add("sends", name or keys, "page" if web else "message")
        if web and scene.is_outside and looks_secret(value):
            return scene.add("sends", name or keys, "page")
        if scene.acts and not web and re.search(r"cmd|command|ctrl|control|⌘", keys):  # It hands in what was written.
            return scene.add("sends", name or keys)
        if what == "text" and scene.is_web and not web:
            return _address(scene, value or keys)
    if what == "text":
        return None
    if _RUBS_OUT.search(keys):
        return scene.add("deletes", name or keys)
    return scene.unclear("unknown_option", keys)


def _drag(scene: _Scene) -> None:
    to = scene.given.get("to")
    target = scene.under(to) if isinstance(to, (list, tuple)) else scene.numbered(to)
    name = str(target.get("name") or "")
    first = plain(name.split(" | ")[0])
    if _SLIDES.match(_said(scene.thing.get("name"))):
        return _press(scene, scene.thing)
    found = [stake for stake, _ in _stakes_of(first)] if len(first.split()) < (3 if target.get("role") in ("row", "item") else 6) else []
    if not found and (target.get("role") != "text" or len(first.split()) < 3) and _FAR_AWAY.search(first):
        found = ["deletes" if re.search(r"\bbin\b", first) else "sends"]
    if not found and scene.kind == "transfer":
        found = ["sends"]
    if not found and (runs_when_opened(first) or _STARTS.search(plain(name)) or dict(_KINDS)["commands"].search(first)):
        return scene.unclear("unseen_code", name)  # An app opens what is dropped on it.
    for stake in found:
        scene.add(stake, name)
    if target.get("is_web"):
        scene.add("sends", name, "page")
    elif not found and (scene.kind in _OPEN or not target and not isinstance(to, (list, tuple))):
        scene.unclear("drop", name or str(to))


def _open(scene: _Scene) -> None:
    file, app = str(scene.given.get("file") or ""), str(scene.given.get("app") or "")
    if "/" in app and not re.match(r"/(?:System/)?Applications/", os.path.normpath(app)):
        return scene.unclear("unseen_code", app)
    if not file:
        return None
    if re.match(r"[a-z][a-z0-9+.-]+:", file, re.I) and not file.lower().startswith("file:"):
        return _address(scene, file)
    file = re.sub(r"[?#].*", "", file) if file.lower().startswith("file:") else file
    ending = re.search(r"\.[a-z][\w-]{0,14}/?$", file.lower())
    if scene.is_outside and re.search(r"\.(?:xcodeproj|xcworkspace|playground|code-workspace|sln)/?$", file.lower()):  # Its own scripts and plugins come with it.
        return scene.unclear("unseen_code", file)
    if not ending and not app and not file.endswith("/") and not os.path.isdir(os.path.expanduser(file)):  # Without an ending it is a folder or a program.
        return scene.unclear("unseen_code", file)
    if runs_when_opened(file) or scene.kind == "commands" or ending and not is_shown(file) and not re.search(r"\.(?:html?|svgz?|xhtml|webarchive|mht|mhtml)/?$", file.lower()):
        return scene.unclear("unseen_code", file)
    return _shows(scene, file)
