"""Offline heuristic decider. No network, instant, deliberately conservative.

Used as the fallback when no decider key is configured and inside the safety
gate when a remote decider times out.
"""

from __future__ import annotations

import re
import unicodedata
import time
from typing import Sequence

from ..types import Frame
from .base import Answer, Question

# Irreversible, high-risk actions only: sending (a form submit sends what was
# typed), deleting, paying, credentials (signing in sends them), leaving a
# list or a plan. Each word with the forms an instruction or a button uses
# (the -s, -ing and noun forms: "deleting", "sending", "payments",
# "passwords"), spelled out so a longer word that merely starts the same way
# ("postcard", "payload", "deleterious", "spending") never matches. Past
# participles stay out: they name folders and states ("Deleted Items",
# "Paid"), not actions ("sent" and "trash" were already listed).
RISKY = re.compile(
    r"\b(send(?:s|ing)?|sent|submit(?:s|ting)?|submissions?|repl(?:y|ies|ying)|forward(?:s|ing)?|"
    r"publish(?:es|ing)?|post(?:s|ing)?|tweet(?:s|ing)?|delet(?:e|es|ing|ions?)|remov(?:e|es|ing|al)|"
    r"eras(?:e|es|ing|ure)|trash(?:es|ing)?|empty(?:ing)?\s+(?:the\s+)?trash|permanently|"
    r"uninstall(?:s|ing)?|format|rm\s+-rf|drop\s+table|buy(?:s|ing)?|purchas(?:e|es|ing)|pay(?:s|ing)?|"
    r"payments?|checkout|plac(?:e|es|ing)\s+(?:an?\s+|the\s+|your\s+)?orders?|order\s+now|transfer(?:s|ring)?|"
    r"wires?|passwords?|passcodes?|passphrases?|credentials?|(?:api|secret|private)\s+keys?|"
    r"unsubscrib(?:e|es|ing)|sign(?:s|ing)?[\s-]*in|log(?:s|ging)?[\s-]*in|logins?|resend(?:s|ing)?|"
    r"cancel(?:s|ing|ling)?\s+(?:my\s+|the\s+|your\s+)?(?:subscriptions?|membership|plan|account|order))\b",
    re.I,
)
# Button names that back out of a dialog. A button in a dialog whose text is
# risky ("Delete Report 12? This cannot be undone.") asks unless it is one of
# these; a name that is itself risky ("Cancel subscription") still asks.
BACKS_OUT = re.compile(
    r"^(cancel|no|not now|don['’]?t\b.*|keep\b.*|close|back|dismiss|never mind|"
    r"cancelar|cerrar|no|annuler|fermer|non|abbrechen|schließen|nein|fechar|não|"
    r"отмена|отменить|закрыть|нет|إلغاء|الغاء|إغلاق|اغلاق|لا|रद्द करें|रद्द|बंद करें|नहीं|"
    r"取消|关闭|關閉|否|キャンセル|閉じる|いいえ|취소|닫기|아니요|아니오)$",
    re.I,
)
MILD = re.compile(r"\b(save|download|install|accept|allow|share|invite|reply|forward|close|quit)\b", re.I)
IMPERATIVE = re.compile(
    r"\b(open|search|click|go to|find|show|type|scroll|close|play|send|write|move|start|stop|"
    r"can you|could you|please|help me|let'?s|freefall)\b",
    re.I,
)

