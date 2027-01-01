"""FEAT-playback-autoplay Step 2 against a real engine: the candidate query, what it
may read, and the queue writes around it.

Each test builds a small catalogue of its own. ``pick_safely`` rolls back on
failure, so rows are committed (to a savepoint of the outer transaction that is
rolled back on teardown), not merely flushed.
"""

from __future__ import annotations

import os
import random
import threading
import uuid

import pytest
from sqlalchemy import create_engine, delete, text
from sqlalchemy.orm import sessionmaker

from myblog_shared_db.models import (
    Album,
    AlbumGenre,
    Artist,
    Genre,
    ReviewBucket,
    ReviewBucketItem,
    Track,
    User,
)

from app.core import config as cfg
from app.services import autoplay_service as rule
from app.services.bucket_service import BucketService
from app.services.distribution import VARIOUS_ARTISTS
from app.services.playback_service import PlaybackService

TEST_DB_URL = os.environ.get("TEST_DB_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="TEST_DB_URL not set (Neon test branch)"),
]


@pytest.fixture(scope="module")
def engine():
    eng = create_engine(TEST_DB_URL, pool_pre_ping=True)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine):
    conn = engine.connect()
    outer = conn.begin()
    sess = sessionmaker(bind=conn, join_transaction_mode="create_savepoint")()
    try:
        yield sess
    finally:
        sess.close()
        outer.rollback()
        conn.close()


@pytest.fixture
def autoplay_on(monkeypatch):
    monkeypatch.setenv("AUTOPLAY_ENABLED", "true")
    cfg.get_settings.cache_clear()
    yield
    cfg.get_settings.cache_clear()


@pytest.fixture
def svc():
    return BucketService()


def _user(db):
    tag = uuid.uuid4().hex[:12]
    user = User(id=uuid.uuid4(), handle=f"ap-{tag}", display_name="Autoplay")
    db.add(user)
    db.flush()
    return user.id


class Catalogue:
    """Artists with albums and tracks, credited as a sync would write them."""

    def __init__(self, db):
        self.db = db
        self.tag = uuid.uuid4().hex[:10]

    def artist(self, name, *, genres=(), popularity=50):
        artist = Artist(
            name=f"{name} {self.tag}" if name != VARIOUS_ARTISTS else name,
            spotify_id=f"ar-{self.tag}-{uuid.uuid4().hex[:10]}",
            genres=[f"{g} {self.tag}" for g in genres],
            popularity=popularity,
        )
        self.db.add(artist)
        self.db.flush()
        return artist

    def album(self, *artists, tracks=3, titles=None, seconds=200):
        album = Album(title=f"al {self.tag}", spotify_id=f"al-{uuid.uuid4().hex[:16]}")
        album.artists = list(artists)
        self.db.add(album)
        self.db.flush()
        made = []
        for n, title in enumerate(titles or [None] * tracks, start=1):
            track = Track(
                album_id=album.id,
                title=title or f"song {uuid.uuid4().hex[:8]}",
                spotify_id=f"tr-{uuid.uuid4().hex[:16]}",
                track_no=n,
                disc_no=1,
                duration_sec=seconds,
            )
            track.artists = list(artists)
            self.db.add(track)
            made.append(track)
        self.db.flush()
        album.made = made
        return album


@pytest.fixture
def world(db):
    """A member with an empty queue, a seed artist, and other artists sharing its genre."""
    cat = Catalogue(db)
    cat.user = _user(db)
    cat.queue = BucketService().get_or_create_playback_bucket(db, cat.user)
    cat.seed_artist = cat.artist("seed", genres=["k-rap"])
    cat.seed_album = cat.album(cat.seed_artist, tracks=1)
    cat.seed = cat.seed_album.made[0]
    cat.peers = [cat.artist(f"peer{i}", genres=["k-rap"]) for i in range(6)]
    cat.peer_albums = [cat.album(p, tracks=2) for p in cat.peers]
    db.commit()
    return cat


def _play(svc, db, world, *tracks, **kwargs):
    kwargs.setdefault("autoplay", True)
    rows, displaced = svc.replace_playback_queue(
        db,
        world.user,
        str(world.queue.id),
        track_ids=[str(t.id) for t in tracks],
        **kwargs,
    )
    return rows, displaced


def _auto(rows):
    return [r for r in rows if r.autoplay_reason]


def _queue(db, bucket_id):
    db.expire_all()
    return BucketService._queue_rows(db, bucket_id)


