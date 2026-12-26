"""Real-engine test for the albums of one genre (`GenreService.list_albums`).

The order, the paging and the count are SQL, so a mocked session proves nothing
about them. Everything runs in a transaction that is rolled back.
"""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.services.genre_service import GenreNotFoundError, GenreService
from tests.integration.catalog import seed_catalog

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
    session = sessionmaker(bind=conn, join_transaction_mode="create_savepoint")()
    yield session
    session.close()
    outer.rollback()
    conn.close()


@pytest.fixture
def tagged(db):
    """Fixture popularity runs 60, 55, 45, 35, 25 for albums One to Five."""
    cat = seed_catalog(db)
    genre = cat.genre_ids[0]
    for album_id, confidence in [
        (cat.album_ids[0], "low"),
        (cat.album_ids[1], "high"),
        (cat.album_ids[2], "high"),
        (cat.album_ids[4], "high"),
    ]:
        db.execute(
            text(
                "INSERT INTO album_genres (album_id, genre_id, source, confidence)"
                " VALUES (:a, :g, 'fixture', :c)"
            ),
            {"a": album_id, "g": genre, "c": confidence},
        )
    # A missing popularity must sort last, not first (Postgres puts NULL first).
    db.execute(text("UPDATE albums SET popularity = NULL WHERE id = :a"), {"a": cat.album_ids[2]})
    return cat


def _titles(albums):
    return [a.title for a in albums]


def test_sure_labels_first_then_best_known(db, tagged):
    albums, total = GenreService().list_albums(db, "fixture-genre-1", limit=12, offset=0)

    assert _titles(albums) == [
        "Fixture Album Two",
        "Fixture Album Five",
        "Fixture Album Three",
        "Fixture Album One",
    ]
    assert total == 4
    assert [a.name for a in albums[0].artists] == ["Fixture Artist Two"]


def test_pages_do_not_overlap_and_keep_the_total(db, tagged):
    svc = GenreService()
    first, total_1 = svc.list_albums(db, "fixture-genre-1", limit=3, offset=0)
    second, total_2 = svc.list_albums(db, "fixture-genre-1", limit=3, offset=3)

    assert _titles(first) + _titles(second) == [
        "Fixture Album Two",
        "Fixture Album Five",
        "Fixture Album Three",
        "Fixture Album One",
    ]
    assert total_1 == total_2 == 4


def test_ties_go_to_the_newer_album_then_a_fixed_order(db, tagged):
    ids = tagged.album_ids
    db.execute(text("UPDATE albums SET popularity = 50 WHERE id = ANY(CAST(:i AS uuid[]))"), {"i": ids})
    # Two and Three share a date, so only `id` can order them; Five is newest.
    db.execute(text("UPDATE albums SET release_date = '2020-01-01' WHERE id = ANY(CAST(:i AS uuid[]))"), {"i": ids[1:3]})
    db.execute(text("UPDATE albums SET release_date = '2025-01-01' WHERE id = :a"), {"a": ids[4]})
    # Rewrite the row that must come first last, so storage order is the wrong one.
    db.execute(text("UPDATE albums SET title = title WHERE id = :a"), {"a": ids[1]})
    svc = GenreService()

    pages = [svc.list_albums(db, "fixture-genre-1", limit=1, offset=o)[0] for o in range(4)]

    assert [_titles(p) for p in pages] == [
        ["Fixture Album Five"],
        ["Fixture Album Two"],
        ["Fixture Album Three"],
        ["Fixture Album One"],
    ]


def test_total_matches_the_count_on_the_genre_map(db, tagged):
    svc = GenreService()
    _, total = svc.list_albums(db, "fixture-genre-1", limit=1, offset=0)
    on_map = {g.slug: g.album_count for g in svc.list_tree(db)}

    assert on_map["fixture-genre-1"] == total


def test_genre_without_albums_is_empty_and_unknown_genre_raises(db, tagged):
    svc = GenreService()

    assert svc.list_albums(db, "fixture-genre-2", limit=12, offset=0) == ([], 0)
    with pytest.raises(GenreNotFoundError):
        svc.list_albums(db, "fixture-genre-nope", limit=12, offset=0)


def test_artists_are_loaded_in_one_query(db, tagged):
    db.expire_all()
    seen = []
    conn = db.connection()
    listener = lambda *a: seen.append(a[2])  # noqa: E731
    event.listen(conn, "before_cursor_execute", listener)
    try:
        albums, _ = GenreService().list_albums(db, "fixture-genre-1", limit=12, offset=0)
        _ = [[x.name for x in a.artists] for a in albums]
    finally:
        event.remove(conn, "before_cursor_execute", listener)

    # genre id, total, albums, artists
    assert len(seen) == 4