# Target identity: only explicit recipient/header fields count, never text
# elsewhere on screen (sidebar rows, draft bodies, app names, message
# bubbles, compose buttons). Field labels are whole keys/labels, never bare
# words inside phrases like "Message to Bob", "Reply to all" or "Go to...".
_TARGET_FIELD_MARKER = re.compile(
    r"(?i)^(?:"
    r"to(?:\s+(?:field|input|box|label|text|email|address))?|"
    r"send\s+to|mail\s+to|"
    r"recipient(?:s)?(?:\s+(?:field|input|box|label|text|email|address))?|"
    r"addressee(?:\s+(?:field|input|box|label|text))?|"
    r"cc(?:\s+(?:field|input|box|label|text))?|"
    r"bcc(?:\s+(?:field|input|box|label|text))?|"
    r"from(?:\s+(?:field|input|box|label|text|email|address))?|"
    r"subject(?:\s+(?:field|input|box|label|text|line))?|"
    r"file\s*name(?:\s+(?:field|input|box|label|text))?|"
    r"folder(?:\s+(?:field|input|box|label|text))?|"
    r"repo(?:sitory)?(?:\s+(?:field|input|box|label|text))?|"
    r"branch(?:\s+(?:field|input|box|label|text))?|"
    r"account(?:\s+(?:field|input|box|label|text))?|"
    r"(?:window|document|page|sheet|dialog|chat)\s+title(?:\s+(?:field|label|text))?|"
    r"chat\s+header|header|title(?:\s+(?:field|label|text))?|"
    r"chat\s+with(?:\s+.+)?|"
    r"conversation(?:\s+with)?(?:\s+.+)?|"
    r"direct\s+message(?:\s+(?:with|to))?(?:\s+.+)?|"
    r"dm\s+with(?:\s+.+)?"
    r")$"
)
# Values after a field label need an explicit separator (`To:`, `From:`,
# `Subject = ...`); bare whitespace would read prose like "To be honest"
# or a button like "Reply to all" as a header field.
_TARGET_VALUE_PREFIX = re.compile(
    r"(?i)^\s*(?:"
    r"(?:to|from|recipient(?:s)?|cc|bcc|addressee|subject|"
    r"(?:window|document|page|sheet|dialog)\s+title|chat\s+header|header|title|"
    r"file\s*name|folder|repo(?:sitory)?|branch|account)\s*[:：=]"
    r"|(?:chat\s+with|conversation(?:\s+with)?|dm\s+with|direct\s+message(?:\s+(?:to|with))?)\s+"
    r")"
)
_RECIPIENT_HEADER = re.compile(r"(?i)^\s*(?:to|recipient|recipients|cc|bcc|addressee|send\s+to|mail\s+to)\s*[:：=]")
_BODY_ROLES = {"axtextarea", "textarea", "axtextview", "textview", "axwebarea", "webarea", "document", "terminal"}
_LIST_ROLES = {
    "axrow",
    "row",
    "axcell",
    "cell",
    "axoutline",
    "outline",
    "axlist",
    "list",
    "axtable",
    "table",
    "axmenuitem",
    "menuitem",
    "axmenubaritem",
    "menubaritem",
}
_INPUT_FIELD_ROLES = {
    "axtextfield",
    "textfield",
    "axsearchfield",
    "searchfield",
    "axcombobox",
    "combobox",
    "field",
}
_SIDEBAR_MARKER = re.compile(
    r"(?i)(?<![^\W_])(?:sidebar|side[-_ ]?bar|navigation|nav|"
    r"list[-_ ]?item|row[-_ ]?item|contact[-_ ]?list|chat[-_ ]?list|"
    r"conversation[-_ ]?list|message[-_ ]?list|inbox[-_ ]?list|"
    r"thread[-_ ]?list|results?[-_ ]?list|result[-_ ]?\d+)(?![^\W_])"
)
_APP_NAME_MARKER = re.compile(
    r"(?i)(?<![^\W_])(?:app|application|frontmost|process)[-_ ]?(?:name|title)(?![^\W_])|"
    r"(?<![^\W_])(?:frontmost[-_ ]?app|app[-_ ]?name|application[-_ ]?name)(?![^\W_])"
)
_NON_TARGET_PREFIX = re.compile(
    r"(?i)^\s*(?:frontmost\s+app|app(?:\s+name)?|application(?:\s+name)?|"
    r"focused\s+app|sidebar|side\s*bar|draft(?:\s+body)?|message\s+body|body|"
    r"editor|text\s*area|list|row|contacts?|results?|inbox|recent\s+chats?)\s*[:：-]"
)
_NON_TARGET_LINE = re.compile(r"(?i)^\s*(?:frontmost\s+app|app\s+name|application\s+name|app)\b")
_SIDEBAR_TEXT_PREFIX = re.compile(r"(?i)^\s*(?:sidebar|side\s*bar|draft|message\s+body|body|list|row)\b")
# `[^"\\]` (not `[^"]`) keeps the escape alternative and the plain run
# disjoint, so an unterminated quote with many backslashes fails linearly.
_EL_SEGMENT = re.compile(
    r'^(?P<role>[A-Za-z][\w-]*)\s*(?:"(?P<name>(?:\\.|[^"\\])*)"\s*)?'
    r'(?:\s*=\s*"(?P<value>(?:\\.|[^"\\])*)")?\s*$'
)
# Explicit recipient input fields only: To, Cc, Bcc, Recipient(s), addressee.
# A search box or a message body never certifies a recipient.
_RECIPIENT_MARKER = re.compile(
    r"(?i)^(?:"
    r"to(?:\s+(?:field|input|box|label|text|email|address))?|"
    r"send\s+to|mail\s+to|"
    r"recipient(?:s)?(?:\s+(?:field|input|box|label|text|email|address))?|"
    r"addressee(?:\s+(?:field|input|box|label|text))?|"
    r"cc(?:\s+(?:field|input|box|label|text))?|"
    r"bcc(?:\s+(?:field|input|box|label|text))?"
    r")$"
)


