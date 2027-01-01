"""FEAT-playback-autoplay Step 2: the parts of rules-v1 that need no database.

The query that feeds the rule is covered in tests/integration/test_autoplay_db.py.
"""

from __future__ import annotations

import random
from itertools import combinations
from types import SimpleNamespace

import pytest

from app.services import autoplay_service as rule
from app.services.bucket_service import BucketService


def _track(artist, album, title=None, genres=(), popularity=50):
    return {
        "album_id": album,
        "title": title or f"{artist}-{album}-{random.random()}",
        "artist_id": artist,
        "popularity": popularity,
        "genres": list(genres),
    }


def _cand(track_id, artist, *, in_bucket=False, near=False, extra_credits=()):
    return {
        "id": track_id,
        "credits": [artist, *extra_credits],
        "in_bucket": in_bucket,
        "near": near,
    }


def _pool(tracks, candidates, *, collaborators=None, token_counts=None):
    return {
        "tracks": tracks,
        "candidates": candidates,
        "collaborators": collaborators or {},
        "labels": {},
        "token_counts": token_counts or {},
        "albums_total": 1000,
    }


def _rank(pool, seeds=("seed",), current="seed", tail="seed", count=25):
    return rule.rank(
        pool, seed_ids=list(seeds), current=current, tail=tail, count=count,
        rng=random.Random(1),
    )


def _many(artists, per_artist, per_album=1):
    """``per_artist`` candidates for each artist, ``per_album`` per album."""
    tracks, cands = {"seed": _track("seed-artist", "seed-album")}, []
    for a in artists:
        for i in range(per_artist):
            tid = f"{a}-t{i}"
            tracks[tid] = _track(a, f"{a}-al{i // per_album}", title=tid)
            cands.append(_cand(tid, a))
    return tracks, cands


def test_at_most_three_songs_per_main_artist():
    tracks, cands = _many(["a", "b"], 10)
    picks = _rank(_pool(tracks, cands))

    by_artist = [tracks[t]["artist_id"] for t, _ in picks]
    assert by_artist.count("a") == 3 and by_artist.count("b") == 3


def test_at_most_two_songs_per_album():
    tracks, cands = _many(["a", "b", "c"], 4, per_album=4)
    picks = _rank(_pool(tracks, cands))

    albums = [tracks[t]["album_id"] for t, _ in picks]
    assert {albums.count(a) for a in set(albums)} == {2}


def test_never_the_same_main_artist_twice_in_a_row():
    tracks, cands = _many(["a", "b", "c", "d"], 5)
    picks = _rank(_pool(tracks, cands))

    order = [tracks[t]["artist_id"] for t, _ in picks]
    assert all(x != y for x, y in zip(order, order[1:]))
    assert len(order) == 12


def test_the_first_pick_does_not_repeat_the_queues_last_artist():
    tracks, cands = _many(["a", "b"], 3)
    tracks["last"] = _track("a", "queued-album")
    picks = _rank(_pool(tracks, cands), seeds=("seed", "last"), tail="last")

    assert tracks[picks[0][0]]["artist_id"] == "b"


def test_one_artist_only_cannot_alternate_so_picks_stop_at_one():
    tracks, cands = _many(["a"], 10)
    assert len(_rank(_pool(tracks, cands))) == 1


def test_another_edition_of_a_queued_song_is_not_picked():
    tracks = {
        "seed": _track("s", "al0", title="Night Drive"),
        "same": _track("s", "al1", title="Night Drive - 2011 Remaster"),
        "live": _track("s", "al2", title="Night Drive (Live)"),
    }
    picks = _rank(_pool(tracks, [_cand("same", "s"), _cand("live", "s")]), tail=None)

    assert [t for t, _ in picks] == ["live"]


def test_two_editions_of_one_song_are_picked_once():
    tracks = {
        "seed": _track("s", "al0"),
        "one": _track("a", "al1", title="Song"),
        "two": _track("a", "al2", title="Song (Deluxe Version)"),
    }
    picks = _rank(_pool(tracks, [_cand("one", "a"), _cand("two", "a")]))

    assert len(picks) == 1


@pytest.mark.parametrize(
    "title, key",
    [
        ("Song - Remastered 2011", "song"),
        ("Song (Radio Edit)", "song"),
        ("Song [Anniversary Reissue]", "song"),
        ("Song (Remix)", "song (remix)"),
        ("Edit", "edit"),
    ],
)
def test_title_key(title, key):
    assert rule.title_key(title) == key


def test_reasons_and_their_order():
    tracks = {
        "seed": _track("s", "al0", genres=["k-rap"]),
        "same": _track("s", "al1"),
        "worked": _track("w", "al2"),
        "mine": _track("m", "al3"),
        "genre": _track("g", "al4", genres=["k-rap"]),
    }
    pool = _pool(
        tracks,
        [
            _cand("same", "s"),
            _cand("worked", "w"),
            _cand("mine", "m", in_bucket=True),
            _cand("genre", "g"),
        ],
        collaborators={"w": ["s"]},
        token_counts={"s:k-rap": 10},
    )
    picks = _rank(pool, tail=None)

    assert picks == [
        ("same", "same_artist"),  # 0.40
        ("genre", "genre"),  # 0.30
        ("worked", "collaborator"),  # 0.24
        ("mine", "own_bucket"),  # 0.10
    ]


