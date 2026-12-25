"""BucketService logic that needs no Postgres. The SQL itself (the partial-unique indexes,
the real joins) is proved in tests/integration/test_bucket_service_db.py."""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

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