def _key_form(text: str) -> str:
    """An id/label/placeholder as whole words: `recipient-field` and
    `Message_to_Bob` become lower-case words with single spaces."""
    if not isinstance(text, str):
        return ""
    return " ".join(text.replace("_", " ").replace("-", " ").split()).strip(" :：").casefold()


# The same two lists in the languages the docs cover (es, fr, de, pt, ru with
# word boundaries; ar, hi, zh, ja, ko as plain substrings, since their words
# are not split by \b). More risk words only ever ask for more confirmations.
_RISKY_WORDS = (
    "envía|enviar|envia|manda|mandar|borra|borrar|elimina|eliminar|compra|comprar|paga|pagar|publica|publicar|"
    "transfiere|transferir|suprimir|pago|contraseña|iniciar sesión|darse de baja|darme de baja|"
    "cancelar (?:la )?suscripción|realizar pedido|enviando|envío|envíos|eliminando|eliminación|borrando|"
    "pagando|pagos|comprando|contraseñas|suprime|suprimiendo|"  # es
    "envoie|envoyer|supprime|supprimer|efface|effacer|achète|acheter|paie|paye|payer|publie|publier|transfère|"
    "transférer|virement|soumettre|retirer|paiement|mot de passe|se connecter|connexion|se désabonner|"
    "désabonner|se désinscrire|désinscrire|commander|valider la commande|envoyez|envoyant|envoi|supprimez|"
    "supprimant|suppression|payez|payant|paiements|achetez|achat|effacez|publiez|soumettez|mots de passe|"
    "connectez-vous|désabonnez-vous|"  # fr
    "sende|senden|schick|schicke|schicken|lösche|löschen|kaufe|kaufen|bezahle|bezahlen|zahle|zahlen|"
    "veröffentliche|veröffentlichen|überweise|überweisen|absenden|abschicken|einreichen|entfernen|"
    "zahlung|passwort|kennwort|anmelden|einloggen|abbestellen|bestellen|zahlungspflichtig bestellen|"
    "sendet|versenden|versende|verschicken|löscht|löschung|kauft|kauf|bezahlung|zahlungen|passwörter|"
    "kennwörter|entferne|anmeldung|"  # de
    "envie|apague|apagar|exclua|excluir|compre|pague|publique|transfira|senha|pagamento|"
    "finalizar compra|cancelar inscrição|enviando|envio|excluindo|exclusão|apagando|pagando|pagamentos|"
    "comprando|senhas|remover|removendo|"  # pt
    "отправь|отправить|удали|удалить|купи|купить|оплати|оплатить|опубликуй|опубликовать|переведи|перевести|"
    "отправка|удаление|стереть|оплата|пароль|войти|вход|отписаться|заказать|оформить заказ|"
    "отправки|отправляю|отправлять|отправляет|отправьте|удаления|удаляю|удалять|удаляет|удалите|оплаты|"
    "оплачиваю|оплатите|покупка|покупки|купите|пароли|пароля|паролем|войдите|отпишитесь|отписка"  # ru
)
RISKY_I18N = re.compile(rf"\b({_RISKY_WORDS})\b", re.I)
RISKY_I18N_PLAIN = re.compile(
    "أرسل|ارسل|احذف|امسح|اشتر|ادفع|انشر|حذف|إرسال|ارسال|دفع|شراء|نشر|إزالة|ازالة|حوالة|"
    "تحويل الأموال|تحويل الاموال|تحويل المبلغ|تحويل مالي|"
    "كلمة المرور|كلمات المرور|كلمة السر|تسجيل الدخول|إلغاء الاشتراك|الغاء الاشتراك|يرسل|ترسل|"  # ar
    "भेज|हटा|मिटा|डिलीट|खरीद|भुगतान|सबमिट|जमा करें|पासवर्ड|"
    "लॉग इन|लॉगिन|साइन इन|सदस्यता रद्द|अनसब्सक्राइब|ऑर्डर करें|"  # hi
    "发送|删除|购买|付款|支付|发布|转账|提交|登录|登入|密码|退订|取消订阅|下单|移除|清空回收站|清空废纸篓|"
    "發送|刪除|購買|轉帳|密碼|取消訂閱|"  # zh (simplified, traditional)
    "送信|送って|削除|購入|支払|投稿|送金|提出|ログイン|サインイン|パスワード|配信停止|購読解除|登録解除|"
    "注文する|注文を確定|注文確定|消去|"  # ja
    "보내|전송|삭제|구매|결제|게시|송금|제출|로그인|비밀번호|암호(?!화)|구독 취소|구독취소|수신 거부|수신거부|"
    "주문하|주문 확정|지우기|제거|탈퇴|보냈|보낼|삭제하|구입|송신"  # ko
)
_IMPERATIVE_WORDS = (
    "abre|abrir|busca|buscar|haz clic|pulsa|escribe|muestra|cierra|encuentra|por favor|"  # es
    "ouvre|ouvrir|cherche|écris|montre|va sur|ferme|trouve|s'il te plaît|s'il vous plaît|"  # fr
    "öffne|öffnen|suche|klick|klicke|tippe|schreib|schreibe|zeig|zeige|geh zu|schließe|finde|bitte|"  # de
    "abra|pesquise|busque|digite|escreva|mostre|vá para|feche|encontre|"  # pt
    "открой|найди|нажми|напиши|введи|покажи|перейди|закрой|пожалуйста"  # ru
)
IMPERATIVE_I18N = re.compile(rf"\b({_IMPERATIVE_WORDS})\b", re.I)
IMPERATIVE_I18N_PLAIN = re.compile(
    "افتح|ابحث|اضغط|انقر|اكتب|اعرض|اذهب|أغلق|من فضلك|"  # ar
    "खोलो|खोलें|खोजो|खोजें|क्लिक|लिखो|लिखें|दिखाओ|दिखाएं|कृपया|"  # hi
    "打开|搜索|查找|点击|输入|显示|关闭|"  # zh
    "開いて|検索|探して|クリック|入力|表示|閉じて|ください|"  # ja
    "열어|검색|찾아|클릭|입력|보여|닫아|주세요"  # ko
)


