"""FEAT-playback-autoplay Step 2: the one query behind the picking rule.

Everything the rule needs is gathered in a single statement and ranked in Python
(`app/services/autoplay_service.py`). The Lambda and the database are in different
regions, so a query per source would spend the latency budget on round trips.

Inputs are catalogue facts and what the member did in buckit. The playback queue
and the ``spotify_library`` bucket are never read as taste signals, other members'
buckets are never read, and no listening-history table is touched.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.distribution import VARIOUS_ARTISTS

SAME_ARTIST_TRACKS = 60
COLLABORATORS = 20
COLLABORATOR_TRACKS = 80
OWN_BUCKET_TRACKS = 80
GENRE_ALBUMS = 100
GENRE_ALBUMS_PER_ARTIST = 3
MIN_TRACK_SECONDS = 90

# Titles the rule never picks (Postgres regex, matched case-insensitively). The last
# branch is the "(Inst.)" / "- inst" marker Korean releases use.
SKIP_TITLE = r"\y(intro|outro|skit|interlude|instrumental)\y|(\(|\[|-\s)\s*inst\.?\s*(\)|\]|$)"

# The own-bucket kinds that count as taste. Anything not listed is not read.
TASTE_BUCKET_KINDS = ("review", "to_listen")

_POOL_SQL = text(
    """
