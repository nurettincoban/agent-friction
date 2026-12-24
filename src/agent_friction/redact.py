"""Redaction and truncation of transcript text before it leaves the engine.

Every excerpt, quote and command shown in a report passes through
:func:`redact`. The rules are deliberately biased towards over-redaction: a
mangled excerpt costs little, a leaked credential costs a lot. Redaction is
best-effort pattern matching, not a guarantee; see docs/methodology.md.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path

DEFAULT_EXCERPT_CHARS = 240
ELLIPSIS = "…"

#: Minimum length of a mixed-case alphanumeric token considered for the entropy rule.
ENTROPY_MIN_LENGTH = 24
#: Minimum Shannon entropy (bits per character) for the entropy rule.
ENTROPY_MIN_BITS = 4.0
#: Minimum length of a pure hex string to be redacted (covers MD5 and longer).
HEX_MIN_LENGTH = 32

_Rule = tuple[str, "re.Pattern[str]", str]

_SECRET_KEY_WORDS = (
    r"pass(?:word|wd|phrase)?|pwd|secret|token|api[_-]?key|apikey|access[_-]?key"
    r"|private[_-]?key|credentials?|auth"
)

#: Words after "password is" or "token:" that say something about a secret, a type or a
#: setting, and are none themselves.
_ORDINARY = (
    r"(?:expired|wrong|missing|invalid|incorrect|correct|valid|required|optional|needed|empty"
    r"|unset|read|stored|hashed|encrypted|checked|used|sent|string|str|bytes|text|number|integer"
    r"|boolean|bool|object|none|null|nil|true|false|undefined|unknown|await|this|that|just"
    r"|never|always|only|not|the|too|now|still|already|also|being|from|with|when)"
    r"(?![\w@!#$%^&*+/=-]|\.\w)"
)
#: ... and values that are code or a path: a call, an index, `$(pwd)`, `./certs/dev.pem`.
_CODE = (
    r"(?:\$\(|:[a-z_]\w*(?=[\s\[]|$)|\.{1,2}/[\w./-]*\.[a-z]+\b"
    r"|[A-Za-z_][A-Za-z_.]*(?:\([^\s(]*\)|\[[\"'][^\s]*)(?=[\s,;)\]]|$))"
)

_RULES: tuple[_Rule, ...] = (
    (
        "private-key",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?"
            r"(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
            re.S,
        ),
        "[REDACTED:private-key]",
    ),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED:aws-key]"),
    (
        "api-key",
        re.compile(
            r"\b(?:"
            r"sk-ant-[A-Za-z0-9_-]{8,}"  # Anthropic
            r"|sk-(?:proj-)?[A-Za-z0-9_-]{20,}"  # OpenAI-style
            r"|gh[pousr]_[A-Za-z0-9]{20,}"  # GitHub tokens
            r"|github_pat_[A-Za-z0-9_]{20,}"
            r"|glpat-[A-Za-z0-9_-]{16,}"  # GitLab
            r"|(?:xox[abeprs]|xapp)-[A-Za-z0-9-]{10,}"  # Slack
            r"|AIza[0-9A-Za-z_-]{30,}"  # Google
            r"|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"  # Stripe
            r"|npm_[A-Za-z0-9]{30,}"
            r"|(?:shp(?:at|ca|pa|ss)_|do[opr]_v1_|sq0\w{3}-|pypi-A|dckr_pat_|lin_api_|glsa_"
            r"|hvs\.|figd_|sbp_|whsec_)(?=[\w-]*\d)[A-Za-z0-9_-]{22,}"
            # prefixes that also start ordinary names: the exact shape
            r"|(?:(?:dapi|SK)[0-9a-f]{32}|key-[0-9a-z]{32})\b"  # Databricks, Twilio, Mailgun
            r"|re_[A-Za-z0-9]{8}_[A-Za-z0-9]{20,}"  # Resend
            r"|pat-[a-z]{2}\d-[0-9a-f-]{30,}"  # HubSpot
            r"|AGE-SECRET-KEY-1[A-Z0-9]{20,}"
            r"|GOCSPX-[A-Za-z0-9_-]{16,}"
            r"|\d{8,10}:AA[A-Za-z0-9_-]{30,}"  # Telegram
            r"|hf_[A-Za-z0-9]{30,}"
            r")"
        ),
        "[REDACTED:api-key]",
    ),
    ("sendgrid-key", re.compile(r"\bSG\.[\w-]{16,}\.[\w-]{16,}"), "[REDACTED:api-key]"),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"),
        "[REDACTED:jwt]",
    ),
    (
        "authorization",
        re.compile(
            r"(?i)\b(authorization[\"']?\s*[:=]\s*[\"']?)((?:bearer|basic|token|digest)\s+)?"
            r"[^\s\"']+"
        ),
        r"\1\2[REDACTED:token]",
    ),
    (
        "bearer",
        # "basic authentication", "bearer tokens" are prose: a credential is no plain word
        re.compile(
            r"\b((?i:bearer|basic))\s+(?!\[REDACTED)(?![A-Za-z]?[a-z-]+[.,;:]?(?:\s|$))"
            r"[A-Za-z0-9._~+/=-]{8,}"
        ),
        r"\1 [REDACTED:token]",
    ),
    (
        "url-credentials",
        # also password-only: ``redis://:hunter2@host``
        re.compile(
            # an unescaped "/" in the password; `host:8080/x@y` is a port and a path
            r"(?i)\b([a-z][a-z0-9+.-]{0,30}://)[^\s/:@]{0,200}:(?:[^\s/@]{1,500}|(?!\d+/)[^\s/@]{1,500}/[^\s@]{0,500})@"
        ),
        r"\1[REDACTED:credentials]@",
    ),
    (
        "user-flag",
        re.compile(r"(?<![\w-])(-u|--user)(\s*|=)[\"']?[^\s:\"'=-][^\s:\"']*:[^\s\"']+"),
        r"\1\2[REDACTED:credentials]",
    ),
    (
        "cli-secret",
        re.compile(
            rf"(?i)(--?(?:[a-z]{{1,20}}-)?(?:{_SECRET_KEY_WORDS})(?:=|\s+))(?!{_ORDINARY}|basic\b)"
            r"(?!\[REDACTED)(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"']+)"
        ),
        r"\1[REDACTED]",
    ),
    (
        # `X-Api-Key: Tr0ub4dor&3`: a header value runs to the end of the line or the quote
        "header",
        re.compile(
            rf"(?i)\b((?:(?:\w{{1,40}}-){{1,6}}(?:{_SECRET_KEY_WORDS})(?:-\w+)*"  # hyphenated
            rf"|(?:{_SECRET_KEY_WORDS})(?:-(?:key|token|secret|id|signature|value))+"
            r"|api-key|access-key|private-key)"
            r":[ \t]+)(?!\[REDACTED)([^\n\"']+)"
        ),
        r"\1[REDACTED]",
    ),
    (
        # `PASSWORD='ab&cd ef'`, `"password": "ab cd"`: a quoted value ends at its quote
        "quoted-assignment",
        re.compile(
            rf"(?i)\b([\w-]{{0,60}}(?:{_SECRET_KEY_WORDS})(?:[_-](?:key|id|value|string|b64|base64|salt))?"
            r"[\"']?\s*[:=]\s*)([\"'])(?!\[REDACTED)[^\"'\n]{4,}\2"
        ),
        r"\1\2[REDACTED]\2",
    ),
    (
        # `token: ab&cd`: only in `key=value&other=...` does `&` end the value
        "colon-assignment",
        re.compile(
            rf"(?i)\b([\w-]{{0,60}}(?:{_SECRET_KEY_WORDS})(?:[_-](?:key|id|value|string|b64|base64|salt))?"
            # `auth: handle expired sessions` is prose
            rf"[\"']?\s*:\s*[\"']?)(?!(?<=auth: )[a-z]+(?:\s|$))(?!{_ORDINARY}|{_CODE})"
            r"(?!\[REDACTED)([^\s\"',;]{4,})"
        ),
        r"\1[REDACTED]",
    ),
    (
        "assignment",
        re.compile(
            rf"(?i)\b([\w-]{{0,60}}(?:{_SECRET_KEY_WORDS})(?:[_-](?:key|id|value|string|b64|base64|salt))?"
            rf"[\"']?\s*[:=]\s*[\"']?)(?!(?<=auth: )[a-z]+(?:\s|$))(?!{_ORDINARY}|{_CODE})"
            r"(?!\[REDACTED)([^\s\"',;&]{4,})"
        ),
        r"\1[REDACTED]",
    ),
    (
        # `SECRET_KEY_BASE="two words"`, `SIGNING_KEY=hunter2`: an environment-style name
        # with SECRET, TOKEN, PASSWORD, PASSWD or KEY as a word of it (not `KEYBOARD`)
        "env-quoted",
        re.compile(
            r"\b((?:[A-Z0-9_]{0,60}(?:SECRET|TOKEN|PASSWORD|PASSWD)S?(?:KEY)?|(?:[A-Z0-9_]{0,60}_)?KEYS?)"
            r"\d*(?:_[A-Z0-9_]{0,60})?=)([\"'])"
            r"(?!\[REDACTED)[^\"'\n]{4,}\2"
        ),
        r"\1\2[REDACTED]\2",
    ),
    (
        "env-assignment",
        re.compile(
            r"\b((?:[A-Z0-9_]{0,60}(?:SECRET|TOKEN|PASSWORD|PASSWD)S?(?:KEY)?|(?:[A-Z0-9_]{0,60}_)?KEYS?)"
            r"\d*(?:_[A-Z0-9_]{0,60})?=)"
            rf"(?!{_ORDINARY}|{_CODE})(?![\"']?\[REDACTED)(?![\"'$])([^\s\"',;&]{{4,}})"
        ),
        r"\1[REDACTED]",
    ),
    (
        # `{\\"password\\":\\"hunter2\\"}`: JSON inside a quoted shell string
        "escaped-json",
        re.compile(
            rf"(?i)([\w-]{{0,60}}(?:{_SECRET_KEY_WORDS})[\w-]{{0,20}}\\+[\"']\s*:\s*\\+[\"'])"
            r"(?!\[REDACTED)[^\"'\\\n]{4,}"
        ),
        r"\1[REDACTED]",
    ),
    (
        # `'password' => 'x'`, `secret_key_base: x`, `api key: x`, `ADMIN_PW=x`
        "config-assignment",
        re.compile(
            rf"(?i)\b((?:[\w-]{{0,60}}(?:{_SECRET_KEY_WORDS})\w{{0,20}}[\"']?\s*=>"
            rf"|\w{{0,60}}(?:secret|private)_key\w{{0,20}}[\"']?\s*:|api key\s*[:=]"
            rf"|\w{{1,60}}_pw=)\s*[\"']?)(?!\[REDACTED)([^\s\"',;]{{4,}})"
        ),
        r"\1[REDACTED]",
    ),
    (
        # `<password>x</password>`
        "xml-element",
        re.compile(rf"(?i)(<[\w:.-]{{0,40}}(?:{_SECRET_KEY_WORDS})>)(?!\[REDACTED)[^<\n]{{3,}}"),
        r"\1[REDACTED]",
    ),
    (
        # `<add key="ApiKey" value="x"/>`, `- name: DB_PASSWORD, value: x`
        "xml-key-value",
        re.compile(
            rf"(?i)((?:key|name)=[\"'][\w:.-]{{0,40}}(?:{_SECRET_KEY_WORDS})[\w.-]{{0,20}}[\"']\s+"
            r"value=[\"'])(?!\[REDACTED)[^\"'\n]{3,}"
        ),
        r"\1[REDACTED]",
    ),
    (
        # the tools whose secret is an argument of its own
        "tool-secret",
        re.compile(
            r"(?i)(\bgh\s+secret\s+set\b[^\n|;&]*?\s(?:--body|-b)(?:\s+|=)"
            r"|--from-literal=[\w.-]+=|\bgit\s+config\s+(?:--\w+\s+)*\S*password\s+"
            r"|\bssh-keygen\b[^\n|;&]*?\s-N\s+|\bzip\b[^\n|;&]*?\s-P\s+"
            r"|\bpassword for [^:\n]{1,80}:[ \t]*|\bvault\s+kv\s+put\s+\S+\s+[\w.-]+="
            r"|\bsqlplus\s+(?:-\w+\s+)*[\w.]+/|\bjdbc:oracle:\w+:[\w.]+/|\bsudo\s+-\w*S\b[^\n|;&]*<<<\s*"
            r"|--secret-string(?:\s+|=)|\s-(?:store|key|src|dest)(?:store)?pass\s+"
            r"|\bset\s+(?:-\w+\s+)*(?-i:[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|KEY))\s+(?!=)"
            r"|\bsetx\s+\w*(?:TOKEN|SECRET|PASSWORD|KEY)\w*\s+(?!=)"
            r"|\bConvertTo-SecureString\s+(?:-String\s+)?)"
            r"(?!\[REDACTED)(\"[^\"\n]*\"|'[^'\n]*'|[^\s-]\S*)"
        ),
        r"\1[REDACTED]",
    ),
    (
        # `echo x | sudo -S true`
        "sudo-stdin",
        re.compile(
            r"(?i)\b((?:echo|printf)\s+(?:-\w+\s+)*[\"']?)(?!\[REDACTED)([^\s|\"']+)"
            r"([\"']?\s*\|\s*sudo\s+(?:-\w+\s+)*-\w*S)"
        ),
        r"\1[REDACTED]\3",
    ),
    (
        "cookie",
        re.compile(r"(?i)\b((?:set-)?cookie[\"']?\s*[:=]\s*[\"']?)[^\n\"']+"),
        r"\1[REDACTED:cookie]",
    ),
    (
        "connection-string",
        re.compile(
            r"(?i)\b(AccountKey|SharedAccessKey|SharedAccessSignature"
            r"|access_token|id_token|refresh_token|sessionid|sid"
            # names that code uses too: `key=customer_id`, `session=Session()`
            r"|(?<=[?&])(?:sig|signature|key|code|session)"
            r"|(?:sig|signature|key|code|session)(?==(?:[^;&\s\"'()]{0,200}\d|[A-Za-z]{20,})))=(?!\[REDACTED)"
            r"([^;&\s\"']{6,})"
        ),
        r"\1=[REDACTED]",
    ),
    (
        "db-password-flag",
        re.compile(
            r"(\b(?:mysql\w*|mariadb\w*|sshpass|redis-cli|mongo\w*)\b[^\n|;&]*?\s-[pa])"
            r"(?!assword)(\s*[^\s-]\S*)"
        ),
        r"\1[REDACTED]",
    ),
    (
        # sqlcmd, bcp, osql, isql, tsql: `-S server -U sa -P hunter2` (or `-Phunter2`)
        "user-password-flag",
        re.compile(
            r"(\s-[US]\s*[^\s-]\S*[^\n|;&]*?\s-P\s*)(?!\[REDACTED)(\"[^\"\n]*\"|'[^'\n]*'|[^\s-]\S*)"
        ),
        r"\1[REDACTED]",
    ),
    (
        # ... and the password given before the user
        "password-user-flag",
        re.compile(
            r"(\s-P\s*)(?!\[REDACTED)(\"[^\"\n]*\"|'[^'\n]*'|[^\s-]\S*)(?=[^\n|;&]*?\s-U\s*[^\s-])"
        ),
        r"\1[REDACTED]",
    ),
    (
        "login-password-flag",
        re.compile(r"(\blogin\b[^\n|;&]*?\s(?:-p|--password)(?:\s+|=))(?!\[REDACTED)(\S+)"),
        r"\1[REDACTED]",
    ),
    (
        # `vault login s.Abc123`: the token is the positional argument
        "vault-login",
        re.compile(r"(\bvault\s+login\s+(?:-\S+\s+)*)(?!\[REDACTED)(?![-\w]+=)([^\s-]\S*)"),
        r"\1[REDACTED]",
    ),
    (
        # `htpasswd -b file user pass`: with -b the password is on the command line
        "htpasswd",
        re.compile(r"(\bhtpasswd\s+(?:-\w+\s+)*-\w*b\w*\s+(?:-\w+\s+)*\S+\s+\S+\s+)(\S+)"),
        r"\1[REDACTED]",
    ),
    (
        # `net use Z: \\\\host\\share pass /user:x` and `net use ... /user:x pass`
        "net-use",
        re.compile(r"(?i)(\bnet\s+use\b[^\n|;&]*?/user:\S+\s+)(?!\[REDACTED)([^\s/]\S*)"),
        r"\1[REDACTED]",
    ),
    (
        "net-use-positional",
        re.compile(
            r"(?i)(\bnet\s+use\s+(?:\S+:\s+)?\\\\\S+\s+)(?!\[REDACTED)([^\s/*]\S*)"
            r"(?=\s+/user:)"
        ),
        r"\1[REDACTED]",
    ),
    (
        "prose-secret",
        re.compile(
            r"(?i)\b((?:password|passwd|passphrase|pwd|pw|secret|token|api[ _-]?key"
            r"|access[ _-]?key)"
            rf"\s+(?:is|was)\s+[\"'`]?)(?!{_ORDINARY}|{_CODE})(?!\[REDACTED)([^\s\"'`,;]{{4,}})"
        ),
        r"\1[REDACTED]",
    ),
    (
        # "log in with password hunter2", "using pw hunter2", "pw: hunter2"
        "prose-password",
        re.compile(
            r"(?i)\b((?:(?:with|using|use|via|and|the)\s+(?:(?:the|a|my|our)\s+)?"
            r"(?:password|passwd|passphrase|pwd|pw)|pw)(?:\s*[:=]\s*|\s+)[\"'`]?)"
            r"(?!\[REDACTED)(?!(?:is|was|for|from|in|to|of|on|the|and|or|that|if|when|auth\w*"
            r"|protect\w*|reset\w*|field|prompt|manager|file|hash\w*|based|change\w*|polic\w+"
            r"|check\w*|valid\w*|input|form|flow|login|stdin|env\w*|variable|store\w*)\b)"
            r"([^\s\"'`,;]{4,})"
        ),
        r"\1[REDACTED]",
    ),
    (
        # ``echo hunter2 | docker login --password-stdin``
        "password-stdin",
        re.compile(
            r"(?i)\b((?:echo|printf)\s+(?:-\w+\s+)*[\"']?)(?!\[REDACTED)([^\s|\"']+)"
            r"([\"']?\s*\|[^\n;&]*--password-stdin)"
        ),
        r"\1[REDACTED]\3",
    ),
    (
        # ~/.netrc: ``machine host login user password s3cret``
        "netrc",
        re.compile(
            r"(?im)(\bmachine\s+\S+\s+(?:login\s+\S+\s+)?password\s+"
            r"|^\s*(?:login\s+\S+\s+)?password\s+(?=\S+\s*$))(?!\[REDACTED)(\S+)"
        ),
        r"\1[REDACTED]",
    ),
    (
        "webhook",
        re.compile(
            r"(?i)https://(?:hooks\.slack\.com/(?:services|workflows|triggers)"
            r"|(?:\w+\.)?discord(?:app)?\.com/api/webhooks)/[^\s\"'<>]+"
        ),
        "[REDACTED:webhook]",
    ),
    (
        # ``openssl enc -k s3cret``, ``-pass pass:s3cret``, ``-passin pass:...``
        "openssl-pass",
        re.compile(
            r"(\bopenssl\b[^\n|;&]*?\s-k\s+|(?<![\w-])-pass(?:in|out)?\s+pass:)"
            r"(?!\[REDACTED)(\S+)"
        ),
        r"\1[REDACTED]",
    ),
    (
        "email",
        # the host must end in a name, so ``root@10.0.0.1`` (an ssh target) is not an email
        re.compile(
            r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
            r"\.[A-Za-z]{2,}\b"
        ),
        "[REDACTED:email]",
    ),
    (
        "private-ip",
        # RFC 1918 addresses: they describe somebody's network, not the problem at hand
        re.compile(
            r"(?<![\w.])(?:10(?:\.\d{1,3}){3}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}"
            r"|192\.168(?:\.\d{1,3}){2})(?!\.?\d)"
        ),
        "[REDACTED:private-ip]",
    ),
    (
        "internal-host",
        # ``db.internal``, ``build01.corp``, ``nas.local``: names that only resolve inside
        # an organisation. Not ``settings.local.json`` or ``threading.local()``.
        re.compile(
            r"(?i)(?<![\w.-])(?!(?:self|cls|this)\.)(?:[a-z0-9-]+\.)+"
            r"(?:internal|local|corp|lan)\b(?![\w(]|\.[a-z])"
        ),
        "[REDACTED:internal-host]",
    ),
)

_HEX_RE = re.compile(rf"\b[0-9a-fA-F]{{{HEX_MIN_LENGTH},}}\b")
#: Length of a full git commit id. Lower-case hex of exactly this length is left alone:
#: evidence is full of commit ids, and they identify nothing outside the repository.
GIT_SHA_LENGTH = 40
#: A bare AWS-style secret key: 40 characters of base64 with at least one ``/`` or ``+``.
_BASE64_40_RE = re.compile(r"(?<![A-Za-z0-9/+=])[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])")
#: Terminal control characters and invisible direction marks. Text from a transcript may
#: contain escape sequences that clear a screen or reorder what a reader sees.
_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])")
#: ... and characters that show as nothing (zero-width, fillers, Unicode tags), which make
#: two paths that look the same differ, hide a break inside a word, or carry hidden text.
_CONTROL_RE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u2028-\u202e\u2060-\u206f\u3164\ufeff\uffa0\ufff0-\ufffb"
    # tags and variation selectors: a hidden message to an agent that a reader never sees
    "\U000e0000-\U000e0fff]"
)
#: A payment card number: 13 to 19 digits, unbroken or in the groups cards are printed
#: in (4-4-4-1..7, or 4-6-5), with spaces or dashes. Only one that passes the Luhn
#: check is masked: most long numbers in a transcript are ids and timestamps.
_CARD_RE = re.compile(
    r"(?<![\w.+-])(?:\d{13,19}|\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}|\d{4}([ -])\d{6}\2\d{5})"
    r"(?![\w+-]|\.\d)"
)


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _card_sub(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    if len(set(digits)) < 2 or not _luhn(digits):
        return match.group(0)  # `0000000000000000`, an id, a timestamp
    return "[REDACTED:card-number]"


def strip_controls(text: str) -> str:
    """Remove ANSI escape sequences, C0/C1 controls (except newline and tab) and bidi marks."""
    if text.isascii() and text.isprintable():
        return text
    return _CONTROL_RE.sub("", _ANSI_RE.sub("", text))


def _hex_sub(match: re.Match[str]) -> str:
    token = match.group(0)
    if len(token) == GIT_SHA_LENGTH and token == token.lower():
        return token
    return "[REDACTED:hex]"


def _base64_sub(match: re.Match[str]) -> str:
    token = match.group(0)
    if (
        ("/" in token or "+" in token)
        and any(c.isdigit() for c in token)
        and any(c.islower() for c in token)
        and any(c.isupper() for c in token)
        and shannon_entropy(token) >= ENTROPY_MIN_BITS
    ):
        return "[REDACTED:high-entropy]"
    return token


_ENTROPY_RE = re.compile(rf"[A-Za-z0-9+_=-]{{{ENTROPY_MIN_LENGTH},}}")
_HOME_RES = (
    # Windows first: in C:/Users/me the POSIX rule would otherwise leave "C:~"
    # (with a space in the name, `C:\\Users\\Jane Doe\\x`, where a separator ends it)
    re.compile(
        r"(?i)\b[A-Za-z]:(?:\\+|/)Users(?:\\+|/)"
        r"(?:[^\\/\s:\"'`<>|]+(?: [^\\/\s:\"'`<>|]+){1,2}(?=[\\/])|[^\\/\s:\"'`<>|]+)"
    ),
    re.compile(r"(?<![\w.~-])(?:/mnt|/cygdrive)?/[A-Za-z]/Users/[^/\s:\"'`<>|]+"),
    # the directory Claude Code names after a working directory
    re.compile(r"(?<=[\\/])(?:[A-Za-z]-)?-(?:home|Users)-[A-Za-z0-9_.]+(?=-)"),
    re.compile(r"(?i)\\\\+[\w.-]+\\+Users\\+[^\\/\s:\"'`<>|]+"),
    re.compile(r"(?<![\w.~-])(?:/var)?/(?:home|Users)/[^/\s:\"'`<>|]+"),
    re.compile(r"(?<![\w.~-])/root(?=/|\b)"),
)

#: Names of the redaction rules, in application order (documented in methodology.md).
RULE_NAMES: tuple[str, ...] = (
    *(name for name, _, _ in _RULES),
    "hex",
    "high-entropy",
    "home-dir",
)


def shannon_entropy(text: str) -> float:
    """Shannon entropy of ``text`` in bits per character."""
    if not text:
        return 0.0
    total = len(text)
    return -sum((n / total) * math.log2(n / total) for n in Counter(text).values())


def _entropy_sub(match: re.Match[str]) -> str:
    token = match.group(0)
    if (
        any(c.isdigit() for c in token)
        and any(c.islower() for c in token)
        and any(c.isupper() for c in token)
        and shannon_entropy(token) >= ENTROPY_MIN_BITS
    ):
        return "[REDACTED:high-entropy]"
    return token


def redact_home(text: str, home: Path | str | None = None) -> str:
    """Replace home directories (the real one and anything that looks like one) with ``~``."""
    actual = str(home if home is not None else Path.home())
    if len(actual) > 1:
        text = text.replace(actual, "~")
    for pattern in _HOME_RES:
        text = pattern.sub("~", text)
    return text


#: Longest run without whitespace that is still read; anything longer is replaced.
MAX_TOKEN_CHARS = 4096
_LONG_TOKEN_RE = re.compile(rf"\S{{{MAX_TOKEN_CHARS + 1},}}")


def _long_token_sub(match: re.Match[str]) -> str:
    return f"[REDACTED:{len(match.group(0))} characters]"


_KEY_END_RE = re.compile(r"-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----")
_KEY_LINE_RE = re.compile(r"[A-Za-z0-9+/=]{8,}[\s>|]*$")


def _mask_key_tail(text: str) -> str:
    """Mask the rest of a private key whose first lines were cut off with the middle of a
    long output: the base64 lines above an END line that has no BEGIN."""
    if "PRIVATE KEY" not in text:
        return text
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if not _KEY_END_RE.search(line):
            continue
        lines[index] = _KEY_END_RE.sub("[REDACTED:private-key]", line)
        above = index - 1
        while above >= 0 and _KEY_LINE_RE.search(lines[above]):
            lines[above] = _KEY_LINE_RE.sub("[REDACTED:private-key]", lines[above])
            above -= 1
    return "\n".join(lines)


def redact(text: str, home: Path | str | None = None) -> str:
    """Return ``text`` with secrets, emails and home directories masked."""
    text = strip_controls(text)
    # An unbroken run of several kilobytes is a blob (base64, a minified bundle), never
    # something to show, and the patterns below must not be made to chew through it.
    text = _LONG_TOKEN_RE.sub(_long_token_sub, text)
    for _name, pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    text = _mask_key_tail(text)
    text = _CARD_RE.sub(_card_sub, text)
    text = _HEX_RE.sub(_hex_sub, text)
    text = _BASE64_40_RE.sub(_base64_sub, text)
    text = _ENTROPY_RE.sub(_entropy_sub, text)
    return redact_home(text, home)


def truncate(text: str, limit: int = DEFAULT_EXCERPT_CHARS) -> str:
    """Cut ``text`` to at most ``limit`` characters, marking the cut with an ellipsis."""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    return text[: max(limit - 1, 0)].rstrip() + ELLIPSIS


_BLANK_LINES_RE = re.compile(r"\n\s*\n+")
_TRAILING_WS_RE = re.compile(r"[ \t]+\n")
_WS_RE = re.compile(r"\s+")


def excerpt(text: str, limit: int = DEFAULT_EXCERPT_CHARS, home: Path | str | None = None) -> str:
    """Redact, tidy whitespace and truncate a multi-line excerpt.

    Redaction runs before truncation so a secret can never be cut in half and
    slip past the patterns. Long inputs keep their head and tail (errors tend
    to be at the end of command output).
    """
    text = text.strip()
    budget = max(limit * 8, 2000)
    if len(text) > budget:
        text = text[: budget // 2] + "\n" + text[-budget // 2 :]
    text = redact(text, home)
    text = _TRAILING_WS_RE.sub("\n", text)
    text = _BLANK_LINES_RE.sub("\n", text).strip()
    if len(text) <= limit:
        return text
    head = max(limit // 3, 1)
    tail = max(limit - head - 3, 1)
    return f"{text[:head].rstrip()} {ELLIPSIS} {text[-tail:].lstrip()}"[: max(limit, 0)]


def one_line(text: str, limit: int = DEFAULT_EXCERPT_CHARS, home: Path | str | None = None) -> str:
    """Redact, collapse all whitespace to single spaces and truncate (for inline quotes)."""
    text = text.strip()
    if len(text) > max(limit * 8, 2000):
        text = text[: max(limit * 8, 2000)]
    return truncate(_WS_RE.sub(" ", redact(text, home)).strip(), limit)