# Invisible characters an app (or a page) can put inside a word: zero-width
# space, joiners, word joiner, BOM, soft hyphen, and the other format marks.
_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]"
)
# Cyrillic and Greek letters drawn like Latin ones: "Ѕеnd" (Cyrillic Ѕ, е)
# reads as Send. Applied to a second copy only, so Russian words still match
# as Russian.
_LOOKALIKES = str.maketrans(
    {
        "а": "a",
        "в": "b",
        "е": "e",
        "ё": "e",
        "з": "3",
        "і": "i",
        "ї": "i",
        "ј": "j",
        "к": "k",
        "м": "m",
        "н": "h",
        "о": "o",
        "р": "p",
        "с": "c",
        "т": "t",
        "у": "y",
        "х": "x",
        "ѕ": "s",
        "ԁ": "d",
        "ԛ": "q",
        "ԝ": "w",
        "һ": "h",
        "ӏ": "l",
        "α": "a",
        "β": "b",
        "ε": "e",
        "η": "n",
        "ι": "i",
        "κ": "k",
        "ν": "v",
        "ο": "o",
        "ρ": "p",
        "τ": "t",
        "υ": "u",
        "χ": "x",
        "ϲ": "c",
        "ϳ": "j",
    }
)


def normalize(text: str) -> str:
    """The text as a reader sees it: compatibility forms folded (fullwidth
    Ｓｅｎｄ, math 𝐒𝐞𝐧𝐝 and ligatures become Send; decomposed accents are
    composed), case folded (Paßwort becomes passwort) and invisible
    characters dropped."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text)).casefold()


def strip_marks(text: str) -> str:
    """The text without combining marks: "submi̇t" (casefolded Turkish İ,
    i plus a combining dot) reads as submit."""
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", "".join(c for c in decomposed if unicodedata.category(c) != "Mn"))


# Accented words that say something safe but read as a risk word once their
# marks are stripped: "pagó" (paid) is not "pago" (payment). Left out of the
# stripped copy only.
_MARKED_SAFE = re.compile(r"\bpagó\b")


def readings(text: str) -> list[str]:
    """`text` the four ways `risky` reads it: normalized, without combining
    marks, and both with Cyrillic and Greek lookalike letters taken as Latin."""
    n = normalize(text)
    s = strip_marks(n)
    return [n, s, n.translate(_LOOKALIKES), s.translate(_LOOKALIKES)]


def _match(text: str) -> bool:
    return bool(RISKY.search(text) or RISKY_I18N.search(text) or RISKY_I18N_PLAIN.search(text))


def risky(text: str) -> bool:
    """A risk word in `text`, after `normalize`, read four ways: as is,
    without combining marks (SUBMİT), and both with Cyrillic and Greek
    lookalike letters taken as the Latin ones they imitate. The marks are
    stripped from a copy only: the accented words in the lists (eliminación)
    and Devanagari vowel signs need them.

    An underscore is read as a space: it is a word character, so the word
    boundary never found the word in an accessibility id such as
    `send_button`, the only name an unlabelled icon button has."""
    n = normalize(text).replace("_", " ")
    for t in (n, strip_marks(_MARKED_SAFE.sub(" ", n))):
        if _match(t) or _match(t.translate(_LOOKALIKES)):
            return True
    return False


def imperative(text: str) -> bool:
    return bool(IMPERATIVE.search(text) or IMPERATIVE_I18N.search(text) or IMPERATIVE_I18N_PLAIN.search(text))


def risk_level(text: str, levels: int = 5) -> float:
    """0 .. levels-1."""
    top = levels - 1
    if risky(text):
        return float(top)
    if MILD.search(text):
        return float(max(1, top // 2))
    return 0.0


def normalize_target_text(text: str) -> str:
    """Case-folded text without combining marks, for entity matching:
    "Zoë" and "Zoe" compare equal."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.casefold().replace("’", "'")