def test_play_queues_the_members_song_then_marked_picks(db, svc, world, autoplay_on):
    rows, _ = _play(svc, db, world, world.seed)

    assert rows[0].track_id == world.seed.id and rows[0].autoplay_reason is None
    assert len(rows) >= 4
    assert all(r.autoplay_reason == "genre" for r in rows[1:])
    assert [r.position for r in rows] == list(range(len(rows)))
    assert world.seed.id not in {r.track_id for r in rows[1:]}
    state = db.get(ReviewBucket, world.queue.id).autoplay_state
    assert state["seeds"] == [str(world.seed.id)]
    assert state["recent"] == [str(r.track_id) for r in rows]


def test_play_by_album_and_by_spotify_id_pick_too(db, svc, world, autoplay_on):
    by_album, _ = svc.replace_playback_queue(
        db, world.user, str(world.queue.id), album_id=str(world.seed_album.id), autoplay=True
    )
    assert _auto(by_album)  # read before the next replace deletes these rows
    by_spotify, _ = svc.replace_playback_queue(
        db,
        world.user,
        str(world.queue.id),
        track_ids=[world.peer_albums[0].made[0].spotify_id],
        autoplay=True,
    )
    assert _auto(by_spotify)


def test_the_switches_and_the_queue_length_limit_add_nothing(
    db, svc, world, autoplay_on, monkeypatch
):
    assert not _auto(_play(svc, db, world, world.seed, autoplay=False)[0])

    long = world.album(world.seed_artist, tracks=51)
    db.commit()
    rows, _ = svc.replace_playback_queue(
        db, world.user, str(world.queue.id), album_id=str(long.id), autoplay=True
    )
    assert len(rows) == 51 and not _auto(rows)

    db.get(User, world.user).autoplay_enabled = False
    db.commit()
    assert not _auto(_play(svc, db, world, world.seed)[0])

    db.get(User, world.user).autoplay_enabled = None
    db.get(ReviewBucket, world.queue.id).autoplay_state = None
    db.commit()
    monkeypatch.setenv("AUTOPLAY_ENABLED", "false")
    cfg.get_settings.cache_clear()
    assert not _auto(_play(svc, db, world, world.seed)[0])
    assert db.get(ReviewBucket, world.queue.id).autoplay_state is None


@pytest.mark.parametrize(
    "sabotage",
    [
        "SELECT pg_sleep(2)",  # past the time box
        "SELECT 1/0",
    ],
)
def test_play_fails_open(db, svc, world, autoplay_on, monkeypatch, sabotage):
    monkeypatch.setenv("AUTOPLAY_PICK_TIMEOUT_MS", "50")
    cfg.get_settings.cache_clear()
    monkeypatch.setattr(
        rule, "pick_autoplay", lambda context, count: context.db.execute(text(sabotage))
    )

    rows, _ = _play(svc, db, world, world.seed)

    assert [r.track_id for r in rows] == [world.seed.id]
    # The time box does not outlive the pick.
    assert db.execute(text("SHOW statement_timeout")).scalar_one() != "50ms"


def test_a_failed_autoplay_insert_still_replaces_the_queue(
    db, svc, world, autoplay_on, monkeypatch
):
    monkeypatch.setattr(
        rule, "pick_safely", lambda context: [(str(uuid.uuid4()), "genre")]  # no such track
    )

    rows, _ = _play(svc, db, world, world.seed)

    assert [r.track_id for r in rows] == [world.seed.id]


def test_filters_drop_short_marked_and_other_edition_tracks(db, svc, world, autoplay_on):
    odd = world.album(
        world.seed_artist,
        titles=[
            "Intro",
            "Skit: phone",
            "Middle (Interlude)",
            "Song - Instrumental",
            "Anthem (Inst.)",
            f"{world.seed.title} (Remastered Version)",
            "Introvert",
        ],
    )
    short = world.album(world.seed_artist, tracks=1, seconds=89)
    db.commit()

    for _ in range(5):
        rows, _ = _play(svc, db, world, world.seed)
        picked = {r.track_id for r in _auto(rows)}
        assert short.made[0].id not in picked
        assert picked.isdisjoint({t.id for t in odd.made[:6]})


