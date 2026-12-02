"""Phase 3d: the shared retrieval index (RAG base) - BM25 over cited passages.

Corpus (Team Handbook §6): the knowledge base, the emails, the name tables, and later
our own plan data. Every passage carries what a citation needs: doc ID + section (or
email ID), version, date and status, so callers can prefer the newest document and say
which one it replaced.

Chunking is generic, so the hour-5 memo and unseen documents index without code changes:
  1. a document with "## " headings  -> one passage per heading (+ its preamble, if any)
  2. a document of "Q:" / "A:" pairs -> one passage per pair (Q1, Q2, ...)
  3. anything else                  -> one passage per line; "Label: text" -> section "Label"

Used by: the processing trace (Screen 2), draft replies and action citations (Phase 5),
and Ask the Tower (Phase 7). Pure: build once, search many times; rebuild after a drop-in.
"""

from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from rank_bm25 import BM25Okapi

from backend.emails import RawEmail
from backend.loader import DATA_DIR, Network

KB_DIR = DATA_DIR / "knowledge_base"

# Status words in document headers -> one of four values (Team Handbook §6 "Handle versions").
CURRENT, SUPERSEDED, HISTORICAL, OUTDATED = "current", "superseded", "historical", "outdated"
_STATUS_ORDER = {CURRENT: 0, SUPERSEDED: 1, OUTDATED: 2, HISTORICAL: 3}

# Abbreviations the documents and the duty desk use interchangeably; both forms are indexed.
EXPANSIONS = {
    "dg": "dangerous goods", "ka": "key account", "kac": "key account contract", "hkg": "hong kong",
    "eta": "arrival", "approvals": "approval", "approve": "approval", "approved": "approval", "ext": "extension",
    # duty-desk shorthand seen in chat-style questions
    "acct": "account", "accts": "account", "mgr": "manager", "req": "request", "hrs": "hour", "hr": "hour",
    "chem": "chemical", "lux": "luxury", "med": "medical", "nite": "night", "info": "information",
    "tmrw": "tomorrow", "tmr": "tomorrow", "tdy": "today", "2day": "today", "pct": "percent",
}
_STOP = set("a an the of to in on at for by is are be was were it its this that and or as with from can may "
            "do does did we our you your i my me what which who whom how when where why will would should "
            "there their they them not no any all each per than then into about "
            "whats pls please u ur rn ok okay hi hey thx thanks tell".split())
_ID = re.compile(r"^(?:[sneda]\d{2,4}|l\d{4})$")  # shipment, notice, email, drop-in, account, leg ids


@dataclass(frozen=True)
class Passage:
    pid: str  # "NOH-3.2 §8", "FAQ-2025 Q2", "email N024", "alias CEB"
    kind: str  # kb | email | alias | plan
    doc_id: str | None
    section: str | None
    title: str  # document title + section heading, for display
    text: str
    status: str = CURRENT
    version: str | None = None
    date: str | None = None
    email_id: str | None = None

    @property
    def is_current(self) -> bool:
        return self.status == CURRENT


@dataclass(frozen=True)
class Hit:
    passage: Passage
    score: float


@dataclass
class Results:
    query: str
    current: list[Hit] = field(default_factory=list)  # passages from current documents, best first
    older: list[Hit] = field(default_factory=list)  # superseded / outdated / historical passages that also match
    not_found: bool = False


# --------------------------------------------------------------------------- chunking

def _status(header: str) -> str:
    """The status is the leading word: "current unless superseded by a later memo" is current."""
    m = re.search(r"status:\s*([^|\n]+)", header, re.IGNORECASE)
    s = (m.group(1) if m else "current").strip().lower()
    for word, status in (("superseded", SUPERSEDED), ("historical", HISTORICAL), ("outdated", OUTDATED),
                         ("current", CURRENT)):
        if s.startswith(word):
            return status
    return CURRENT


def _meta(text: str, path: Path) -> tuple[str, str, str | None, str | None, str]:
    """(doc_id, title, version, date, status) from the first lines of a document."""
    lines = text.splitlines()
    title = lines[0].lstrip("# ").strip() if lines else path.stem
    head = "\n".join(lines[:4])
    m = re.search(r"Document ID:\s*([A-Z][A-Za-z0-9.-]+)", head)
    if m:
        doc_id = m.group(1)
    else:
        m = re.search(r"\b([A-Z]{2,5}-\d{4}-\d{3})\b", head)  # "Incident Report INC-2024-017"
        doc_id = m.group(1) if m else path.stem
    version = (re.search(r"Version\s+([\w.]+)", head) or [None, None])[1]
    date = (re.search(r"(?:Effective|Issued|Report issued|Date)\s*:?\s*(\d{4}-\d{2}-\d{2})", head) or [None, None])[1]
    return doc_id, title, version, date, _status(head)