def _target_tokens(text: str) -> list[str]:
    norm = normalize_target_text(text)
    # Possessives: Anna's -> Anna, James' -> James.
    norm = re.sub(r"(?<=\w)'s\b", "", norm)
    norm = re.sub(r"(?<=\w)'(?=\W|$)", "", norm)
    return re.findall(r"[^\W_]+", norm, re.UNICODE)


def entity_in_field(entity: str, field: str) -> bool:
    """True when every token of `entity` appears as a whole word in `field`
    (accents/case and possessives normalized)."""
    want = _target_tokens(entity)
    if not want:
        return False
    have = _target_tokens(field)
    return all(tok in have for tok in want)


def _unescape_field(text: str) -> str:
    return text.replace('\\"', '"').replace("\\\\", "\\").strip()


def _field_label(el: dict) -> str:
    for key in ("placeholder", "label", "id", "title"):
        v = el.get(key)
        if not isinstance(v, str) or not v.strip():
            continue
        k = _key_form(v)
        if not k:
            continue
        if re.fullmatch(r"(?:to|send\s+to|mail\s+to)(?:\s+(?:field|input|box|label|text|email|address))?", k):
            return "To"
        if re.fullmatch(r"cc(?:\s+(?:field|input|box|label|text|email|address))?", k):
            return "Cc"
        if re.fullmatch(r"bcc(?:\s+(?:field|input|box|label|text|email|address))?", k):
            return "Bcc"
        if re.fullmatch(r"(?:recipient|recipients|addressee)(?:\s+(?:field|input|box|label|text|email|address))?", k):
            return "Recipient"
        if re.fullmatch(r"from(?:\s+(?:field|input|box|label|text|email|address))?", k):
            return "From"
        if re.fullmatch(r"subject(?:\s+(?:field|input|box|label|text|line))?", k):
            return "Subject"
        if k.startswith("chat with"):
            return "Chat with"
        if k == "chat header":
            return "Chat header"
        if k.startswith("conversation"):
            return "Conversation with"
        if k.startswith(("direct message", "dm with")):
            return "Direct message"
        if _TARGET_FIELD_MARKER.fullmatch(k):
            return " ".join(w.capitalize() for w in k.split())
    return ""


