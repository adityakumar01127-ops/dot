"""Local Cognitive Cortex (`~/.dot/brain.db` — SQLite WAL + FTS5/BM25).

100% local, zero external DB/ML bloat, < 2ms recall, secret-scrubbed (`0600`).
Stores 4 evolving knowledge structures:
1. `episodes`   — Episodic history of every completed, stuck, or cancelled task
2. `lessons`    — Scoped `DO` / `AVOID` rules per website domain, desktop app, or global intent
3. `strategies` — Generalized multi-step GUI & OS action skeletons from verified wins
4. `synapses`   — Rolling EWMA model success rate, latency, and provider 503 surge breaker
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Optional

from ..security.vault import scrub_secrets

log = logging.getLogger(__name__)

_STOP_TOKENS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "onto", "your", "please",
    "hey", "dot", "can", "you", "want", "make", "open", "start", "right", "now", "admin",
    "details", "update", "task", "work", "complete", "process", "while", "showing", "screen",
})


def extract_intent_tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9\u0900-\u097F]{2,}", (text or "").lower())
    out: list[str] = []
    for w in words:
        if w in _STOP_TOKENS:
            continue
        if w not in out:
            out.append(w)
    return out[:24]


def normalize_scope_key(val: Optional[str]) -> str:
    s = (val or "").strip().lower()
    if s.startswith("www."):
        s = s[4:]
    return re.sub(r"[^a-z0-9._ -]+", "", s)[:64]


@dataclass
class LearnedLesson:
    id: int
    scope_type: str  # "domain" | "app" | "global"
    scope_key: str
    polarity: str  # "do" | "avoid"
    action_kind: str
    target_hint: str
    rule: str
    confidence: float
    evidence_count: int


@dataclass
class RecalledWisdom:
    lessons: list[LearnedLesson] = field(default_factory=list)
    strategy_hint: str = ""

    @property
    def lesson_ids(self) -> list[int]:
        return [x.id for x in self.lessons]

    def find_avoid_trap(self, action_kind: str, target_label: Optional[str] = None) -> Optional[LearnedLesson]:
        t_low = (target_label or "").lower()
        for les in self.lessons:
            if les.polarity != "avoid" or les.confidence < 0.62:
                continue
            if les.action_kind and les.action_kind != action_kind:
                continue
            if les.target_hint:
                hint_tokens = [w for w in les.target_hint.lower().split() if len(w) >= 3]
                if hint_tokens and t_low and not any(w in t_low for w in hint_tokens):
                    continue
            return les
        return None

    def paired_recovery_rule(self, failed_kind: str) -> Optional[str]:
        for les in self.lessons:
            if les.polarity == "do" and les.action_kind != failed_kind:
                return les.rule
        for les in self.lessons:
            if les.polarity == "avoid" and les.action_kind == failed_kind:
                return les.rule
        return None

    def format_for_prompt(self, max_chars: int = 520) -> str:
        if not self.lessons and not self.strategy_hint:
            return ""
        lines: list[str] = []
        for les in self.lessons[:4]:
            tag = "DO" if les.polarity == "do" else "AVOID"
            scope = f"{les.scope_key}" if les.scope_key and les.scope_key != "global" else "general"
            lines.append(f"- [{tag} on {scope} ({int(round(les.confidence * 100))}%)] {les.rule}")
        if self.strategy_hint:
            lines.append(f"- [PROVEN STRATEGY] {self.strategy_hint}")
        joined = "\n".join(lines)
        return joined[:max_chars]


class BrainCortex:
    """Thread-safe local experiential memory & provider synapse cortex."""

    MAX_EPISODES = 1000

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        if db_path is not None:
            self.db_path: Optional[Path] = Path(db_path)
        elif os.environ.get("PYTEST_CURRENT_TEST"):
            # Isolate unit tests from user's production ~/.dot/brain.db unless explicit db_path given
            self.db_path = None
        else:
            base = Path(os.environ.get("DOT_HOME") or (Path.home() / ".dot"))
            base.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.db_path = base / "brain.db"

        target = str(self.db_path) if self.db_path is not None else ":memory:"
        self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if self.db_path is not None and self.db_path.exists():
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
        self._has_fts5 = False
        # Provider-wide 503 surge tracker: provider -> (recent_fail_models, first_fail_ts, open_until_ts)
        self._provider_surge_models: dict[str, set[str]] = {}
        self._provider_surge_since: dict[str, float] = {}
        self._provider_surge_open_until: dict[str, float] = {}
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            if self.db_path is not None:
                cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS episodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    intent_tokens TEXT NOT NULL,
                    primary_app TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    steps INTEGER NOT NULL,
                    noops INTEGER NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    trajectory_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS lessons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_type TEXT NOT NULL,
                    scope_key TEXT NOT NULL,
                    polarity TEXT NOT NULL,
                    action_kind TEXT NOT NULL,
                    target_hint TEXT NOT NULL,
                    rule_key TEXT NOT NULL,
                    rule TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    evidence_count INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    UNIQUE(scope_type, scope_key, polarity, action_kind, rule_key)
                );
                CREATE INDEX IF NOT EXISTS idx_lessons_scope ON lessons(scope_type, scope_key);
                CREATE TABLE IF NOT EXISTS strategies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    strategy_key TEXT NOT NULL UNIQUE,
                    goal_example TEXT NOT NULL,
                    intent_tokens TEXT NOT NULL,
                    app_or_domain TEXT NOT NULL,
                    skeleton_text TEXT NOT NULL,
                    success_count INTEGER NOT NULL DEFAULT 1,
                    avg_steps REAL NOT NULL DEFAULT 2.0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS synapses (
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    supports_vision INTEGER NOT NULL DEFAULT 0,
                    ewma_success REAL NOT NULL DEFAULT 0.85,
                    ewma_latency_ms REAL NOT NULL DEFAULT 2500.0,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    total_calls INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (provider, model)
                );
                CREATE TABLE IF NOT EXISTS critiques (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    app_or_domain TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    root_cause TEXT NOT NULL,
                    optimal_shortcut TEXT NOT NULL
                );
                """
            )
            try:
                cur.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS lessons_fts USING fts5(lesson_id UNINDEXED, body);"
                )
                self._has_fts5 = True
            except sqlite3.OperationalError:
                self._has_fts5 = False
            self._conn.commit()
            if self.db_path is not None and self.db_path.exists():
                try:
                    os.chmod(self.db_path, 0o600)
                except OSError:
                    pass

    # --- Lessons (World-Model) --------------------------------------------------
    def upsert_lesson(
        self,
        *,
        scope_type: str,
        scope_key: str,
        polarity: str,
        rule: str,
        action_kind: str = "",
        target_hint: str = "",
        initial_confidence: float = 0.75,
        boost: float = 0.08,
    ) -> int:
        clean_rule = scrub_secrets(rule.strip())[:220]
        if not clean_rule:
            return 0
        s_type = scope_type if scope_type in {"domain", "app", "global"} else "global"
        s_key = normalize_scope_key(scope_key) or "global"
        pol = "avoid" if polarity == "avoid" else "do"
        a_kind = (action_kind or "").strip()[:48]
        t_hint = scrub_secrets((target_hint or "").strip())[:64]
        r_key = " ".join(extract_intent_tokens(f"{t_hint} {clean_rule}")[:8]) or clean_rule.lower()[:48]
        now = datetime.now(timezone.utc).isoformat()

        with self._lock:
            cur = self._conn.cursor()
            row = cur.execute(
                """
                SELECT id, confidence, evidence_count FROM lessons
                WHERE scope_type=? AND scope_key=? AND polarity=? AND action_kind=? AND rule_key=?
                """,
                (s_type, s_key, pol, a_kind, r_key),
            ).fetchone()
            if row is not None:
                lid = int(row["id"])
                new_conf = min(0.98, max(float(row["confidence"]), initial_confidence - 0.05) + boost)
                new_cnt = int(row["evidence_count"]) + 1
                cur.execute(
                    "UPDATE lessons SET rule=?, confidence=?, evidence_count=?, updated_at=? WHERE id=?",
                    (clean_rule, round(new_conf, 3), new_cnt, now, lid),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO lessons
                    (scope_type, scope_key, polarity, action_kind, target_hint, rule_key, rule, confidence, evidence_count, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (s_type, s_key, pol, a_kind, t_hint, r_key, clean_rule, round(initial_confidence, 3), now),
                )
                lid = int(cur.lastrowid or 0)
                if self._has_fts5 and lid:
                    cur.execute(
                        "INSERT INTO lessons_fts(lesson_id, body) VALUES (?, ?)",
                        (lid, f"{s_key} {a_kind} {t_hint} {clean_rule}"),
                    )
            self._conn.commit()
            return lid

    def reinforce_lessons(self, lesson_ids: list[int], delta: float = 0.07) -> None:
        if not lesson_ids:
            return
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.cursor()
            for lid in lesson_ids:
                cur.execute(
                    """
                    UPDATE lessons
                    SET confidence = MIN(0.98, ROUND(confidence + ?, 3)),
                        evidence_count = evidence_count + 1,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (delta, now, int(lid)),
                )
            self._conn.commit()

    def decay_lessons(self, lesson_ids: list[int], penalty: float = 0.16) -> None:
        if not lesson_ids:
            return
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.cursor()
            for lid in lesson_ids:
                cur.execute(
                    "UPDATE lessons SET confidence = ROUND(confidence - ?, 3), updated_at = ? WHERE id = ?",
                    (penalty, now, int(lid)),
                )
            pruned = [
                int(r["id"])
                for r in cur.execute("SELECT id FROM lessons WHERE confidence < 0.25").fetchall()
            ]
            for pid in pruned:
                cur.execute("DELETE FROM lessons WHERE id = ?", (pid,))
                if self._has_fts5:
                    cur.execute("DELETE FROM lessons_fts WHERE lesson_id = ?", (pid,))
            self._conn.commit()

    def delete_lesson(self, lesson_id: int) -> bool:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM lessons WHERE id = ?", (int(lesson_id),))
            deleted = cur.rowcount > 0
            if deleted and self._has_fts5:
                cur.execute("DELETE FROM lessons_fts WHERE lesson_id = ?", (int(lesson_id),))
            self._conn.commit()
            return deleted

    # --- Strategies & Episodes --------------------------------------------------
    def record_episode(
        self,
        *,
        goal: str,
        primary_app: str,
        domain: str,
        outcome: str,
        steps: int,
        noops: int,
        duration_ms: int,
        trajectory: list[dict[str, Any]],
    ) -> int:
        clean_goal = scrub_secrets(goal.strip())[:240]
        tokens = " ".join(extract_intent_tokens(clean_goal))
        app_k = normalize_scope_key(primary_app)
        dom_k = normalize_scope_key(domain)
        now = datetime.now(timezone.utc).isoformat()
        traj_json = scrub_secrets(json.dumps(trajectory[:30], ensure_ascii=False))

        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO episodes
                (ts, goal, intent_tokens, primary_app, domain, outcome, steps, noops, duration_ms, trajectory_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (now, clean_goal, tokens, app_k, dom_k, outcome[:32], int(steps), int(noops), int(duration_ms), traj_json),
            )
            eid = int(cur.lastrowid or 0)
            cur.execute(
                """
                DELETE FROM episodes WHERE id NOT IN (
                    SELECT id FROM episodes ORDER BY id DESC LIMIT ?
                )
                """,
                (self.MAX_EPISODES,),
            )
            self._conn.commit()
            return eid

    def upsert_strategy(
        self,
        *,
        goal: str,
        app_or_domain: str,
        skeleton_steps: list[str],
    ) -> None:
        if len(skeleton_steps) < 2:
            return
        tokens = extract_intent_tokens(goal)
        if not tokens:
            return
        scope = normalize_scope_key(app_or_domain) or "general"
        s_key = f"{scope}:{'-'.join(sorted(tokens[:6]))}"[:96]
        skeleton = " -> ".join(skeleton_steps[:8])[:240]
        now = datetime.now(timezone.utc).isoformat()

        with self._lock:
            cur = self._conn.cursor()
            row = cur.execute(
                "SELECT id, success_count, avg_steps FROM strategies WHERE strategy_key=?",
                (s_key,),
            ).fetchone()
            if row is not None:
                cnt = int(row["success_count"]) + 1
                avg = ((float(row["avg_steps"]) * (cnt - 1)) + len(skeleton_steps)) / cnt
                cur.execute(
                    """
                    UPDATE strategies
                    SET skeleton_text=?, success_count=?, avg_steps=?, updated_at=?
                    WHERE id=?
                    """,
                    (skeleton, cnt, round(avg, 2), now, int(row["id"])),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO strategies
                    (strategy_key, goal_example, intent_tokens, app_or_domain, skeleton_text, success_count, avg_steps, updated_at)
                    VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (s_key, scrub_secrets(goal)[:140], " ".join(tokens), scope, skeleton, float(len(skeleton_steps)), now),
                )
            self._conn.commit()

    def record_critique(
        self,
        *,
        goal: str,
        app_or_domain: str,
        outcome: str,
        root_cause: str,
        optimal_shortcut: str,
    ) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO critiques (ts, goal, app_or_domain, outcome, root_cause, optimal_shortcut)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    scrub_secrets(goal)[:140],
                    normalize_scope_key(app_or_domain) or "general",
                    outcome[:32],
                    scrub_secrets(root_cause)[:220],
                    scrub_secrets(optimal_shortcut)[:220],
                ),
            )
            cid = int(cur.lastrowid or 0)
            cur.execute("DELETE FROM critiques WHERE id NOT IN (SELECT id FROM critiques ORDER BY id DESC LIMIT 100)")
            self._conn.commit()
            return cid

    # --- Tentacle 1: Fast Pre-Flight & Domain-Switch Recall (< 2ms) -------------
    def recall(
        self,
        goal: str,
        app_name: Optional[str] = None,
        domain: Optional[str] = None,
        max_lessons: int = 4,
    ) -> RecalledWisdom:
        app_k = normalize_scope_key(app_name)
        dom_k = normalize_scope_key(domain)
        goal_tokens = set(extract_intent_tokens(goal))
        # Also detect domain/app names mentioned directly in the goal before the app even opens!
        goal_low = (goal or "").lower()

        scored: dict[int, tuple[float, LearnedLesson]] = {}
        with self._lock:
            cur = self._conn.cursor()
            rows = cur.execute(
                "SELECT * FROM lessons WHERE confidence >= 0.35 ORDER BY confidence DESC, evidence_count DESC LIMIT 80"
            ).fetchall()

            fts_ids: set[int] = set()
            if self._has_fts5 and goal_tokens:
                fts_query = " OR ".join(f'"{t}"' for t in list(goal_tokens)[:8] if t.isalnum())
                if fts_query:
                    try:
                        for fr in cur.execute(
                            "SELECT lesson_id FROM lessons_fts WHERE lessons_fts MATCH ? LIMIT 15",
                            (fts_query,),
                        ).fetchall():
                            fts_ids.add(int(fr["lesson_id"]))
                    except sqlite3.OperationalError:
                        pass

            for r in rows:
                lid = int(r["id"])
                st = str(r["scope_type"])
                sk = str(r["scope_key"])
                conf = float(r["confidence"])
                relevance = 0.0

                if st == "domain":
                    if dom_k and (sk == dom_k or sk in dom_k or dom_k in sk):
                        relevance = 1.4
                    elif sk and sk.split(".")[0] in goal_low and len(sk.split(".")[0]) >= 4:
                        relevance = 1.15
                elif st == "app":
                    if app_k and (sk == app_k or sk in app_k or app_k in sk):
                        relevance = 1.0
                    elif sk and sk in goal_low and len(sk) >= 3:
                        relevance = 0.9
                else:
                    rule_tokens = set(extract_intent_tokens(str(r["rule"])))
                    overlap = len(goal_tokens & rule_tokens)
                    if lid in fts_ids or overlap >= 2:
                        relevance = 0.65 + min(0.3, overlap * 0.1)

                if relevance <= 0.0:
                    continue
                if lid in fts_ids:
                    relevance += 0.2

                score = relevance + conf + min(0.25, int(r["evidence_count"]) * 0.04)
                scored[lid] = (
                    score,
                    LearnedLesson(
                        id=lid,
                        scope_type=st,
                        scope_key=sk,
                        polarity=str(r["polarity"]),
                        action_kind=str(r["action_kind"]),
                        target_hint=str(r["target_hint"]),
                        rule=str(r["rule"]),
                        confidence=conf,
                        evidence_count=int(r["evidence_count"]),
                    ),
                )

            # Match top proven strategy skeleton
            strat_hint = ""
            if goal_tokens:
                s_rows = cur.execute(
                    "SELECT * FROM strategies ORDER BY success_count DESC, updated_at DESC LIMIT 40"
                ).fetchall()
                best_s_score = 0.0
                for sr in s_rows:
                    s_toks = set(str(sr["intent_tokens"]).split())
                    if not s_toks:
                        continue
                    overlap = len(goal_tokens & s_toks)
                    jacc = overlap / max(1, len(goal_tokens | s_toks))
                    scope_match = (
                        (dom_k and sr["app_or_domain"] == dom_k)
                        or (app_k and sr["app_or_domain"] == app_k)
                        or (sr["app_or_domain"] in goal_low and len(sr["app_or_domain"]) >= 4)
                    )
                    sc = jacc + (0.35 if scope_match else 0.0)
                    min_overlap = 1 if scope_match else 2
                    if overlap >= min_overlap and sc >= 0.40 and sc > best_s_score:
                        best_s_score = sc
                        strat_hint = f"{sr['skeleton_text']} (verified {sr['success_count']}x on {sr['app_or_domain']})"

        ordered = [pair[1] for pair in sorted(scored.values(), key=lambda p: p[0], reverse=True)[:max_lessons]]
        return RecalledWisdom(lessons=ordered, strategy_hint=strat_hint)

    # --- Tentacle 5: Provider Synapse Bandit & 503 Surge Breaker ----------------
    def record_synapse_result(
        self,
        *,
        provider: str,
        model: str,
        ok: bool,
        latency_ms: int,
        supports_vision: bool = True,
        is_surge_error: bool = False,
    ) -> None:
        prov = (provider or "unknown").strip().lower()
        mod = (model or "default").strip()
        now_mono = time.monotonic()
        now_iso = datetime.now(timezone.utc).isoformat()

        with self._lock:
            if ok:
                # Only clear provider-wide surge circuit when a model actually responds crisply (< 5s),
                # so a slow 7.7s fallback doesn't reset the 503 circuit while primary models are still dying!
                if latency_ms < 5000:
                    self._provider_surge_models.pop(prov, None)
                    self._provider_surge_since.pop(prov, None)
                    self._provider_surge_open_until.pop(prov, None)
            elif is_surge_error:
                since = self._provider_surge_since.get(prov, now_mono)
                if (now_mono - since) > 25.0:
                    self._provider_surge_models[prov] = set()
                    since = now_mono
                self._provider_surge_since[prov] = since
                seen = self._provider_surge_models.setdefault(prov, set())
                seen.add(mod)
                if len(seen) >= 2:
                    # 2+ distinct models on same provider hit 503/timeout within 25s -> trip 45s surge bypass!
                    self._provider_surge_open_until[prov] = now_mono + 45.0

            cur = self._conn.cursor()
            row = cur.execute(
                "SELECT ewma_success, ewma_latency_ms, consecutive_failures, total_calls FROM synapses WHERE provider=? AND model=?",
                (prov, mod),
            ).fetchone()
            alpha = 0.25
            obs_ok = 1.0 if ok else 0.0
            clamped_lat = float(max(150, min(latency_ms, 20_000)))
            if row is not None:
                ew_ok = (1.0 - alpha) * float(row["ewma_success"]) + alpha * obs_ok
                ew_lat = (
                    (1.0 - alpha) * float(row["ewma_latency_ms"]) + alpha * clamped_lat
                    if ok
                    else min(20_000.0, float(row["ewma_latency_ms"]) * 1.15)
                )
                c_fail = 0 if ok else int(row["consecutive_failures"]) + 1
                tot = int(row["total_calls"]) + 1
                cur.execute(
                    """
                    UPDATE synapses
                    SET supports_vision=?, ewma_success=?, ewma_latency_ms=?, consecutive_failures=?, total_calls=?, updated_at=?
                    WHERE provider=? AND model=?
                    """,
                    (1 if supports_vision else 0, round(ew_ok, 4), round(ew_lat, 1), c_fail, tot, now_iso, prov, mod),
                )
            else:
                init_ok = 0.90 if ok else 0.45
                cur.execute(
                    """
                    INSERT INTO synapses
                    (provider, model, supports_vision, ewma_success, ewma_latency_ms, consecutive_failures, total_calls, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (prov, mod, 1 if supports_vision else 0, init_ok, round(clamped_lat, 1), 0 if ok else 1, now_iso),
                )
            self._conn.commit()

    def is_provider_surge_open(self, provider: str) -> bool:
        prov = (provider or "").strip().lower()
        with self._lock:
            until = self._provider_surge_open_until.get(prov, 0.0)
            return time.monotonic() < until

    def synapse_score(self, provider: str, model: str) -> float:
        """Higher score = healthier & faster model (`~0.0 .. 1.0`). Unknown models start neutral at `0.78`."""
        prov = (provider or "").strip().lower()
        mod = (model or "").strip()
        with self._lock:
            if time.monotonic() < self._provider_surge_open_until.get(prov, 0.0):
                return 0.05
            row = self._conn.execute(
                "SELECT ewma_success, ewma_latency_ms, consecutive_failures FROM synapses WHERE provider=? AND model=?",
                (prov, mod),
            ).fetchone()
            if row is None:
                return 0.78
            ew_ok = float(row["ewma_success"])
            ew_lat = float(row["ewma_latency_ms"])
            c_fail = int(row["consecutive_failures"])
            penalty = min(0.45, c_fail * 0.15)
            return round(max(0.05, ew_ok - (ew_lat / 28_000.0) - penalty), 4)

    # --- Studio Public Summary & Reset ------------------------------------------
    def summary_public(self, limit: int = 20) -> dict[str, Any]:
        with self._lock:
            cur = self._conn.cursor()
            ep_cnt = int(cur.execute("SELECT COUNT(*) FROM episodes").fetchone()[0])
            les_cnt = int(cur.execute("SELECT COUNT(*) FROM lessons").fetchone()[0])
            st_cnt = int(cur.execute("SELECT COUNT(*) FROM strategies").fetchone()[0])

            lessons = [
                {
                    "id": int(r["id"]),
                    "scope_type": str(r["scope_type"]),
                    "scope_key": str(r["scope_key"]),
                    "polarity": str(r["polarity"]),
                    "action_kind": str(r["action_kind"]),
                    "rule": str(r["rule"]),
                    "confidence": float(r["confidence"]),
                    "evidence_count": int(r["evidence_count"]),
                    "updated_at": str(r["updated_at"]),
                }
                for r in cur.execute(
                    "SELECT * FROM lessons ORDER BY confidence DESC, evidence_count DESC, id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            ]
            strategies = [
                {
                    "id": int(r["id"]),
                    "goal_example": str(r["goal_example"]),
                    "app_or_domain": str(r["app_or_domain"]),
                    "skeleton_text": str(r["skeleton_text"]),
                    "success_count": int(r["success_count"]),
                    "avg_steps": float(r["avg_steps"]),
                }
                for r in cur.execute(
                    "SELECT * FROM strategies ORDER BY success_count DESC, id DESC LIMIT 10"
                ).fetchall()
            ]
            synapses = [
                {
                    "provider": str(r["provider"]),
                    "model": str(r["model"]),
                    "ewma_success": float(r["ewma_success"]),
                    "ewma_latency_ms": float(r["ewma_latency_ms"]),
                    "total_calls": int(r["total_calls"]),
                    "score": self.synapse_score(str(r["provider"]), str(r["model"])),
                }
                for r in cur.execute(
                    "SELECT * FROM synapses ORDER BY ewma_success DESC, ewma_latency_ms ASC LIMIT 12"
                ).fetchall()
            ]
            critiques = [
                {
                    "id": int(r["id"]),
                    "ts": str(r["ts"]),
                    "goal": str(r["goal"]),
                    "app_or_domain": str(r["app_or_domain"]),
                    "outcome": str(r["outcome"]),
                    "root_cause": str(r["root_cause"]),
                    "optimal_shortcut": str(r["optimal_shortcut"]),
                }
                for r in cur.execute("SELECT * FROM critiques ORDER BY id DESC LIMIT 8").fetchall()
            ]
        return {
            "ok": True,
            "episode_count": ep_cnt,
            "lesson_count": les_cnt,
            "strategy_count": st_cnt,
            "critique_count": len(critiques),
            "lessons": lessons,
            "strategies": strategies,
            "synapses": synapses,
            "critiques": critiques,
        }

    def clear(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.executescript(
                """
                DELETE FROM episodes;
                DELETE FROM lessons;
                DELETE FROM strategies;
                DELETE FROM synapses;
                DELETE FROM critiques;
                """
            )
            if self._has_fts5:
                cur.execute("DELETE FROM lessons_fts;")
            self._provider_surge_models.clear()
            self._provider_surge_since.clear()
            self._provider_surge_open_until.clear()
            self._conn.commit()