def test_collaborators_are_candidates_and_various_artists_is_not(
    db, svc, world, autoplay_on
):
    friend = world.artist("friend")
    world.album(world.seed_artist, friend, tracks=1)
    friend_solo = world.album(friend, tracks=1).made[0]
    various = db.query(Artist).filter(Artist.name == VARIOUS_ARTISTS).first() or world.artist(
        VARIOUS_ARTISTS
    )
    stranger = world.artist("stranger")
    world.album(world.seed_artist, various, tracks=1)
    stranger_track = world.album(stranger, various, tracks=1).made[0]
    db.commit()

    rows, _ = _play(svc, db, world, world.seed)

    reasons = {r.track_id: r.autoplay_reason for r in _auto(rows)}
    assert reasons.get(friend_solo.id) == "collaborator"
    assert stranger_track.id not in reasons


def _bucket(db, user_id, *, kind="review", albums=(), tracks=(), artists=()):
    bucket = ReviewBucket(user_id=user_id, name=f"b {uuid.uuid4().hex[:6]}", position=1, kind=kind)
    db.add(bucket)
    db.flush()
    items = [("album", "album_id", a.id) for a in albums]
    items += [("track", "track_id", t.id) for t in tracks]
    items += [("artist", "artist_id", a.id) for a in artists]
    for position, (item_type, column, value) in enumerate(items):
        db.add(
            ReviewBucketItem(
                bucket_id=bucket.id, item_type=item_type, position=position, **{column: value}
            )
        )
    db.flush()
    return bucket


def _far(world, label):
    """A track with no catalogue link to the seed: only a bucket can bring it in."""
    return world.album(world.artist(label), tracks=1).made[0]


def test_only_the_members_own_review_and_to_listen_buckets_are_read(
    db, svc, world, autoplay_on
):
    mine, listen, mine_album, mine_artist = (_far(world, n) for n in ("a", "b", "c", "d"))
    library, theirs, queued = (_far(world, n) for n in ("e", "f", "g"))
    other = _user(db)
    _bucket(db, world.user, tracks=[mine])
    _bucket(db, world.user, kind="to_listen", tracks=[listen])
    _bucket(
        db,
        world.user,
        albums=[db.get(Album, mine_album.album_id)],
        artists=[mine_artist.artists[0]],
    )
    _bucket(db, world.user, kind="spotify_library", tracks=[library])
    _bucket(db, other, tracks=[theirs, world.seed])
    db.commit()
    _play(svc, db, world, queued, autoplay=False)  # in the queue before this ▶
    db.get(ReviewBucket, world.queue.id).autoplay_state = None
    db.commit()

    rows, _ = _play(svc, db, world, world.seed)

    reasons = {r.track_id: r.autoplay_reason for r in _auto(rows)}
    for track in (mine, listen, mine_album, mine_artist):
        assert reasons.get(track.id) == "own_bucket"
    assert not {library.id, theirs.id, queued.id} & reasons.keys()


def test_recently_queued_songs_are_not_picked_again(db, svc, world, autoplay_on):
    first = {r.track_id for r in _auto(_play(svc, db, world, world.seed)[0])}

    second = {r.track_id for r in _auto(_play(svc, db, world, world.seed)[0])}

    assert second and first.isdisjoint(second)


def test_autoplay_rows_are_outside_the_cap_and_undo(db, svc, world, autoplay_on):
    _play(svc, db, world, world.seed)
    assert _auto(_queue(db, world.queue.id))

    # Only the one member row counts: 1 + 1 fits a cap of 2.
    rows, displaced = _play(svc, db, world, world.peer_albums[0].made[0], daily_cap=2)

    assert displaced == [str(world.seed.id)]
    assert rows


def test_autoplay_rows_give_no_youtube_mapping_standing(db, svc, world, autoplay_on):
    rows, _ = _play(svc, db, world, world.seed)
    standing = PlaybackService()._has_standing

    assert standing(db, member_id=world.user, track_id=world.seed.id)
    assert not standing(db, member_id=world.user, track_id=_auto(rows)[0].track_id)


def test_adding_goes_before_the_autoplay_rows_and_joins_the_seeds(
    db, svc, world, autoplay_on
):
    _play(svc, db, world, world.seed)
    single = _far(world, "single")
    extra = world.album(world.artist("extra"), tracks=2)
    db.commit()

    svc.add_item(
        db, world.user, str(world.queue.id), item_type="playback", track_id=str(single.id)
    )
    svc.expand_album_tracks(db, world.user, str(world.queue.id), source_album_id=str(extra.id))

    queue = _queue(db, world.queue.id)
    added = [single.id, *(t.id for t in extra.made)]
    assert [r.track_id for r in queue[1:4]] == added
    assert all(r.autoplay_reason for r in queue[4:])
    positions = [r.position for r in queue]
    assert positions == sorted(set(positions))
    seeds = db.get(ReviewBucket, world.queue.id).autoplay_state["seeds"]
    assert seeds == [str(world.seed.id), *(str(i) for i in added)]