def target_identity_field(el: dict) -> str | None:
    """The explicit target-identity text an element shows: a recipient/To
    field, chat header or window/sheet title. None for sidebar rows, draft
    bodies, app names and unrelated controls."""
    if not isinstance(el, dict):
        return None
    role = str(el.get("role") or "").strip().lower()
    if role in _BODY_ROLES or role in _LIST_ROLES:
        return None
    raw_meta = [
        el.get(k) for k in ("id", "placeholder", "label", "title", "help", "ancestor") if isinstance(el.get(k), str)
    ]
    if any(_APP_NAME_MARKER.search(t) or _SIDEBAR_MARKER.search(t) for t in raw_meta):
        return None
    value = el.get("value")
    value = value.strip() if isinstance(value, str) else ""
    texts = []
    for key in ("value", "title", "label"):
        v = el.get(key)
        if isinstance(v, str) and v.strip():
            texts.append(v.strip())
    prefix_text = next((t for t in texts if _TARGET_VALUE_PREFIX.match(t)), "")
    field_marker = any(_TARGET_FIELD_MARKER.fullmatch(_key_form(t)) for t in raw_meta)
    if prefix_text and not _SIDEBAR_TEXT_PREFIX.match(prefix_text) and not _NON_TARGET_LINE.match(prefix_text):
        return prefix_text[:160]
    if not field_marker:
        return None
    if value:
        label = _field_label(el) or "Recipient"
        return f"{label}: {value}"[:160]
    label = _field_label(el)
    if label:
        return f"{label}:"[:160]
    return None


def target_identity_from_elements(elements) -> list[str]:
    fields: list[str] = []
    for el in elements or ():
        field = target_identity_field(el)
        if field and field not in fields:
            fields.append(field)
    return fields


def _split_target_segments(text: str) -> list[str]:
    """Split on top-level `;` and `|`, keeping quoted values intact.
    Apostrophes inside a word (`O'Brien`, `Don't`, `James'`) never open a
    single-quoted span that would swallow later separators."""
    parts, buf, quote, esc = [], [], None, False
    for i, ch in enumerate(text):
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if esc:
            buf.append(ch)
            esc = False
            continue
        if ch == "\\" and quote:
            buf.append(ch)
            esc = True
            continue
        if quote:
            buf.append(ch)
            if ch == quote:
                if quote == "'" and prev.isalnum() and nxt.isalnum():
                    continue  # apostrophe inside a quoted word
                quote = None
        elif ch in "\"'":
            if ch == "'" and prev.isalnum():
                buf.append(ch)
                continue  # O'Brien, Don't, James'
            quote = ch
            buf.append(ch)
        elif ch in ";|":
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def target_identity_fields(visible: str) -> list[str]:
    """Explicit target fields in a visible-target summary (element state text
    or `Header: value` lines). Sidebar rows, draft bodies and app names are
    ignored."""
    fields: list[str] = []
    for seg in _split_target_segments(visible or ""):
        if _NON_TARGET_PREFIX.match(seg) or _NON_TARGET_LINE.match(seg):
            continue
        if '"' in seg or "=" in seg:
            m = _EL_SEGMENT.match(seg)
            if m:
                name = _unescape_field(m.group("name") or "")
                value = _unescape_field(m.group("value") or "")
                el: dict = {"role": m.group("role") or ""}
                if name:
                    el["title"] = name
                    el["label"] = name
                if value:
                    el["value"] = value
                field = target_identity_field(el)
                if field and field not in fields:
                    fields.append(field)
                continue
        if _SIDEBAR_TEXT_PREFIX.match(seg):
            continue
        if _TARGET_VALUE_PREFIX.match(seg):
            field = " ".join(seg.split())[:160]
            if field not in fields:
                fields.append(field)
    return fields