def chunk_document(path: Path) -> list[Passage]:
    text = path.read_text(encoding="utf-8")
    doc_id, title, version, date, status = _meta(text, path)
    lines = text.splitlines()
    # body = everything after the title and the "Document ID / Date ... Status" line(s)
    start = 1
    while start < len(lines) and (not lines[start].strip() or re.search(r"Document ID:|Status:|^Owner:", lines[start])):
        start += 1
    body = lines[start:]
    out: list[Passage] = []

    def add(section: str, heading: str, content: str) -> None:
        content = content.strip()
        if content:
            out.append(Passage(pid=f"{doc_id} {section}", kind="kb", doc_id=doc_id, section=section,
                               title=f"{title} - {heading}" if heading else title, text=content,
                               status=status, version=version, date=date))

    if any(ln.startswith("## ") for ln in body):
        preamble, current, heading, section = [], None, "", ""
        for ln in body:
            if ln.startswith("## "):
                if current is None and "\n".join(preamble).strip():
                    add("preamble", "", "\n".join(preamble))
                if current is not None:
                    add(section, heading, "\n".join(current))
                heading = ln[3:].strip()
                m = re.match(r"(\d+)\.\s*(.*)", heading)
                section = f"§{m.group(1)}" if m else heading.split()[0] if re.match(r"[A-Z]\d{2}\b", heading) else heading
                current = []
            elif current is None:
                preamble.append(ln)
            else:
                current.append(ln)
        if current is not None:
            add(section, heading, "\n".join(current))
    elif any(ln.startswith("Q:") for ln in body):
        n, q = 0, None
        for ln in body:
            if ln.startswith("Q:"):
                q = ln
            elif ln.startswith("A:") and q:
                n += 1
                add(f"Q{n}", q[2:].strip(), f"{q}\n{ln}")
                q = None
    else:
        for i, ln in enumerate(x for x in body if x.strip()):
            numbered = re.match(r"(\d+)\.\s+(.+)", ln)
            m = re.match(r"([A-Z][A-Za-z' (),]{2,60}):\s+(.+)", ln)
            section = f"§{numbered.group(1)}" if numbered else m.group(1).strip() if m else f"line {i + 1}"
            add(section, m.group(1).strip() if m else "", ln)
    return out


def kb_passages(kb_dir: Path = KB_DIR) -> list[Passage]:
    return [p for path in sorted(kb_dir.glob("*.md")) for p in chunk_document(path)]


def document_header(path: Path) -> Passage:
    """The document's own status line ("Document ID: OPB-2.1 | ... | Status: SUPERSEDED IN PART by ..."),
    as a citable passage "<doc_id> header". Read from the file, so a new document (the hour-5 memo)
    joins the register without code changes. Answers "which documents are current / outdated?"."""
    text = path.read_text(encoding="utf-8")
    doc_id, title, version, date, status = _meta(text, path)
    lines = text.splitlines()
    head = [ln.strip() for ln in lines[1:4] if re.search(r"Document ID:|Status:|Version|Effective|Issued", ln)]
    return Passage(pid=f"{doc_id} header", kind="register", doc_id=doc_id, section="header", title=title,
                   text=" ".join(head) or f"Status: {status}", status=status, version=version, date=date)


def document_register(kb_dir: Path = KB_DIR) -> list[Passage]:
    return [document_header(path) for path in sorted(kb_dir.glob("*.md"))]


def email_passages(emails: list[RawEmail]) -> list[Passage]:
    return [Passage(pid=f"email {e.email_id}", kind="email", doc_id=None, section=None, email_id=e.email_id,
                    title=f"{e.email_id}: {e.subject} (from {e.from_addr})", text=e.body) for e in emails]


def alias_passages(network: Network) -> list[Passage]:
    out = [Passage(pid=f"alias {h.code}", kind="alias", doc_id="hub_aliases.csv", section=h.code,
                   title=f"Hub {h.code}", text=f"{h.code} = {h.name}, also called {h.also_called}. "
                                               f"Local time {h.local_time_label} (UTC+{h.utc_offset_h:g}).")
           for h in network.hubs.values()]
    out += [Passage(pid=f"alias {c.name}", kind="alias", doc_id="lane_aliases.csv", section=c.name,
                    title=c.name, text=f"{c.name}: {', '.join(f'{a}-{b}' for a, b in c.city_pairs)}; {c.modes}.")
            for c in network.corridors]
    return out


# --------------------------------------------------------------------------- BM25

def tokenize(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9]+(?:[.:][0-9]+)?", text.lower())
    out = []
    for t in raw:
        if t in _STOP:
            continue
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        if len(t) > 6 and t.endswith("ed"):
            t = t[:-2]
        elif len(t) > 6 and t.endswith("ery"):
            t = t[:-1]
        out.append(t)
        if t in EXPANSIONS:
            out += [w for w in EXPANSIONS[t].split() if w not in _STOP]
    return out


