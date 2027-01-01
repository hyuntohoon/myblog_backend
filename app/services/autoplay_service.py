"""FEAT-playback-autoplay: the picking rule ``rules-v1``.

``pick_autoplay(context, count)`` is the only thing routes and the queue know
about picking. Replacing the rule means replacing this function and
``AUTOPLAY_VERSION``.

RFC: docs/rfcs/FEAT-playback-autoplay.md (workspace).
"""

from __future__ import annotations

import logging
import math
import random
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from myblog_shared_db.models import User

from app.core.config import get_settings
from app.repositories.autoplay_repository import load_candidate_pool

logger = logging.getLogger(__name__)

AUTOPLAY_VERSION = "rules-v1"

# users.autoplay_enabled NULL follows this (OQ2: on by default).
MEMBER_DEFAULT_ON = True

BATCH_SIZE = 25
MIN_BATCH = 3
# ▶ adds nothing when the member's own queue is longer than this.
MAX_OWN_QUEUE_AT_PLAY = 50
# A batch is appended only when at most this many rows follow the playing one.
REFILL_WHEN_AT_MOST = 3
# No batch is appended to a queue this long. Finished rows are deleted, so a queue in use
# stays far below it; without it a client could append batch after batch.
MAX_QUEUE_ROWS_FOR_APPEND = 300
# The run's remembered seeds and recently queued tracks (review_buckets.autoplay_state).
MAX_SEEDS = 50
MAX_RECENT = 300

CURRENT_SEED_WEIGHT = 0.5
W_ARTIST = 0.40
W_GENRE = 0.30
W_BUCKET = 0.20
W_POPULARITY = 0.10
RANDOM_SPAN = 0.10
COLLABORATOR_LINK = 0.6
ELSEWHERE_BUCKET = 0.5

MAX_PER_ARTIST = 3
MAX_PER_ALBUM = 2

REASON_SAME_ARTIST = "same_artist"
REASON_COLLABORATOR = "collaborator"
REASON_OWN_BUCKET = "own_bucket"
REASON_GENRE = "genre"

# Suffixes that mark another edition of the same song.
_EDITION_WORDS = r"(?:remaster(?:ed)?|deluxe|version|edit|mono|stereo|anniversary|reissue|bonus track)"
_EDITION_SUFFIX = re.compile(
    rf"\s*(?:\([^)]*\b{_EDITION_WORDS}\b[^)]*\)|\[[^\]]*\b{_EDITION_WORDS}\b[^\]]*\]"
    rf"|\s-\s[^-]*\b{_EDITION_WORDS}\b.*$)",
    re.IGNORECASE,
)


@dataclass
class AutoplayContext:
    """What one pick is based on.

    Seeds are the member's own songs: track UUIDs (``seed_ids``), Spotify track
    ids (``seed_refs``) or a whole album (``seed_album_id``). ``current`` and
    ``tail`` name a seed or queued track by either kind of id: the song playing
    (weighted ``CURRENT_SEED_WEIGHT``) and the last song in the queue. For an
    album they default to its first and last track.
    """

    db: Session
    user_id: uuid.UUID
    bucket_id: Optional[uuid.UUID] = None
    seed_ids: Sequence[str] = ()
    seed_refs: Sequence[str] = ()
    seed_album_id: Optional[str] = None
    current: Optional[str] = None
    tail: Optional[str] = None
    exclude_ids: Sequence[str] = ()
    max_own_queue: Optional[int] = None
    use_own_buckets: bool = True
    use_genre: bool = True
    rng: random.Random = field(default_factory=random.Random)


def server_enabled() -> bool:
    return bool(get_settings().AUTOPLAY_ENABLED)


def member_enabled(db: Session, user_id: uuid.UUID) -> bool:
    user = db.get(User, user_id)
    choice = getattr(user, "autoplay_enabled", None)
    return MEMBER_DEFAULT_ON if choice is None else bool(choice)