@pytest.mark.parametrize("by_album", [False, True])
def test_adding_survives_a_finished_row_deleted_meanwhile(
    db, svc, world, autoplay_on, monkeypatch, by_album
):
    """The session deletes finished rows without the bucket lock."""
    mine = world.album(world.seed_artist, tracks=1).made[0]
    extra = world.album(world.artist("extra"), tracks=2)
    db.commit()
    rows = _play(svc, db, world, world.seed, mine)[0]
    queue_id = world.queue.id
    head, second, album_id = rows[0].id, mine.id, str(extra.id)
    # As after finished rows have gone: positions no longer start at 0.
    for row in _queue(db, queue_id):
        row.position += 10
    db.commit()
    added = [t.id for t in extra.made] if by_album else [extra.made[0].id]

    def drop_head():
        db.execute(
            delete(ReviewBucketItem)
            .where(ReviewBucketItem.id == head)
            .execution_options(synchronize_session=False)
        )

    if by_album:
        real = svc._queue_rows

        def read_then_drop(session, bucket_id):
            found = real(session, bucket_id)
            drop_head()
            return found

        monkeypatch.setattr(svc, "_queue_rows", read_then_drop)
        svc.expand_album_tracks(db, world.user, str(queue_id), source_album_id=album_id)
        monkeypatch.undo()
    else:
        monkeypatch.setattr(svc, "_check_item_rate_limit", lambda *a, **k: drop_head())
        svc.add_item(
            db, world.user, str(queue_id), item_type="playback", track_id=str(added[0])
        )

    queue = _queue(db, queue_id)
    assert [r.track_id for r in queue[: 1 + len(added)]] == [second, *added]
    assert all(r.autoplay_reason for r in queue[1 + len(added) :])


def test_append_waits_for_three_or_fewer_rows_after_the_anchor(db, svc, world, autoplay_on):
    more = [world.artist(f"more{i}", genres=["k-rap"]) for i in range(8)]
    for artist in more[:2]:
        world.album(artist, tracks=2)
    db.commit()
    rows, _ = _play(svc, db, world, world.seed)
    assert len(rows) > 5
    # Fresh material for the next batch: everything queued so far is excluded.
    for artist in more[2:]:
        world.album(artist, tracks=2)
    db.commit()
    queue_id = str(world.queue.id)

    early = rows[-5].id
    same, added = svc.append_autoplay(db, world.user, queue_id, str(early))
    assert added == 0 and len(same) == len(rows)

    anchor = rows[-4].id
    grown, added = svc.append_autoplay(db, world.user, queue_id, str(anchor))
    assert added >= 3 and len(grown) == len(rows) + added
    assert all(r.autoplay_reason for r in grown[len(rows):])
    assert len({r.track_id for r in grown}) == len(grown)

    # The same anchor again finds the new rows behind it.
    again, added_again = svc.append_autoplay(db, world.user, queue_id, str(anchor))
    assert added_again == 0 and len(again) == len(grown)

    gone, added_gone = svc.append_autoplay(db, world.user, queue_id, str(uuid.uuid4()))
    assert added_gone == 0 and len(gone) == len(grown)


def test_append_stops_at_the_cap_and_at_a_very_long_queue(
    db, svc, world, autoplay_on, monkeypatch
):
    rows = _play(svc, db, world, world.seed, autoplay=False)[0]
    queue_id, anchor = str(world.queue.id), str(rows[-1].id)

    # One row added by the member today, and the cap is one.
    _, added = svc.append_autoplay(db, world.user, queue_id, anchor, daily_cap=1)
    assert added == 0

    monkeypatch.setattr(rule, "MAX_QUEUE_ROWS_FOR_APPEND", 1)
    _, added = svc.append_autoplay(db, world.user, queue_id, anchor, daily_cap=500)
    assert added == 0

    monkeypatch.setattr(rule, "MAX_QUEUE_ROWS_FOR_APPEND", 300)
    _, added = svc.append_autoplay(db, world.user, queue_id, anchor, daily_cap=500)
    assert added >= 3