RULE_KINDS = ("kb", "alias")  # rule questions: documents + name tables, not emails


class Index:
    """BM25 over passages.

    Not found (Team Handbook §6: say "not found", never invent) = the best passage scores
    below ``min_score``, or none of the top passages contains at least ``min_coverage`` of
    the question's words. Both thresholds are calibrated on tests/fixtures/retrieval_questions.json:
    every answerable question there has coverage >= 0.40, every unanswerable one <= 0.25.
    """

    def __init__(self, passages: list[Passage], min_score: float = 3.0, min_coverage: float = 0.35,
                 register: list[Passage] | None = None):
        self.passages = passages
        # document status lines: citable by id (get), but kept out of BM25 so search scores are unchanged
        self.register = register or []
        self._register_by_pid = {p.pid: p for p in self.register}
        self.min_score = min_score
        self.min_coverage = min_coverage
        self._tokens = [tokenize(f"{p.title} {p.text}") for p in passages]
        self._bm25 = BM25Okapi(self._tokens)
        self._by_pid = {p.pid: i for i, p in enumerate(passages)}
        self.vocab = {t for toks in self._tokens for t in toks}
        self._vocab_list = sorted(self.vocab)
        # place names are entities, not the topic: "weather in Kuala Lumpur" must not look answered
        # just because a name table mentions Kuala Lumpur (see coverage)
        self._places = {t for p in passages if p.kind == "alias" and p.doc_id == "hub_aliases.csv"
                        for t in tokenize(p.text.split(". Local")[0])}
        self._fix: dict[str, str] = {}

    def _correct(self, token: str) -> str:
        """Spelling correction against the index's own vocabulary ('approvls' -> 'approval').
        Only for unknown words of 4+ letters, never for ids or numbers."""
        if token in self.vocab or len(token) < 4 or not token.isalpha() or _ID.match(token):
            return token
        if token not in self._fix:
            close = difflib.get_close_matches(token, self._vocab_list, n=1, cutoff=0.8)
            self._fix[token] = close[0] if close else token
        return self._fix[token]

    def query_tokens(self, query: str) -> list[str]:
        out = []
        for t in tokenize(query):
            fixed = self._correct(t)
            out.append(fixed)
            if fixed != t and fixed in EXPANSIONS:
                out += [w for w in EXPANSIONS[fixed].split() if w not in _STOP]
        return out

    def coverage(self, query: str, passage: Passage) -> float:
        q = set(self.query_tokens(query))
        topic = (q - self._places) or q
        return len(topic & set(self._tokens[self._by_pid[passage.pid]])) / len(topic) if topic else 0.0

    def scores(self, query: str) -> list[Hit]:
        q = self.query_tokens(query)
        if not q:
            return []
        raw = self._bm25.get_scores(q)
        hits = [Hit(p, float(s)) for p, s in zip(self.passages, raw) if s > 0 and not math.isnan(s)]
        return sorted(hits, key=lambda h: (-h.score, _STATUS_ORDER.get(h.passage.status, 9), h.passage.pid))

    def search(self, query: str, k: int = 3, kinds: tuple[str, ...] | None = RULE_KINDS,
               doc_ids: tuple[str, ...] | None = None) -> Results:
        """Best current passages, plus older-version passages that match too (so the answer
        can say which document it replaced). ``kinds=None`` searches everything."""
        hits = [h for h in self.scores(query)
                if (kinds is None or h.passage.kind in kinds) and (doc_ids is None or h.passage.doc_id in doc_ids)]
        hits = [h for h in hits if h.score >= self.min_score]
        res = Results(query=query)
        res.current = [h for h in hits if h.passage.is_current][:k]
        res.older = [h for h in hits if not h.passage.is_current][:k]
        covered = any(self.coverage(query, h.passage) >= self.min_coverage for h in res.current)
        res.not_found = not res.current or not covered
        if res.not_found:
            res.current, res.older = [], []
        return res

    def get(self, pid: str) -> Passage | None:
        i = self._by_pid.get(pid)
        return self.passages[i] if i is not None else self._register_by_pid.get(pid)

    def best_in(self, query: str, doc_id: str) -> Hit | None:
        """Best passage of one document for a query, without the not-found thresholds
        (used to show what a named older document says about a topic)."""
        return next((h for h in self.scores(query) if h.passage.doc_id == doc_id and h.passage.kind == "kb"), None)


def build_index(network: Network, emails: list[RawEmail], kb_dir: Path = KB_DIR,
                extra: list[Passage] | None = None,
                extra_register: list[Passage] | None = None) -> Index:
    """KB + emails + alias tables (+ plan passages once the planner exists), plus the document register."""
    return Index(kb_passages(kb_dir) + email_passages(emails) + alias_passages(network) + (extra or []),
                 register=document_register(kb_dir) + (extra_register or []))