def test_the_current_song_carries_half_the_seed_weight():
    weights = rule._seed_weights(["a", "b", "c"], "a")
    assert weights == {"a": 0.5, "b": 0.25, "c": 0.25}
    assert rule._seed_weights(["a"], "a") == {"a": 1.0}
    assert rule._seed_weights(["a", "b"], None) == {"a": 0.5, "b": 0.5}


def test_next_state_keeps_the_newest_and_a_new_run_drops_old_seeds():
    state = {"seeds": ["old"], "recent": [str(i) for i in range(299)]}

    added = rule.next_state(state, member_ids=["m"], queued_ids=["m", "p"])
    assert added["seeds"] == ["old", "m"]
    assert len(added["recent"]) == 300 and added["recent"][-2:] == ["m", "p"]

    played = rule.next_state(state, member_ids=["m"], queued_ids=["m"], new_run=True)
    assert played["seeds"] == ["m"]


# ── a member's drag ──────────────────────────────────────────────────────────


def _rows(spec):
    """"M1 A1" → rows in that order, A* marked as autoplay."""
    rows = {
        name: SimpleNamespace(
            id=name,
            bucket_id="q",
            position=pos,
            autoplay_reason="genre" if name.startswith("A") else None,
        )
        for pos, name in enumerate(spec.split())
    }
    return rows


def _marked_after(before, after, moved=None):
    rows = _rows(before)
    BucketService._unmark_moved([{"id": "q", "item_ids": after.split()}], rows, moved)
    return {name for name, row in rows.items() if row.autoplay_reason}


@pytest.mark.parametrize(
    "before, after, still_marked",
    [
        ("M1 A1 A2 A3", "M1 A1 A2 A3", {"A1", "A2", "A3"}),  # nothing moved
        ("M1 A1 A2 A3", "M1 A3 A1 A2", {"A1", "A2"}),  # dragged up
        ("M1 A1 A2 A3", "M1 A2 A3 A1", {"A2", "A3"}),  # dragged down
        ("M1 M2 A1 A2", "M1 A1 M2 A2", {"A2"}),  # ambiguous swap: the autoplay row moved
        ("M1 M2 A1 A2", "M1 A1 A2 M2", {"A1", "A2"}),  # a member row dragged past them
    ],
)
def test_a_moved_autoplay_row_becomes_the_members_own(before, after, still_marked):
    assert _marked_after(before, after) == still_marked


@pytest.mark.parametrize(
    "before, after, moved, still_marked",
    [
        ("S A1 A2 A3", "S A2 A1 A3", "A2", {"A1", "A3"}),  # one step up
        ("S M A1 A2", "S A1 M A2", "M", {"A1", "A2"}),  # the member's own row, one step
        ("S A1 A2", "S A1 A2", "gone", {"A1", "A2"}),
    ],
)
def test_the_named_row_is_the_one_that_moved(before, after, moved, still_marked):
    assert _marked_after(before, after, moved) == still_marked


def test_ids_listed_many_times_count_once():
    rows = _rows("M1 A1 A2")
    # The last place listed is where a row ends up, so nothing moved here.
    order = ["A1"] * 50_000 + ["M1", "A1", "A2"]

    BucketService._unmark_moved([{"id": "q", "item_ids": order}], rows)

    assert rows["A1"].autoplay_reason and rows["A2"].autoplay_reason


def test_the_kept_run_is_the_heaviest_in_any_order():
    """Against the plain quadratic search on random orders."""
    rng = random.Random(7)
    for _ in range(500):
        size = rng.randrange(1, 9)
        rows = [
            SimpleNamespace(id=str(i), position=i, autoplay_reason=rng.choice([None, "genre"]))
            for i in rng.sample(range(size), size)
        ]
        best = max(
            (
                (len(run), sum(1 for r in run if not r.autoplay_reason))
                for n in range(1, size + 1)
                for run in combinations(rows, n)
                if all(a.position < b.position for a, b in zip(run, run[1:]))
            )
        )

        kept = [rows[i] for i in sorted(BucketService._longest_kept_run(rows))]

        assert all(a.position < b.position for a, b in zip(kept, kept[1:]))
        assert (len(kept), sum(1 for r in kept if not r.autoplay_reason)) == best


def test_a_row_moved_to_another_bucket_loses_its_mark():
    rows = _rows("M1 A1")
    BucketService._unmark_moved([{"id": "other", "item_ids": ["A1"]}], rows)
    assert rows["A1"].autoplay_reason is None


# ── adding while autoplay rows are queued ───────────────────────────────────


@pytest.mark.parametrize(
    "queue, playing, before",
    [
        ("M1 M2 A1 A2", None, "A1"),
        ("A1 A2 A3", "A2", "A3"),  # after the playing autoplay row
        ("A1 A2", None, "A2"),  # the head counts as playing
        ("M1 M2", None, None),  # no autoplay rows: the end, as before
    ],
)
def test_added_rows_go_before_the_first_upcoming_autoplay_row(queue, playing, before):
    cut = BucketService._autoplay_cut(list(_rows(queue).values()), playing)

    assert (cut and cut.id) == before