def test_append_fails_open(db, svc, world, autoplay_on, monkeypatch):
    rows, _ = _play(svc, db, world, world.seed, autoplay=False)
    monkeypatch.setattr(
        rule,
        "pick_autoplay",
        lambda context, count: context.db.execute(text("SELECT 1/0")),
    )

    queue, added = svc.append_autoplay(db, world.user, str(world.queue.id), str(rows[0].id))

    assert added == 0 and [r.track_id for r in queue] == [world.seed.id]


def test_append_and_remove_respect_ownership(db, svc, world, autoplay_on):
    from app.services.bucket_service import BucketNotFoundError

    other = _user(db)
    db.commit()
    for call in (
        lambda: svc.append_autoplay(db, other, str(world.queue.id), str(uuid.uuid4())),
        lambda: svc.remove_upcoming_autoplay(db, other, str(world.queue.id)),
    ):
        with pytest.raises(BucketNotFoundError):
            call()


def test_remove_drops_only_the_autoplay_rows_after_the_playing_one(
    db, svc, world, autoplay_on
):
    rows, _ = _play(svc, db, world, world.seed)
    playing = rows[1].id  # an autoplay row: it stays

    left = svc.remove_upcoming_autoplay(db, world.user, str(world.queue.id), str(playing))

    assert [r.id for r in left] == [rows[0].id, rows[1].id]
    assert [r.id for r in svc.remove_upcoming_autoplay(db, world.user, str(world.queue.id))] == [
        rows[0].id
    ]


def test_a_dragged_autoplay_row_becomes_the_members_own(db, svc, world, autoplay_on):
    rows, _ = _play(svc, db, world, world.seed)
    ids = [str(r.id) for r in rows]
    dragged = ids.pop()
    ids.insert(1, dragged)

    svc.reorder(db, world.user, [{"id": str(world.queue.id), "item_ids": ids}])

    queue = _queue(db, world.queue.id)
    assert str(queue[1].id) == dragged and queue[1].autoplay_reason is None
    assert all(r.autoplay_reason for r in queue[2:])


def test_the_script_can_restrict_the_sources(db, svc, world):
    picks = rule.pick_autoplay(
        rule.AutoplayContext(
            db=db,
            user_id=world.user,
            seed_ids=[str(world.seed.id)],
            current=str(world.seed.id),
            use_genre=False,
            use_own_buckets=False,
            rng=random.Random(1),
        ),
        25,
    )
    assert picks == []  # the peers are reachable only through the genre source


def test_two_devices_asking_at_once_get_one_batch(engine, autoplay_on):
    """Real connections and real commits: the row lock is what is under test."""
    Session = sessionmaker(bind=engine)
    svc = BucketService()
    setup = Session()
    cat = Catalogue(setup)
    cat.user = _user(setup)
    cat.queue = svc.get_or_create_playback_bucket(setup, cat.user)
    seed_artist = cat.artist("seed", genres=["k-rap"])
    seed = cat.album(seed_artist, tracks=1).made[0]
    peers = [cat.artist(f"peer{i}", genres=["k-rap"]) for i in range(6)]
    for peer in peers:
        cat.album(peer, tracks=2)
    setup.commit()
    rows, _ = svc.replace_playback_queue(
        setup, cat.user, str(cat.queue.id), track_ids=[str(seed.id)]
    )
    queue_id, anchor, user_id = str(cat.queue.id), str(rows[0].id), cat.user
    artist_ids = [seed_artist.id, *(p.id for p in peers)]
    setup.close()

    barrier = threading.Barrier(2)
    added: list[int] = []

    def ask():
        session = Session()
        try:
            barrier.wait()
            added.append(BucketService().append_autoplay(session, user_id, queue_id, anchor)[1])
        finally:
            session.close()

    try:
        threads = [threading.Thread(target=ask) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert sorted(added)[0] == 0 and sorted(added)[1] >= 3
    finally:
        cleanup = Session()
        cleanup.execute(delete(User).where(User.id == user_id))
        album_ids = [
            a.id for a in cleanup.query(Album).filter(Album.title == f"al {cat.tag}").all()
        ]
        cleanup.execute(delete(Album).where(Album.id.in_(album_ids)))
        cleanup.execute(delete(Artist).where(Artist.id.in_(artist_ids)))
        cleanup.commit()
        cleanup.close()