WITH
seed AS MATERIALIZED (
    SELECT t.id, t.album_id, t.spotify_id,
           row_number() OVER (
               ORDER BY t.disc_no NULLS LAST, t.track_no NULLS LAST, t.created_at, t.id
           ) AS album_order
      FROM tracks t
     WHERE t.id = ANY(CAST(:seed_ids AS uuid[]))
        OR t.spotify_id = ANY(CAST(:seed_refs AS text[]))
        OR t.album_id = CAST(:seed_album_id AS uuid)
),
excluded AS MATERIALIZED (
    SELECT id FROM seed
    UNION
    SELECT t.id FROM tracks t WHERE t.id = ANY(CAST(:exclude_ids AS uuid[]))
    UNION
    SELECT CAST(r.value AS uuid)
      FROM review_buckets b
     CROSS JOIN LATERAL jsonb_array_elements_text(b.autoplay_state -> 'recent') AS r(value)
     WHERE b.id = CAST(:bucket_id AS uuid) AND b.user_id = CAST(:user_id AS uuid)
),
playable AS NOT MATERIALIZED (
    SELECT t.id, t.album_id
      FROM tracks t
     WHERE (t.duration_sec IS NULL OR t.duration_sec >= :min_seconds)
       AND t.title !~* :skip_title
       AND t.id NOT IN (SELECT id FROM excluded)
),
seed_main AS MATERIALIZED (
    SELECT DISTINCT ON (s.id) s.id AS track_id, a.id AS artist_id
      FROM seed s
      JOIN track_artists ta ON ta.track_id = s.id
      JOIN artists a ON a.id = ta.artist_id AND a.name <> :various
      LEFT JOIN album_artists aa ON aa.album_id = s.album_id AND aa.artist_id = a.id
     ORDER BY s.id, (aa.artist_id IS NULL), a.popularity DESC NULLS LAST, a.name, a.id
),
seed_artist AS MATERIALIZED (
    SELECT DISTINCT artist_id AS id FROM seed_main
),
collab_credit AS (
    SELECT other.artist_id AS id, mine.artist_id AS with_id, other.track_id AS work_id
      FROM seed_artist sa
      JOIN track_artists mine ON mine.artist_id = sa.id
      JOIN track_artists other ON other.track_id = mine.track_id
    UNION ALL
    SELECT other.artist_id, mine.artist_id, other.album_id
      FROM seed_artist sa
      JOIN album_artists mine ON mine.artist_id = sa.id
      JOIN album_artists other ON other.album_id = mine.album_id
),
collab AS MATERIALIZED (
    SELECT c.id, jsonb_agg(DISTINCT c.with_id) AS with_ids
      FROM collab_credit c
      JOIN artists a ON a.id = c.id AND a.name <> :various
     WHERE c.id NOT IN (SELECT id FROM seed_artist)
     GROUP BY c.id, a.popularity
     ORDER BY count(DISTINCT c.work_id) DESC, a.popularity DESC NULLS LAST, c.id
     LIMIT :collaborators
),
own_item AS MATERIALIZED (
    SELECT i.bucket_id, i.item_type, i.track_id, i.artist_id,
           CASE WHEN i.item_type = 'track' THEN t.album_id ELSE i.album_id END AS album_id
      FROM review_buckets b
      JOIN review_bucket_items i ON i.bucket_id = b.id
      LEFT JOIN tracks t ON i.item_type = 'track' AND t.id = i.track_id
     WHERE b.user_id = CAST(:user_id AS uuid)
       AND b.kind = ANY(CAST(:taste_kinds AS text[]))
       AND i.item_type IN ('album', 'track', 'artist')
),
own_track AS (
    SELECT track_id AS id FROM own_item WHERE item_type = 'track' AND track_id IS NOT NULL
),
own_credit AS (
    SELECT o.bucket_id, aa.artist_id
      FROM own_item o JOIN album_artists aa ON aa.album_id = o.album_id
     WHERE o.item_type = 'album'
    UNION
    SELECT o.bucket_id, ta.artist_id
      FROM own_item o JOIN track_artists ta ON ta.track_id = o.track_id
     WHERE o.item_type = 'track'
    UNION
    SELECT bucket_id, artist_id FROM own_item WHERE item_type = 'artist'
),
near_bucket AS MATERIALIZED (
    SELECT bucket_id FROM own_item WHERE album_id IN (SELECT album_id FROM seed)
    UNION
    SELECT bucket_id FROM own_credit WHERE artist_id IN (SELECT id FROM seed_artist)
),
same_src AS (
    SELECT p.id FROM playable p
     WHERE p.id IN (
               SELECT ta.track_id FROM track_artists ta
                WHERE ta.artist_id IN (SELECT id FROM seed_artist))
     ORDER BY md5(CAST(p.id AS text) || :salt)
     LIMIT :same_tracks
),
collab_src AS (
    SELECT p.id FROM playable p
     WHERE p.id IN (
               SELECT ta.track_id FROM track_artists ta
                WHERE ta.artist_id IN (SELECT id FROM collab))
     ORDER BY md5(CAST(p.id AS text) || :salt)
     LIMIT :collab_tracks
),
own_pick AS (
    SELECT p.id, o.bucket_id IN (SELECT bucket_id FROM near_bucket) AS near
      FROM own_item o
      JOIN playable p ON p.id = o.track_id
     WHERE o.item_type = 'track'
    UNION ALL
    (SELECT DISTINCT ON (p.album_id)
            p.id, o.bucket_id IN (SELECT bucket_id FROM near_bucket) AS near
       FROM own_item o
       JOIN playable p ON p.album_id = o.album_id
      WHERE o.item_type = 'album'
      ORDER BY p.album_id, (p.id IN (SELECT id FROM own_track)) DESC, near DESC,
               md5(CAST(p.id AS text) || :salt))
    UNION ALL
    (SELECT DISTINCT ON (o.artist_id)
            p.id, o.bucket_id IN (SELECT bucket_id FROM near_bucket) AS near
       FROM own_item o
       JOIN track_artists ta ON ta.artist_id = o.artist_id
       JOIN playable p ON p.id = ta.track_id
      WHERE o.item_type = 'artist'
      ORDER BY o.artist_id, (p.id IN (SELECT id FROM own_track)) DESC, near DESC,
               md5(CAST(p.id AS text) || :salt))
),
own_src AS (
    SELECT id FROM own_pick
     GROUP BY id
     ORDER BY bool_or(near) DESC, md5(CAST(id AS text) || :salt)
     LIMIT :own_tracks
),
seed_string AS MATERIALIZED (
    SELECT DISTINCT g.value
      FROM seed_artist s
      JOIN artists a ON a.id = s.id
     CROSS JOIN LATERAL jsonb_array_elements_text(a.genres) AS g(value)
),
string_artist AS MATERIALIZED (
    SELECT a.id, a.name, a.popularity, a.genres
      FROM artists a
     WHERE a.genres ?| (SELECT array_agg(value) FROM seed_string)
),
seed_label AS MATERIALIZED (
    SELECT DISTINCT ag.genre_id AS id
      FROM seed s
      JOIN album_genres ag ON ag.album_id = s.album_id
      JOIN genres g ON g.id = ag.genre_id AND g.parent_id IS NULL
),
string_pool AS MATERIALIZED (
    SELECT aa.album_id, sa.id AS artist_id, sa.popularity
      FROM string_artist sa
      JOIN album_artists aa ON aa.artist_id = sa.id
     WHERE sa.name <> :various AND sa.id NOT IN (SELECT id FROM seed_artist)
),
label_pool AS (
    SELECT ag.album_id, a.id AS artist_id, a.popularity
      FROM album_genres ag
      JOIN album_artists aa ON aa.album_id = ag.album_id
      JOIN artists a ON a.id = aa.artist_id
     WHERE ag.genre_id IN (SELECT id FROM seed_label)
       AND NOT EXISTS (SELECT 1 FROM string_pool)
       AND a.name <> :various AND a.id NOT IN (SELECT id FROM seed_artist)
),
genre_ranked AS (
    SELECT album_id, popularity,
           row_number() OVER (
               PARTITION BY artist_id ORDER BY md5(CAST(album_id AS text) || :salt)
           ) AS nth
      FROM (SELECT * FROM string_pool UNION ALL SELECT * FROM label_pool) AS pool
),
genre_album AS (
    SELECT album_id FROM genre_ranked
     WHERE nth <= :per_artist
     GROUP BY album_id
     ORDER BY max(popularity) DESC NULLS LAST, md5(CAST(album_id AS text) || :salt)
     LIMIT :genre_albums
),
genre_src AS (
    SELECT DISTINCT ON (p.album_id) p.id FROM playable p
     WHERE p.album_id IN (SELECT album_id FROM genre_album)
     ORDER BY p.album_id, (p.id IN (SELECT id FROM own_track)) DESC,
              md5(CAST(p.id AS text) || :salt)
),
cand AS MATERIALIZED (
    SELECT id FROM same_src
    UNION SELECT id FROM collab_src
    UNION SELECT id FROM own_src WHERE CAST(:use_own AS boolean)
    UNION SELECT id FROM genre_src WHERE CAST(:use_genre AS boolean)
),
described AS MATERIALIZED (
    SELECT DISTINCT ON (t.id)
           t.id, t.album_id, t.title,
           a.id AS artist_id, a.popularity, a.genres
      FROM tracks t
      LEFT JOIN track_artists ta ON ta.track_id = t.id
      LEFT JOIN artists a ON a.id = ta.artist_id AND a.name <> :various
      LEFT JOIN album_artists aa ON aa.album_id = t.album_id AND aa.artist_id = a.id
     WHERE t.id IN (SELECT id FROM cand UNION SELECT id FROM excluded)
     ORDER BY t.id, (a.id IS NULL), (aa.artist_id IS NULL),
              a.popularity DESC NULLS LAST, a.name, a.id
),
own_hit AS (
    SELECT d.id, bool_or(o.bucket_id IN (SELECT bucket_id FROM near_bucket)) AS near
      FROM described d
      JOIN own_item o
        ON (o.item_type = 'track' AND o.track_id = d.id)
        OR (o.item_type = 'album' AND o.album_id = d.album_id)
        OR (o.item_type = 'artist' AND o.artist_id = d.artist_id)
     WHERE d.id IN (SELECT id FROM cand)
     GROUP BY d.id
),
credits AS (
    SELECT ta.track_id AS id, jsonb_agg(ta.artist_id) AS artist_ids
      FROM track_artists ta
     WHERE ta.track_id IN (SELECT id FROM cand)
     GROUP BY ta.track_id
),
wanted_album AS (
    SELECT DISTINCT album_id FROM described
     WHERE id IN (SELECT id FROM cand UNION SELECT id FROM seed)
),
labels AS (
    SELECT ag.album_id, jsonb_agg(ag.genre_id) AS genre_ids
      FROM album_genres ag
      JOIN genres g ON g.id = ag.genre_id AND g.parent_id IS NULL
     WHERE ag.album_id IN (SELECT album_id FROM wanted_album)
     GROUP BY ag.album_id
),
token_count AS (
    SELECT 's:' || g.value AS token, count(DISTINCT aa.album_id) AS n
      FROM string_artist sa
     CROSS JOIN LATERAL jsonb_array_elements_text(sa.genres) AS g(value)
      JOIN album_artists aa ON aa.artist_id = sa.id
     WHERE g.value IN (SELECT value FROM seed_string)
     GROUP BY g.value
    UNION ALL
    SELECT 'l:' || CAST(genre_id AS text), count(*)
      FROM album_genres
     WHERE genre_id IN (SELECT id FROM seed_label)
     GROUP BY genre_id
)
SELECT jsonb_build_object(
    'seeds', COALESCE((
        SELECT jsonb_agg(jsonb_build_object(
                   'id', id, 'spotify_id', spotify_id, 'album_order', album_order))
          FROM seed), '[]'),
    'tracks', COALESCE((
        SELECT jsonb_object_agg(id, jsonb_build_object(
                   'album_id', album_id, 'title', title, 'artist_id', artist_id,
                   'popularity', popularity, 'genres', genres))
          FROM described), '{}'),
    'candidates', COALESCE((
        SELECT jsonb_agg(jsonb_build_object(
                   'id', c.id,
                   'credits', COALESCE(cr.artist_ids, '[]'),
                   'in_bucket', h.id IS NOT NULL,
                   'near', COALESCE(h.near, FALSE)))
          FROM cand c
          LEFT JOIN credits cr ON cr.id = c.id
          LEFT JOIN own_hit h ON h.id = c.id), '[]'),
    'collaborators', COALESCE((SELECT jsonb_object_agg(id, with_ids) FROM collab), '{}'),
    'labels', COALESCE((SELECT jsonb_object_agg(album_id, genre_ids) FROM labels), '{}'),
    'token_counts', COALESCE((SELECT jsonb_object_agg(token, n) FROM token_count), '{}'),
    'albums_total', (SELECT count(*) FROM albums)
) AS pool
"""
)


def load_candidate_pool(
    db: Session,
    *,
    user_id: str,
    bucket_id: Optional[str],
    seed_ids: Sequence[str] = (),
    seed_refs: Sequence[str] = (),
    seed_album_id: Optional[str] = None,
    exclude_ids: Sequence[str] = (),
    salt: str,
    use_own_buckets: bool = True,
    use_genre: bool = True,
) -> Dict[str, Any]:
    """The seeds, candidates and catalogue facts the rule ranks. Read-only.

    ``seed_ids`` are track UUIDs, ``seed_refs`` Spotify track ids and
    ``seed_album_id`` a whole album; any mix works. Tracks in the queue bucket's
    ``autoplay_state.recent`` list are excluded along with ``exclude_ids``.
    """
    return db.execute(
        _POOL_SQL,
        {
            "user_id": user_id,
            "bucket_id": bucket_id,
            "seed_ids": list(seed_ids),
            "seed_refs": list(seed_refs),
            "seed_album_id": seed_album_id,
            "exclude_ids": list(exclude_ids),
            "salt": salt,
            "various": VARIOUS_ARTISTS,
            "skip_title": SKIP_TITLE,
            "min_seconds": MIN_TRACK_SECONDS,
            "taste_kinds": list(TASTE_BUCKET_KINDS),
            "collaborators": COLLABORATORS,
            "same_tracks": SAME_ARTIST_TRACKS,
            "collab_tracks": COLLABORATOR_TRACKS,
            "own_tracks": OWN_BUCKET_TRACKS,
            "genre_albums": GENRE_ALBUMS,
            "per_artist": GENRE_ALBUMS_PER_ARTIST,
            "use_own": use_own_buckets,
            "use_genre": use_genre,
        },
    ).scalar_one()
