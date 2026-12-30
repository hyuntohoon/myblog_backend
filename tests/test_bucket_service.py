"""BucketService logic that needs no Postgres. The SQL itself (the partial-unique indexes,
the real joins) is proved in tests/integration/test_bucket_service_db.py."""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.bucket_service import BucketService, DuplicateItemError

_BUCKET, _ITEM = uuid.UUID(int=1), uuid.UUID(int=2)


class TestReorderDuplicate:
    def _move(self, message):
        db = MagicMock()
        q = db.query.return_value
        q.filter.return_value.filter.return_value.all.return_value = [(_BUCKET, "general", "review")]
        q.join.return_value.filter.return_value.filter.return_value.all.return_value = [
            SimpleNamespace(id=_ITEM, item_type="album", bucket_id=uuid.UUID(int=9), position=3)
        ]
        db.commit.side_effect = IntegrityError("UPDATE", {}, Exception(message))
        payload = [{"id": str(_BUCKET), "item_ids": [str(_ITEM)]}]
        return db, lambda: BucketService().reorder(db, uuid.UUID(int=7), payload)

    @pytest.mark.parametrize("index", [
        "uq_review_bucket_items_album", "uq_review_bucket_items_track",
    ])
    def test_unique_violation_rolls_back_as_duplicate(self, index):
        db, move = self._move(f'duplicate key value violates unique constraint "{index}"')
        with pytest.raises(DuplicateItemError):
            move()
        db.rollback.assert_called_once()

    def test_another_constraint_is_not_called_a_duplicate(self):
        db, move = self._move('violates foreign key constraint "review_bucket_items_bucket_id_fkey"')
        with pytest.raises(IntegrityError):
            move()
        db.rollback.assert_called_once()

def test_only_published_posts_count_as_reviewed():
    published, draft, archived, both = (uuid.UUID(int=i) for i in range(1, 5))
    engine = create_engine("sqlite://")
    with Session(engine) as db:
        db.execute(text("CREATE TABLE posts (id CHAR(32), status TEXT)"))
        db.execute(text("CREATE TABLE post_albums (post_id CHAR(32), album_id CHAR(32))"))
        rows = [(published, "published"), (draft, "draft"), (archived, "archived"),
                (both, "draft"), (both, "published")]
        for i, (album, status) in enumerate(rows):
            post = uuid.UUID(int=100 + i).hex
            db.execute(text("INSERT INTO posts VALUES (:p, :s)"), {"p": post, "s": status})
            db.execute(text("INSERT INTO post_albums VALUES (:p, :a)"), {"p": post, "a": album.hex})
        got = BucketService().reviewed_album_ids(db, [published, draft, archived, both])
    assert got == {str(published), str(both)}
