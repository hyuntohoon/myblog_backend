"""Which titles a new post may take."""
from datetime import date
from unittest.mock import MagicMock

import pytest

from app.services.post_service import DuplicateSlugError, PostService


def _create(title: str, *, slug_taken: bool, title_taken: bool) -> str:
    """The slug the post was created with."""
    posts = MagicMock()
    posts.get_by_slug.return_value = MagicMock() if slug_taken else None
    posts.title_exists.return_value = title_taken
    svc = PostService(posts, MagicMock(), MagicMock())
    svc.create(MagicMock(), title=title, posted_date=date(2026, 12, 27))
    return posts.create.call_args.kwargs["slug"]


def test_a_free_slug_is_used_as_it_is():
    assert _create("Kind of Blue", slug_taken=False, title_taken=False) == "kind-of-blue"
    assert _create("비 오는 날", slug_taken=False, title_taken=False) == "untitled"


@pytest.mark.parametrize("title, base", [("눈 오는 날", "untitled"), ("노래 1", "1")])
def test_a_different_title_with_the_same_slug_gets_its_own(title, base):
    first = _create(title, slug_taken=True, title_taken=False)
    second = _create(title, slug_taken=True, title_taken=False)

    assert first.startswith(f"{base}-")
    assert first != second


def test_the_same_title_is_still_refused():
    with pytest.raises(DuplicateSlugError, match="이미 같은 제목"):
        _create("비 오는 날", slug_taken=True, title_taken=True)