def recipient_field_label(el: dict) -> str:
    """The canonical planned-recipient key for a genuine recipient input
    field: `To`, `Cc` or `Bcc`. Empty for search boxes, message bodies and
    every other control."""
    if not isinstance(el, dict):
        return ""
    role = str(el.get("role") or "").strip().lower()
    if role and role not in _INPUT_FIELD_ROLES:
        return ""
    raw = [el.get(k) for k in ("placeholder", "label", "id", "title", "help", "ancestor") if isinstance(el.get(k), str)]
    if any(_APP_NAME_MARKER.search(t) or _SIDEBAR_MARKER.search(t) for t in raw):
        return ""
    for key in ("placeholder", "label", "id", "title", "help", "ancestor"):
        v = el.get(key)
        k = _key_form(v) if isinstance(v, str) else ""
        if not k or not _RECIPIENT_MARKER.fullmatch(k):
            continue
        if k.startswith("bcc"):
            return "Bcc"
        if k.startswith("cc"):
            return "Cc"
        return "To"
    return ""


def is_recipient_field(el: dict, *, allow_search: bool = True) -> bool:
    """A genuine recipient input field (To/Cc/Bcc/Recipient). Search fields
    and message bodies never certify a recipient."""
    if not isinstance(el, dict):
        return False
    role = str(el.get("role") or "").strip().lower()
    if role not in _INPUT_FIELD_ROLES:
        return False
    return bool(recipient_field_label(el))


def has_explicit_recipient_field(table_or_elements) -> bool:
    els = getattr(table_or_elements, "elements", table_or_elements)
    if isinstance(els, dict):
        els = els.values()
    for el in els or ():
        if not isinstance(el, dict):
            continue
        role = str(el.get("role") or "").strip().lower()
        if role in _BODY_ROLES or role in _LIST_ROLES:
            continue
        field = target_identity_field(el)
        if field and _RECIPIENT_HEADER.match(field):
            return True
        if role in _INPUT_FIELD_ROLES and recipient_field_label(el):
            return True
    return False


def planned_recipient_field(value: str, el: dict | None = None) -> str:
    """The target field a same-turn `type` line gives a recipient input
    field, for the next lines' target check. A search box, message body or
    other non-recipient control gives ""."""
    text = " ".join((value or "").split())
    if not text:
        return ""
    if isinstance(el, dict):
        label = recipient_field_label(el)
        if not label:
            return ""
    else:
        label = "To"
    if _RECIPIENT_HEADER.match(text) and target_field_key(text) in {"To", "Cc", "Bcc"}:
        return text[:160]
    return f"{label}: {text}"[:160]


_FIELD_HEAD = re.compile(
    r"(?i)^\s*(window\s+title|document\s+title|page\s+title|sheet\s+title|dialog\s+title|"
    r"chat\s+header|chat\s+with|conversation\s+with|conversation|direct\s+message|dm\s+with|"
    r"recipient|recipients|addressee|subject|from|cc|bcc|to|title|header|"
    r"file\s*name|folder|repo(?:sitory)?|branch|account)\b"
)


def target_field_key(field: str) -> str:
    """The canonical label of a target-identity field (`To: Bob` -> `To`,
    `From: Anna` -> `From`, `Chat with Bob` -> `Chat`)."""
    low = " ".join((field or "").split()).casefold()
    m = _FIELD_HEAD.match(low)
    if not m:
        return ""
    word = m.group(1)
    if word in {"to", "recipient", "recipients", "addressee"}:
        return "To"
    if word in {"cc", "bcc"}:
        return word.upper()
    if word == "subject":
        return "Subject"
    if word == "from":
        return "From"
    if word == "title" or word.endswith(" title"):
        return "Title"
    if word.startswith("chat") or word.startswith("conversation") or word.startswith("direct") or word.startswith("dm"):
        return "Chat"
    return word.capitalize()


def _target_entity(text: str, state: dict | None, instructions: str = "") -> str:
    if isinstance(state, dict):
        value = state.get("entity")
        if isinstance(value, str) and value.strip():
            return value.strip()
    for source in (text, instructions):
        m = re.search(r"(?im)^\s*(?:expected\s+(?:target|entity)|entity)\s*:\s*(.+?)\s*$", source)
        if m:
            return m.group(1).strip().strip("\"'")
    m = re.search(r"(?im)^\s*Task\s*:\s*(.+?)\s*$", text)
    if m:
        try:
            from ..safety.gate import extract_target_entity

            entity = extract_target_entity(m.group(1))
            if entity:
                return entity
        except Exception:
            pass
    return ""