def pick_autoplay(context: AutoplayContext, count: int) -> List[Tuple[str, str]]:
    """``[(track_id, reason), …]`` in play order, at most ``count``; empty when
    fewer than ``MIN_BATCH`` songs are suitable."""
    pool = load_candidate_pool(
        context.db,
        user_id=str(context.user_id),
        bucket_id=str(context.bucket_id) if context.bucket_id else None,
        seed_ids=context.seed_ids,
        seed_refs=context.seed_refs,
        seed_album_id=context.seed_album_id,
        exclude_ids=context.exclude_ids,
        salt=f"{context.rng.getrandbits(64):016x}",
        use_own_buckets=context.use_own_buckets,
        use_genre=context.use_genre,
    )
    seeds = sorted(pool["seeds"], key=lambda s: s["album_order"])
    if not seeds:
        return []
    if context.max_own_queue is not None and len(seeds) > context.max_own_queue:
        return []

    by_ref = {s["spotify_id"]: s["id"] for s in seeds}
    by_ref.update({s["id"]: s["id"] for s in seeds})
    current = by_ref.get(context.current) if context.current else None
    tail = by_ref.get(context.tail, context.tail) if context.tail else None
    if context.seed_album_id and not context.current and not context.tail:
        current, tail = seeds[0]["id"], seeds[-1]["id"]

    picks = rank(
        pool,
        seed_ids=[s["id"] for s in seeds],
        current=current,
        tail=tail,
        count=count,
        rng=context.rng,
    )
    return picks if len(picks) >= MIN_BATCH else []


def pick_safely(context: AutoplayContext, count: int = BATCH_SIZE) -> List[Tuple[str, str]]:
    """``pick_autoplay`` under a time box, returning [] on any error or timeout.

    Runs in the caller's transaction. On failure that transaction is rolled back,
    so call this before writing anything in it.
    """
    db = context.db
    try:
        db.execute(
            text("SELECT set_config('statement_timeout', :ms, true)"),
            {"ms": str(int(get_settings().AUTOPLAY_PICK_TIMEOUT_MS))},
        )
        picks = pick_autoplay(context, count)
        db.execute(text("SET LOCAL statement_timeout TO DEFAULT"))
        return picks
    except Exception:
        # Fail open: ▶ and the queue never fail because of autoplay.
        logger.warning("autoplay picking failed; adding nothing", exc_info=True)
        db.rollback()
        return []


def title_key(title: str) -> str:
    """The title with edition suffixes removed, for "the same song again"."""
    stripped = _EDITION_SUFFIX.sub("", title or "").strip()
    return (stripped or title or "").casefold()


def _song_key(track: Dict[str, Any]) -> Tuple[str, str]:
    return (track["artist_id"] or track["album_id"], title_key(track["title"]))


def _seed_weights(seed_ids: Sequence[str], current: Optional[str]) -> Dict[str, float]:
    others = [s for s in seed_ids if s != current]
    if current is None or current not in seed_ids:
        return {s: 1.0 / len(seed_ids) for s in seed_ids}
    if not others:
        return {current: 1.0}
    weights = {s: (1.0 - CURRENT_SEED_WEIGHT) / len(others) for s in others}
    weights[current] = CURRENT_SEED_WEIGHT
    return weights


