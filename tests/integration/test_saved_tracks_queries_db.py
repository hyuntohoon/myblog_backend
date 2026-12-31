"""GET /api/library/saved-tracks must not issue more queries for a bigger page (#83).

The route builds an AlbumBrief (title, artist names) per row. Loaded lazily that
is two queries per row, and at the workbench's limit=500 the Lambda timed out with
HTTP 500. Mocked route tests cannot see it, so this counts the SELECTs a real
engine runs for the whole request.

Gated on TEST_DB_URL. Rows are seeded inside an outer transaction that is rolled
back on teardown.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

TEST_DB_URL = os.environ.get("TEST_DB_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not TEST_DB_URL, reason="TEST_DB_URL not set"),
]

_ROWS = 8


@pytest.fixture(scope="module")
def engine():
    eng = create_engine(TEST_DB_URL, pool_pre_ping=True)
    yield eng
    eng.dispose()


@pytest.fixture
def conn(engine):
    connection = engine.connect()
    outer = connection.begin()
    try:
        yield connection
    finally:
        outer.rollback()
        connection.close()


@pytest.fixture
def seeded(conn) -> list[str]:
    """Saved tracks, newest first, each on its OWN album with its own two artists.

    Sharing an album or artist between rows would let the session's identity map
    answer the repeat lookups and hide part of an N+1.
    """
    run = uuid.uuid4().hex[:8]
    # Far in the future so these rows are the first page whatever else is there.
    newest = datetime(2999, 1, 1, tzinfo=timezone.utc)
    track_ids = []
    for i in range(_ROWS):
        album_id = conn.execute(
            text("INSERT INTO albums (title, spotify_id) VALUES (:t, :s) RETURNING id"),
            {"t": f"ITEST album {i}", "s": f"itest_nq_al_{run}_{i}"},
        ).scalar_one()
        for j in range(2):
            artist_id = conn.execute(
                text("INSERT INTO artists (name, spotify_id) VALUES (:n, :s) RETURNING id"),
                {"n": f"ITEST artist {i}-{j}", "s": f"itest_nq_ar_{run}_{i}_{j}"},
            ).scalar_one()
            conn.execute(
                text("INSERT INTO album_artists (album_id, artist_id) VALUES (:al, :ar)"),
                {"al": album_id, "ar": artist_id},
            )
        track_id = f"itest_nq_tr_{run}_{i}"
        conn.execute(
            text(
                "INSERT INTO spotify_saved_tracks "
                "(spotify_track_id, track_name, album_id, added_at) "
                "VALUES (:t, 'ITEST track', :al, :at)"
            ),
            {"t": track_id, "al": album_id, "at": newest - timedelta(minutes=i)},
        )
        track_ids.append(track_id)
    return track_ids


@pytest.fixture
def real_db_client(app, client, conn):
    from app.db.session import get_db

    make_session = sessionmaker(bind=conn, join_transaction_mode="create_savepoint")

    def _get_db():
        # A new Session per request, as in production: a shared one would keep the
        # first request's albums in its identity map.
        session = make_session()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _get_db
    return client


def _selects_for(client, conn, limit: int) -> tuple[list[dict], list[str]]:
    selects: list[str] = []

    def record(_conn, _cursor, statement, *_):
        if statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    event.listen(conn, "before_cursor_execute", record)
    try:
        response = client.get("/api/library/saved-tracks", params={"limit": limit})
    finally:
        event.remove(conn, "before_cursor_execute", record)
    assert response.status_code == 200, response.text
    return response.json()["items"], selects


def test_query_count_does_not_grow_with_the_page(real_db_client, conn, seeded):
    small_items, small = _selects_for(real_db_client, conn, limit=2)
    large_items, large = _selects_for(real_db_client, conn, limit=_ROWS)

    # The page really carries what used to be lazy-loaded; otherwise an equal
    # count would prove nothing.
    assert [i["spotify_track_id"] for i in large_items] == seeded
    assert all(len(i["album"]["artist_names"]) == 2 for i in large_items)
    assert len(small_items) == 2
    assert small, "no query was recorded"
    assert len(large) == len(small), (
        f"N+1: {len(small)} SELECTs for 2 rows, {len(large)} for {_ROWS}\n"
        + "\n".join(large)
    )
