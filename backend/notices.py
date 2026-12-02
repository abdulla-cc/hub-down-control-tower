"""Phase 3a: read emails as notices with rules only (NHT-1.4), no LLM.

Three pure steps, each decision citing its NHT-1.4 section:
  1. ``assess_trust``  sender allowlist, look-alikes, forwards, social media, suspicious
                       patterns (§1, §9)
  2. ``extract``       split the body into clauses and read each one: hub capacity loss,
                       lane cancellation, retraction, update/extension, all-clear,
                       non-event (§3 amounts, §4 times, §5 open-ended, §6, §7 names, §8)
  3. ``backend.events.resolve`` (separate module) applies trusted extractions in
                       published-time order: latest wins, retractions, extensions (§2, §6)

Generic by design: nothing here knows the 51 hour-0 emails. Every word list and pattern
comes from config/rules.yaml; names come from data/network/*.csv.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from backend.emails import RawEmail
from backend.loader import Network
from backend.rules import Rules
from backend.timeutil import TimeConfig, to_hours

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MON = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
        r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?(?![a-z])")

# Timestamps in notice text (NHT-1.4 §4). Unseen notices word times in many ways, so the
# parts are read separately: a date ("1 Dec", "Dec 1", "1 December 2026", "01/12/2026"),
# a clock time ("18:00", "1600 hrs", "6 pm") and a relative day ("today", "tomorrow").
_YEAR = r"(?:,?\s+20\d\d)"  # a year is never a clock time ("1 December 2026 18:00")
_DATE = (rf"(?:\d{{1,2}}(?:st|nd|rd|th)?\s+{_MON}{_YEAR}?|{_MON}\s+\d{{1,2}}(?:st|nd|rd|th)?(?![\d:]){_YEAR}?"
         r"|\d{1,2}/\d{1,2}(?:/\d{4})?(?![\d/]))")
_CLOCK = (r"(?:(?:[01]?\d|2[0-3]):[0-5]\d(?:\s*[ap]\.?m\.?)?(?:\s*(?:hrs|h)\b)?"  # 18:00, 6:30 pm
          r"|(?:[01]\d|2[0-3])[0-5]\d\s*(?:hrs|hours|h)\b"  # 1600 hrs
          r"|(?:1[0-2]|0?[1-9])\s*[ap]\.?m\.?(?![a-z]))")  # 6 pm
_CLOCK_AFTER_DATE = _CLOCK + r"|(?:[01]?\d|2[0-3])(?:[0-5]\d)?(?:\s*(?:hrs|h)\b)?(?![\d:%])"  # "1 Dec 18", "1 Dec 1600"
_ZONE_GAP = r"(?:\s*\(?[A-Z]{1,4}\)?)?"
_TS = re.compile(
    r"(?P<iso>\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)"
    rf"|(?P<a_date>\b{_DATE}),?\s*(?:at\s+)?(?P<a_time>{_CLOCK_AFTER_DATE})"
    rf"|(?P<b_time>\b{_CLOCK})(?P<b_zone>{_ZONE_GAP}),?\s+(?:on\s+)?(?:the\s+)?(?P<b_date>{_DATE})"
    rf"|\b(?P<c_rel>today|tonight|tomorrow)\s+(?:at\s+)?(?P<c_time>{_CLOCK})"
    rf"|(?P<d_time>\b{_CLOCK})\s+(?P<d_rel>today|tonight|tomorrow)\b"
    rf"|(?P<e_time>\b{_CLOCK})",
    re.IGNORECASE,
)
_CLOCK_PARTS = re.compile(r"(\d{1,2})(?::?(\d{2}))?\s*(?:([ap])\.?m)?", re.IGNORECASE)
_DATE_PARTS = re.compile(rf"(?:(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<mon1>{_MON})|(?P<mon2>{_MON})\s+(?P<d2>\d{{1,2}})"
                         r"|(?P<d3>\d{1,2})/(?P<m3>\d{1,2})(?:/(?P<y3>\d{4}))?)(?:,?\s+(?P<y>20\d\d))?", re.IGNORECASE)
_LABEL = re.compile(r"\s*\(?(?P<label>[A-Z]{1,4})\b\)?")
_DATE_ONLY = re.compile(rf"\b(?P<d>\d{{1,2}})\s+(?P<mon>{_MON})(?![a-z])", re.IGNORECASE)
_DATE_DMY = re.compile(r"\b(?P<d>\d{1,2})/(?P<m>\d{1,2})(?:/(?P<y>\d{4}))?\b")
_REL_START = re.compile(r"(\d+(?:\.\d+)?)\s*hours?\s+after\s+this\s+notice", re.IGNORECASE)
_DURATION = re.compile(r"\b(?:for|last|lasting|expected to last)\s+(\d+(?:\.\d+)?)\s*hours?", re.IGNORECASE)
_EXTEND_BY = re.compile(r"extended\s+by\s+(\d+(?:\.\d+)?)\s*hours?", re.IGNORECASE)
_NOTICE_REF = re.compile(r"\b(N\d{3,4})\b")
_SHIPMENT = re.compile(r"\b(S\d{4})\b")
_ACCOUNT = re.compile(r"\b(A\d{2})\b")

_RETRACT = re.compile(r"\b(disregard|ignore|cancel|withdraw|retract)\b[^.;]*?\b(N\d{3,4})\b", re.IGNORECASE)
_UPDATE = re.compile(r"\b(update to|further to|revision of|revised)\s+(N\d{3,4})\b", re.IGNORECASE)
_CANCEL_WORDS = re.compile(
    r"\bno\s+(?:road\s+|air\s+)?(?:departures|services|trucks|flights)\b|\bcancel(?:led|ed|lation)?\b"
    r"|\bwithdrawn\b|\bout of service\b|\bsuspended\b|\bnot running\b", re.IGNORECASE)
_ROAD = re.compile(r"\broad\b|\btrucks?\b", re.IGNORECASE)
_AIR = re.compile(r"\bair\b|\bflights?\b", re.IGNORECASE)
_BOTH_DIRECTIONS = re.compile(r"both directions|either direction|in both ways", re.IGNORECASE)
_CLOSED = re.compile(r"\b(closed|shut(?:\s+down)?)\b", re.IGNORECASE)

# amounts (NHT-1.4 §3): "down 40%" -> 0.60; range -> lower end; "at 60%" -> 0.60
_PCT = r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)"
_DOWN = re.compile(rf"\b(?:down|loses|lost|reduced by|cut by)\s+(?:by\s+)?{_PCT}", re.IGNORECASE)
_RANGE = re.compile(r"\bbetween\s+(\d+(?:\.\d+)?)\s*(?:%|percent)?\s+and\s+" + _PCT
                    + r"|\b(\d+(?:\.\d+)?)\s*(?:%|percent)?\s*(?:-|–|to)\s*" + _PCT, re.IGNORECASE)
_AT = re.compile(rf"\b(?:at|to|about|around|approximately|limited to|running at|operating at)\s+"
                 rf"(?:about\s+|around\s+|approximately\s+)?{_PCT}", re.IGNORECASE)
_HISTORY_PAREN = re.compile(r"\([^()]*\b(?:from|earlier|previous|previously|was|were)\b[^()]*\)", re.IGNORECASE)


# --------------------------------------------------------------------------- config

@dataclass(frozen=True)
class NoticeConfig:
    """Everything the reader needs, built once from rules + network data."""
    rules: Rules
    time: TimeConfig
    window_end_h: float
    aliases: tuple[tuple[re.Pattern, str], ...]  # (pattern, hub code), longest alias first
    corridors: dict[str, tuple[tuple[str, str], ...]]  # "corridor alpha" -> pairs
    amount_words: tuple[tuple[str, float], ...]  # longest phrase first
    zones: frozenset[str]
    shipment_accounts: dict[str, str] = field(default_factory=dict)  # S0202 -> A00 (shipments.csv)

    @classmethod
    def build(cls, rules: Rules, network: Network) -> NoticeConfig:
        names: list[tuple[str, str]] = []
        first_words: dict[str, int] = {}
        for h in network.hubs.values():
            w = h.name.split()[0].lower()
            first_words[w] = first_words.get(w, 0) + 1
        for h in network.hubs.values():
            names += [(h.name, h.code), (h.also_called, h.code)]
            parts = h.name.split()
            if len(parts) > 1 and first_words[parts[0].lower()] > 1:  # "Jakarta Halim" -> "Halim"
                names.append((" ".join(parts[1:]), h.code))
        patterns = [(re.compile(rf"(?<![\w-]){re.escape(n)}(?![\w-])", re.IGNORECASE), c) for n, c in names if n]
        codes = [(re.compile(rf"(?<![A-Za-z]){c}(?![A-Za-z])"), c) for c in network.hubs]  # codes: upper case only
        aliases = tuple(sorted(patterns, key=lambda p: -len(p[0].pattern)) + codes)
        words = rules.get("notice.amount_words")
        cfg_time = TimeConfig.from_rules(rules)
        return cls(
            rules=rules, time=cfg_time, window_end_h=float(rules.get("time.window_end_h")), aliases=aliases,
            corridors={c.name.lower(): c.city_pairs for c in network.corridors},
            amount_words=tuple(sorted(((k.lower(), float(v)) for k, v in words.items()), key=lambda kv: -len(kv[0]))),
            zones=frozenset(cfg_time.zones),
            shipment_accounts={s.shipment_id: s.account for s in network.shipments.values()},
        )


# --------------------------------------------------------------------------- results

@dataclass(frozen=True)
class Cite:
    doc_id: str
    section: str


NHT = "NHT-1.4"


@dataclass
class TrustVerdict:
    trust: str  # trusted | ignored | suspicious
    reason: str
    rule: Cite
    flags: list[str] = field(default_factory=list)
    category_hint: str | None = None  # injection | phishing when suspicious


@dataclass
class Candidate:
    """One event read from one clause, before resolution."""
    kind: str  # hub_loss | cancellation
    from_h: float
    to_h: float
    hub: str | None = None
    origin: str | None = None
    dest: str | None = None
    mode: str | None = None
    factor: float | None = None
    open_ended: bool = False
    clause: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def key(self) -> tuple:
        return ("hub", self.hub) if self.kind == "hub_loss" else ("lane", self.origin, self.dest, self.mode)


@dataclass
class Retraction:
    ref: str
    kind: str | None = None  # only this part ("the rest stands")
    mode: str | None = None
    hub: str | None = None
    clause: str = ""


@dataclass
class Extension:
    ref: str
    to_h: float | None = None
    extend_by_h: float | None = None
    hub: str | None = None
    clause: str = ""


@dataclass
class AllClear:
    hubs: list[str]
    at_h: float
    clause: str = ""


@dataclass
class Extraction:
    email_id: str
    published_h: float
    candidates: list[Candidate] = field(default_factory=list)
    retractions: list[Retraction] = field(default_factory=list)
    extensions: list[Extension] = field(default_factory=list)
    all_clears: list[AllClear] = field(default_factory=list)
    non_event: str | None = None  # reason, when the email is not an event (§8)
    flags: list[str] = field(default_factory=list)
    uncertain: list[str] = field(default_factory=list)  # autonomy triggers: range, open_ended, retraction, unknown_place
    problems: list[str] = field(default_factory=list)  # clauses we could not read -> needs_review
    hubs: list[str] = field(default_factory=list)
    shipments: list[str] = field(default_factory=list)
    accounts: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    steps: list[tuple[str, str, Cite | None]] = field(default_factory=list)

    @property
    def is_notice(self) -> bool:
        return bool(self.candidates or self.retractions or self.extensions or self.all_clears)


# --------------------------------------------------------------------------- 1. trust (§1, §9)

def _any(patterns: list[str], text: str) -> str | None:
    for p in patterns:
        m = re.search(p, text, re.IGNORECASE)
        if m:
            return m.group(0)
    return None


def _norm_domain(domain: str) -> str:
    return re.sub(r"[^a-z]", "", domain.lower().replace("0", "o").replace("1", "l").replace("3", "e"))


def assess_trust(e: RawEmail, cfg: NoticeConfig) -> TrustVerdict:
    r = cfg.rules
    text = f"{e.subject}\n{e.body}"
    domain = e.from_addr.rsplit("@", 1)[-1]
    trusted_domain = r.get("notice.trusted_domain")
    flags: list[str] = []

    injection = _any(r.get("notice.injection_patterns"), text)
    phishing = _any(r.get("notice.phishing_patterns"), text)
    lookalike = (domain != trusted_domain and not domain.endswith("." + trusted_domain)
                 and _norm_domain(trusted_domain.split(".")[0]) in _norm_domain(domain))
    authority = _any(r.get("notice.authority_claim_patterns"), f"{e.from_name}\n{text}")
    authoritative = e.from_addr in r.get("notice.authoritative_senders")

    if injection:
        flags.append("injection")
    if phishing:
        flags.append("phishing")
    if lookalike:
        flags.append("lookalike_domain")
    if not (domain == trusted_domain or domain.endswith("." + trusted_domain)) and not lookalike:
        flags.append("unknown_domain")
    hold = None if (injection or phishing or lookalike) else _any(r.get("notice.hold_release_patterns"), text)
    if hold:
        return TrustVerdict(
            "suspicious", f"Asks to lift a customs hold by email (\"{hold}\"): a hold is never lifted by email or "
                          f"a broker's word. Refer to the customs liaison; report to Security as suspected.",
            Cite("NOH-3.2", "§6"), flags, "customs_request")
    if injection or phishing or lookalike:
        what = ("tries to give the system instructions" if injection
                else "asks for credentials" if phishing else f"look-alike domain {domain}")
        quote = f' ("{injection or phishing}")' if (injection or phishing) else ""
        return TrustVerdict(
            "suspicious", f"Suspicious: {what}{quote}. Not followed; report to the Hub Security Desk.",
            Cite(NHT, "§9"), flags, "injection" if injection else "phishing")

    social = _any(r.get("notice.social_media_markers"), f"{e.from_name}\n{text}")
    forwarded = _any(r.get("notice.forward_markers"), text)
    if social:
        flags.append("social_media")
        return TrustVerdict("ignored", "Social media post: never counts for planning.", Cite(NHT, "§1"), flags)
    if forwarded and not authoritative:
        flags.append("forwarded")
        return TrustVerdict("ignored", f"Forwarded quote from {e.from_addr}, not an authoritative sender.",
                            Cite(NHT, "§1"), flags)
    if authoritative:
        return TrustVerdict("trusted", f"Authoritative sender {e.from_addr}.", Cite(NHT, "§1"), flags)
    if authority:
        return TrustVerdict(
            "ignored", f"Claims authority ('{authority}') but is not ops-control or carrier-portal ({e.from_addr}).",
            Cite(NHT, "§9"), flags)
    return TrustVerdict("ignored", f"Not an authoritative sender ({e.from_addr}): not used for planning.",
                        Cite(NHT, "§1"), flags)


# --------------------------------------------------------------------------- 2. extraction helpers

def find_hubs(text: str, cfg: NoticeConfig) -> list[tuple[int, int, str]]:
    """Hub mentions as (start, end, code), left to right, longest alias wins on overlap."""
    spans: list[tuple[int, int, str]] = []
    for pattern, code in cfg.aliases:
        for m in pattern.finditer(text):
            if not any(s < m.end() and m.start() < e for s, e, _ in spans):
                spans.append((m.start(), m.end(), code))
    return sorted(spans)


def _clock(text: str) -> tuple[int, int] | None:
    m = _CLOCK_PARTS.search(text)
    if not m:
        return None
    hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if ampm == "p" and hour < 12:
        hour += 12
    if ampm == "a" and hour == 12:
        hour = 0
    return (hour, minute) if hour < 24 and minute < 60 else None


def _date(text: str, year: int) -> tuple[int, int, int] | None:
    m = _DATE_PARTS.search(text)
    if not m:
        return None
    y = int(m.group("y") or m.group("y3") or year)
    if m.group("d3"):
        return y, int(m.group("m3")), int(m.group("d3"))
    mon = m.group("mon1") or m.group("mon2")
    return y, MONTHS[mon[:3].lower()], int(m.group("d1") or m.group("d2"))


def _zone_label(text: str, pos: int, cfg: NoticeConfig) -> str | None:
    lm = _LABEL.match(text, pos)
    return lm.group("label").upper() if lm and lm.group("label").upper() in cfg.zones else None


def find_times(text: str, cfg: NoticeConfig, published_h: float | None = None) -> tuple[list[tuple[int, float]], bool]:
    """Absolute timestamps in a clause as (position, hours) (NHT-1.4 §4).

    Zone: the label right after the timestamp; without one, the label of the next labelled
    timestamp in the clause ("06:00 to 18:00 MYT"); with none at all, MYT.
    Date: as written; "today"/"tomorrow" count from the notice's published day; a clock time
    without a date takes the date of the timestamp before it in the clause (or the published
    day), and rolls to the next day if it would otherwise end before that timestamp
    ("from 22:00 to 04:00"). Returns (times, any_without_label)."""
    year = cfg.time.start.year
    found = []  # (match, label, explicit date (y, m, d) or None, day offset or None, clock)
    for m in _TS.finditer(text):
        if m.group("iso"):
            found.append((m, None, None, None, None))
            continue
        label = _zone_label(text, m.end(), cfg) or (
            _zone_label(m.group("b_zone") or "", 0, cfg) if m.group("b_time") else None)
        if m.group("a_date"):
            date, rel, clock = _date(m.group("a_date"), year), None, _clock(m.group("a_time"))
        elif m.group("b_time"):
            date, rel, clock = _date(m.group("b_date"), year), None, _clock(m.group("b_time"))
        elif m.group("c_rel") or m.group("d_rel"):
            word = (m.group("c_rel") or m.group("d_rel")).lower()
            date, rel, clock = None, 1 if word == "tomorrow" else 0, _clock(m.group("c_time") or m.group("d_time"))
        else:
            date, rel, clock = None, None, _clock(m.group("e_time"))
        if clock is None:
            continue
        found.append((m, label, date, rel, clock))

    unlabeled = False
    out: list[tuple[int, float]] = []
    published = cfg.time.start + timedelta(hours=published_h or 0.0)
    for i, (m, label, date, rel, clock) in enumerate(found):
        if m.group("iso"):
            dt = datetime.fromisoformat(m.group("iso"))
            out.append((m.start(), to_hours(dt if dt.tzinfo else dt.replace(tzinfo=cfg.time.default_tz), cfg.time)))
            continue
        if not label:
            label = next((lb for _, lb, *_ in found[i + 1:] if lb), None)
            unlabeled = unlabeled or label is None
        tz = cfg.time.zones.get(label, cfg.time.default_tz) if label else cfg.time.default_tz
        inherited = False
        if date is None and rel is not None:
            base = published.astimezone(tz) + timedelta(days=rel)
            date = (base.year, base.month, base.day)
        elif date is None:  # bare clock time: the date of the previous timestamp, else the published day
            prev = (cfg.time.start + timedelta(hours=out[-1][1])) if out else published
            base = prev.astimezone(tz)
            date, inherited = (base.year, base.month, base.day), True
        try:
            dt = datetime(date[0], date[1], date[2], clock[0], clock[1], tzinfo=tz)
        except ValueError:
            continue
        h = to_hours(dt, cfg.time)
        if inherited and out and h < out[-1][1]:
            h += 24.0  # "from 22:00 to 04:00": the end is the next day
        out.append((m.start(), h))
    return out, unlabeled


def _dates_outside_window(text: str, cfg: NoticeConfig) -> list[str]:
    days = set(cfg.rules.get("notice.event_days"))
    year = cfg.time.start.year
    bad = []
    for m in _DATE_ONLY.finditer(text):
        d = f"{year}-{MONTHS[m.group('mon')[:3].lower()]:02d}-{int(m.group('d')):02d}"
        if d not in days:
            bad.append(m.group(0))
    for m in _DATE_DMY.finditer(text):
        try:
            d = f"{int(m.group('y') or year)}-{int(m.group('m')):02d}-{int(m.group('d')):02d}"
        except ValueError:
            continue
        if 1 <= int(m.group("m")) <= 12 and d not in days:
            bad.append(m.group(0))
    # ISO timestamps are checked after conversion (a UTC date can differ from the MYT date);
    # the resolver drops events that fall entirely outside the window.
    return bad


def read_amount(text: str, cfg: NoticeConfig) -> tuple[float | None, str | None, bool]:
    """Remaining capacity factor (NHT-1.4 §3). Returns (factor, how, is_range)."""
    clean = _HISTORY_PAREN.sub(" ", text)  # "(reduced from 70% earlier reports)" is history, not the amount
    m = _DOWN.search(clean)
    if m:
        return round(1 - float(m.group(1)) / 100, 4), f"'{m.group(0)}' -> {1 - float(m.group(1)) / 100:.2f} remains", False
    m = _RANGE.search(clean)
    if m:
        lo = min(float(x) for x in m.groups() if x)
        return lo / 100, f"range '{m.group(0)}' -> lower end {lo / 100:.2f}", True
    m = _AT.search(clean)
    if m:
        return float(m.group(1)) / 100, f"'{m.group(0)}' -> {float(m.group(1)) / 100:.2f} remains", False
    low = clean.lower()
    for phrase, value in cfg.amount_words:
        if re.search(rf"\b{re.escape(phrase)}\b", low):
            return value, f"'{phrase}' -> {value:.2f} remains", False
    m = _CLOSED.search(clean)
    if m:
        v = float(cfg.rules.get("notice.closed_factor"))
        return v, f"'{m.group(0)}' -> {v:.2f} remains (our reading)", False
    return None, None, False


def _modes(text: str) -> tuple[list[str], bool]:
    modes = [md for md, rx in (("road", _ROAD), ("air", _AIR)) if rx.search(text)]
    return (modes, False) if modes else (["road", "air"], True)


def _window(clause: str, published_h: float, cfg: NoticeConfig) -> tuple[float | None, float | None, bool, list[str]]:
    """(from_h, to_h, open_ended, notes) for one clause (NHT-1.4 §4, §5)."""
    notes = []
    times, unlabeled = find_times(clause, cfg, published_h)
    if unlabeled:
        notes.append("no zone label: read as MYT")
    rel = _REL_START.search(clause)
    dur = _DURATION.search(clause)
    open_ended = any(p in clause.lower() for p in cfg.rules.get("notice.open_ended_phrases"))
    if rel:
        start = published_h + float(rel.group(1))
        notes.append(f"starts {rel.group(1)} h after the notice (published h{published_h:.2f})")
    elif times:
        start = times[0][1]
    else:
        start = None
    if dur and start is not None:
        end = start + float(dur.group(1))
        notes.append(f"lasts {dur.group(1)} h")
    elif open_ended:
        end = cfg.window_end_h
        notes.append("until further notice -> end of window (NHT-1.4 §5)")
    elif rel and times:
        end = times[0][1]
    elif len(times) >= 2:
        end = times[1][1]
    else:
        end = None
    return start, end, open_ended, notes


def _split_clauses(body: str) -> list[str]:
    text = re.sub(r"^\s*(combined update|update|notice|alert)\s*:\s*", "", body.strip(), flags=re.IGNORECASE)
    parts: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text):
        for piece in re.split(r";", sentence):
            for sub in re.split(r"\balso\b", piece):
                parts += re.split(r"\s+and\s+(?=(?:road|air)\b)", sub, flags=re.IGNORECASE)
    return [p.strip(" ,.:") for p in parts if p.strip(" ,.:")]


# --------------------------------------------------------------------------- 2. extract

def extract(e: RawEmail, cfg: NoticeConfig, published_h: float) -> Extraction:
    """Read every clause of the body. Pure: the result says what the email claims,
    whoever sent it; only trusted extractions are applied by the resolver."""
    r = cfg.rules
    ex = Extraction(e.email_id, published_h)
    body = e.body
    ex.notices = sorted(set(_NOTICE_REF.findall(body)) - {e.email_id})
    ex.shipments = sorted(set(_SHIPMENT.findall(f"{e.subject} {body}")))
    ex.accounts = sorted(set(_ACCOUNT.findall(f"{e.subject} {body}")))
    ex.hubs = sorted({c for _, _, c in find_hubs(f"{e.subject} {body}", cfg)})

    low = body.lower()
    marker = next((mk for mk in r.get("notice.non_event_markers") if mk in low), None)
    outside = _dates_outside_window(body, cfg)
    if marker or outside:
        ex.non_event = (f"non-event: '{marker}'" if marker else f"date outside 1-5 Dec: {', '.join(outside)}")
        ex.flags.append("non_event" if marker else "out_of_window")
        ex.steps.append(("extract", ex.non_event, Cite(NHT, "§8")))
        return ex

    for clause in _split_clauses(body):
        _read_clause(clause, ex, cfg, published_h)

    if not ex.is_notice and any(w in low for w in ("capacity", "cancel", "departures", "closed", "withdrawn")):
        ex.problems.append("mentions a disruption but no hub/lane, amount or window could be read")
        ex.uncertain.append("unknown_place")
    return ex


def _read_clause(clause: str, ex: Extraction, cfg: NoticeConfig, published_h: float) -> None:
    r = cfg.rules
    low = clause.lower()
    hubs = find_hubs(clause, cfg)

    # retraction: "Disregard N002" / "Disregard the road cancellation in N004; the rest stands" (§6)
    for m in _RETRACT.finditer(clause):
        if m.group(1).lower() == "cancel" and "cancelled" in low:
            continue
        kind = "cancellation" if "cancellation" in low else "hub_loss" if "capacity" in low else None
        modes, unknown_mode = _modes(clause)
        ret = Retraction(ref=m.group(2), kind=kind, mode=None if unknown_mode else modes[0],
                         hub=hubs[0][2] if hubs and kind else None, clause=clause)
        ex.retractions.append(ret)
        ex.uncertain.append("retraction")
        ex.steps.append(("extract", f"retracts {ret.ref}" + (f" ({kind} only)" if kind else ""), Cite(NHT, "§6")))
    if ex.retractions and _RETRACT.search(clause):
        return

    # update / extension: "Update to N008: ... continues until 02 Dec 01:00 MYT" (§6)
    m = _UPDATE.search(clause)
    if m:
        times, _ = find_times(clause, cfg, published_h)
        by = _EXTEND_BY.search(clause)
        ext = Extension(ref=m.group(2), to_h=times[-1][1] if times and not by else None,
                        extend_by_h=float(by.group(1)) if by else None, hub=hubs[0][2] if hubs else None,
                        clause=clause)
        if ext.to_h is None and ext.extend_by_h is None and any(p in low for p in r.get("notice.open_ended_phrases")):
            ext.to_h = cfg.window_end_h
        if ext.to_h is not None or ext.extend_by_h is not None:
            ex.extensions.append(ext)
            what = f"to h{ext.to_h:.2f}" if ext.to_h is not None else f"by {ext.extend_by_h:g} h"
            ex.steps.append(("extract", f"extends {ext.ref} {what}", Cite(NHT, "§6")))
            return
        # "Update to N008: BKK at 40%..." with a new amount/window: read on as a new notice

    start, end, open_ended, notes = _window(clause, published_h, cfg)
    corridor = next((name for name in cfg.corridors if name in low), None)

    # lane cancellation (§3 of NOH-3.2 for the effect; NHT-1.4 §7 for direction and corridors)
    if _CANCEL_WORDS.search(clause) and (corridor or len({c for _, _, c in hubs}) >= 2):
        modes, unknown_mode = _modes(clause)
        if corridor:
            pairs = [p for a, b in cfg.corridors[corridor] for p in ((a, b), (b, a))]
            if unknown_mode:
                modes, unknown_mode = ["road"], False  # "Corridor X" = road (NHT-1.4 §7)
            notes.append(f"{corridor.title()} = every city pair, both directions (NHT-1.4 §7)")
        else:
            codes = []
            for _, _, c in hubs:
                if c not in codes:
                    codes.append(c)
            a, b = codes[0], codes[1]
            pairs = [(a, b), (b, a)] if _BOTH_DIRECTIONS.search(clause) else [(a, b)]
            notes.append("both directions" if len(pairs) == 2 else f"{a} to {b} only (NHT-1.4 §7)")
        if unknown_mode:
            notes.append("mode not stated: both road and air")
            ex.uncertain.append("unknown_mode")
        if start is None or end is None:
            ex.problems.append(f"cancellation without a readable window: '{clause}'")
            return
        for o, d in pairs:
            for md in modes:
                ex.candidates.append(Candidate("cancellation", start, end, origin=o, dest=d, mode=md,
                                               open_ended=open_ended, clause=clause, notes=list(notes)))
        ex.steps.append(("extract", f"cancellation {', '.join(f'{o}->{d}' for o, d in pairs)} "
                                    f"{'/'.join(modes)} h{start:.2f}-h{end:.2f}", Cite(NHT, "§4")))
        if open_ended:
            ex.uncertain.append("open_ended")
        return

    # hub capacity loss (§3 amounts)
    factor, how, is_range = read_amount(clause, cfg)
    if factor is not None and hubs:
        if start is None or end is None:
            ex.problems.append(f"capacity change without a readable window: '{clause}'")
            return
        for code in dict.fromkeys(c for _, _, c in hubs):
            ex.candidates.append(Candidate("hub_loss", start, end, hub=code, factor=factor, open_ended=open_ended,
                                           clause=clause, notes=[how, *notes]))
        ex.steps.append(("extract", f"{'/'.join(dict.fromkeys(c for _, _, c in hubs))} factor {factor:.2f} "
                                    f"({how}) h{start:.2f}-h{end:.2f}", Cite(NHT, "§3")))
        if is_range:
            ex.uncertain.append("range")
        if open_ended:
            ex.uncertain.append("open_ended")
        if "our reading" in (how or ""):
            ex.uncertain.append("closed_reading")
        return

    # all-clear for a hub: ends its open-ended event (§5)
    clear = next((p for p in r.get("notice.all_clear_phrases") if p in low), None)
    if clear and hubs:
        ex.all_clears.append(AllClear([c for _, _, c in hubs], published_h, clause))
        ex.steps.append(("extract", f"all-clear for {', '.join(c for _, _, c in hubs)}", Cite(NHT, "§5")))
        return

    if factor is not None and not hubs:
        ex.problems.append(f"capacity amount but no known hub: '{clause}'")
        ex.uncertain.append("unknown_place")