def rank(
    pool: Dict[str, Any],
    *,
    seed_ids: Sequence[str],
    current: Optional[str],
    tail: Optional[str],
    count: int,
    rng: random.Random,
) -> List[Tuple[str, str]]:
    """Score the pool and take up to ``count`` songs under the spread limits. Pure."""
    tracks = pool["tracks"]
    labels = pool["labels"]

    def tokens(track_id: str) -> set:
        track = tracks[track_id]
        found = {f"s:{g}" for g in (track["genres"] or [])}
        found.update(f"l:{g}" for g in labels.get(track["album_id"], []))
        return found

    seed_ids = list(dict.fromkeys(s for s in seed_ids if s in tracks))
    if not seed_ids:
        return []
    weights = _seed_weights(seed_ids, current)

    artist_weight: Dict[str, float] = {}
    profile: Dict[str, float] = {}
    for seed_id in seed_ids:
        artist = tracks[seed_id]["artist_id"]
        if artist:
            artist_weight[artist] = artist_weight.get(artist, 0.0) + weights[seed_id]
        for token in tokens(seed_id):
            profile[token] = profile.get(token, 0.0) + weights[seed_id]
    top = max(artist_weight.values(), default=0.0)
    if top:
        artist_weight = {a: w / top for a, w in artist_weight.items()}

    total = pool["albums_total"]
    rarity = {
        token: math.log(total / n)
        for token, n in pool["token_counts"].items()
        if n and total > n
    }
    profile_mass = sum(w * rarity.get(t, 0.0) for t, w in profile.items())

    collaborators = pool["collaborators"]
    scored = []
    # Sorted so that one rng seed always gives each candidate the same draw.
    for candidate in sorted(pool["candidates"], key=lambda c: c["id"]):
        track = tracks[candidate["id"]]
        credits = candidate["credits"]

        same = max((artist_weight[a] for a in credits if a in artist_weight), default=0.0)
        worked = max(
            (
                artist_weight.get(other, 0.0)
                for a in credits
                for other in collaborators.get(a, ())
            ),
            default=0.0,
        )
        link = same if same else COLLABORATOR_LINK * worked

        shared = sum(
            profile[t] * rarity.get(t, 0.0) for t in tokens(candidate["id"]) if t in profile
        )
        genre = shared / profile_mass if profile_mass else 0.0

        bucket = 1.0 if candidate["near"] else ELSEWHERE_BUCKET if candidate["in_bucket"] else 0.0
        popularity = (track["popularity"] or 0) / 100.0

        score = (
            W_ARTIST * link
            + W_GENRE * genre
            + W_BUCKET * bucket
            + W_POPULARITY * popularity
            + RANDOM_SPAN * rng.random()
        )
        if same:
            reason = REASON_SAME_ARTIST
        elif worked:
            reason = REASON_COLLABORATOR
        elif candidate["in_bucket"]:
            reason = REASON_OWN_BUCKET
        else:
            reason = REASON_GENRE
        scored.append((score, candidate["id"], reason))
    scored.sort(key=lambda row: (-row[0], row[1]))

    # Songs already queued or recently queued, whatever edition they were.
    scored_ids = {row[1] for row in scored}
    taken = {_song_key(t) for tid, t in tracks.items() if tid not in scored_ids}
    previous_artist = tracks[tail]["artist_id"] if tail in tracks else None
    per_artist: Dict[str, int] = {}
    per_album: Dict[str, int] = {}
    picks: List[Tuple[str, str]] = []
    remaining = scored
    while remaining and len(picks) < count:
        for index, (_, track_id, reason) in enumerate(remaining):
            track = tracks[track_id]
            artist, album = track["artist_id"], track["album_id"]
            if (
                _song_key(track) in taken
                or per_album.get(album, 0) >= MAX_PER_ALBUM
                or (artist and per_artist.get(artist, 0) >= MAX_PER_ARTIST)
                or (artist and artist == previous_artist)
            ):
                continue
            picks.append((track_id, reason))
            taken.add(_song_key(track))
            per_album[album] = per_album.get(album, 0) + 1
            if artist:
                per_artist[artist] = per_artist.get(artist, 0) + 1
            previous_artist = artist
            remaining = remaining[:index] + remaining[index + 1:]
            break
        else:
            break
    return picks


# ── review_buckets.autoplay_state ────────────────────────────────────────────


def state_seeds(state: Optional[Dict[str, Any]]) -> List[str]:
    return [str(s) for s in (state or {}).get("seeds", [])]


def next_state(
    state: Optional[Dict[str, Any]],
    *,
    member_ids: Sequence[str] = (),
    queued_ids: Sequence[str] = (),
    new_run: bool = False,
) -> Dict[str, Any]:
    """The state after queueing ``queued_ids``, of which ``member_ids`` are the
    member's own. ``new_run`` (▶) drops the previous run's seeds."""
    seeds = [] if new_run else state_seeds(state)
    seeds = list(dict.fromkeys([*seeds, *(str(i) for i in member_ids)]))
    recent = [str(r) for r in (state or {}).get("recent", [])]
    recent = [*recent, *(str(i) for i in queued_ids)]
    return {"seeds": seeds[-MAX_SEEDS:], "recent": recent[-MAX_RECENT:]}