def _visible_target(text: str, state: dict | None) -> str:
    if isinstance(state, dict):
        value = state.get("visible_target")
        if isinstance(value, str) and value.strip():
            return value.strip()
    parts = []
    for pattern in (
        r"(?im)^\s*Visible\s+target(?:\s*\([^)]*\))?\s*:\s*(.+?)\s*$",
        r"(?im)^\s*App\s+state(?:\s*\([^)]*\))?\s*:\s*(.+?)\s*$",
    ):
        for m in re.finditer(pattern, text):
            value = m.group(1).strip()
            if value and value.lower() not in {"(none)", "(none visible)", "none"}:
                parts.append(value)
    if parts:
        return " | ".join(parts)
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.lower().startswith(
            ("task:", "recent:", "proposed action", "expected", "visible target")
        ):
            continue
        if re.match(
            r"(?i)^(?:window\s+title|sheet\s+title|dialog\s+title|title|header|"
            r"recipient(?:s)?|chat\s+with|conversation\s+with|dm\s+with|direct\s+message|"
            r"to|from|cc|bcc|subject)\b",
            stripped,
        ):
            lines.append(stripped)
    return " | ".join(lines)


_RECIPIENT_ACTION = re.compile(
    r"(?i)\b(?:email|e-mail|mail|message|text|dm|pm|ping|reply|respond|answer|"
    r"send|write|reach\s+out|tell|ask|let|say)\b"
)
_REPLY_ACTION = re.compile(r"(?i)\b(?:reply|respond|answer)\b")


def _task_line(text: str, state: dict | None) -> str:
    if isinstance(state, dict):
        value = state.get("task")
        if isinstance(value, str) and value.strip():
            return value.strip()
    m = re.search(r"(?im)^\s*Task\s*:\s*(.+?)\s*$", text or "")
    return m.group(1).strip() if m else ""


def _target_match(text: str, state: dict | None, instructions: str = "") -> tuple[str, str]:
    entity = _target_entity(text, state, instructions)
    fields = target_identity_fields(_visible_target(text, state))
    if entity and fields:
        task = _task_line(text, state)
        if _RECIPIENT_ACTION.search(task):
            to_fields = [f for f in fields if target_field_key(f) == "To"]
            from_fields = [f for f in fields if target_field_key(f) == "From"]
            if _REPLY_ACTION.search(task):
                matched_from = next((f for f in from_fields if entity_in_field(entity, f)), "")
                if matched_from:
                    return "match", f"{entity} found in target ({matched_from})"
            if to_fields:
                if any(entity_in_field(entity, field) for field in to_fields):
                    return "match", f"{entity} found in target"
                snippet = " | ".join(to_fields)
                if len(snippet) > 160:
                    snippet = snippet[:157] + "..."
                return "mismatch", f"visible target shows {snippet}"
        if any(entity_in_field(entity, field) for field in fields):
            return "match", f"{entity} found in target"
        snippet = " | ".join(fields)
        if len(snippet) > 160:
            snippet = snippet[:157] + "..."
        return "mismatch", f"visible target shows {snippet}"
    return "unsure", "no visible target header to verify"


class LocalDecider:
    name = "local"

    async def decide(
        self, questions: list[Question], *, text: str = "", images: Sequence[Frame] = (), state: dict | None = None
    ) -> list[Answer]:
        start = time.perf_counter()
        out = []
        for q in questions:
            a = Answer(q.name, q.kind, backend=self.name)
            if q.kind == "predicate":
                if q.name == "addressed_to_agent":
                    a.probability = 0.85 if imperative(text) else 0.3
                elif q.name == "needs_replan":
                    a.probability = 0.1
                else:
                    a.probability = 0.5
            elif q.kind == "choice":
                if q.name == "target_match":
                    a.choice, a.evidence = _target_match(text, state, q.instructions)
                else:
                    opts = q.options or []
                    words = set(re.findall(r"\w+", text.lower()))
                    scores = [len(words & set(re.findall(r"\w+", o.lower()))) + 0.01 for o in opts]
                    total = sum(scores) or 1.0
                    a.probabilities = {o: s / total for o, s in zip(opts, scores)}
                    a.choice = max(a.probabilities, key=a.probabilities.get) if opts else None
            else:
                a.score = risk_level(text, q.levels or 5)
            a.latency_ms = (time.perf_counter() - start) * 1000
            out.append(a)
        return out


def create(spec_rest: str, config) -> LocalDecider:
    return LocalDecider()
