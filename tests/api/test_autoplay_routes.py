"""FEAT-playback-autoplay Step 2: the route contract. The service is DI-overridden."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.api.routes.me import provisioned_member_id
from app.db.session import get_db
from app.di import get_bucket_service, get_user_service
from app.services.bucket_service import (
    BucketNotFoundError,
    BucketTypeError,
    ItemNotFoundError,
)

QUEUE = "11111111-1111-1111-1111-111111111111"
ITEM = "22222222-2222-2222-2222-222222222222"
MEMBER = uuid.UUID("33333333-3333-3333-3333-333333333333")
AUTOPLAY_URL = f"/api/buckets/{QUEUE}/playback-queue/autoplay"


def _row(item_id, reason=None):
    track = SimpleNamespace(
        id="t-" + item_id,
        title="t",
        album_id=None,
        album=None,
        artists=[],
        duration_sec=200,
        spotify_id="sp-" + item_id,
    )
    return SimpleNamespace(
        id=item_id,
        item_type="playback",
        album_id=None,
        track_id=track.id,
        review_target_id=None,
        artist_id=None,
        position=0,
        note=None,
        status="candidate",
        post_id=None,
        rec_reason=None,
        research_selected=False,
        prep_tonight=False,
        track=track,
        album=None,
        artist=None,
        autoplay_reason=reason,
    )


@pytest.fixture
def svc(app):
    mock = MagicMock()
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[get_bucket_service] = lambda: mock
    app.dependency_overrides[provisioned_member_id] = lambda: MEMBER
    yield mock
    app.dependency_overrides.clear()


def test_append_returns_the_queue_and_the_rule_version(client, svc):
    svc.append_autoplay.return_value = ([_row("a"), _row("b", "genre")], 1)

    resp = client.post(AUTOPLAY_URL, json={"anchor_item_id": ITEM})

    assert resp.status_code == 200
    body = resp.json()
    assert [i["autoplay_reason"] for i in body["items"]] == [None, "genre"]
    assert body["items"][1]["spotify_uri"] == "spotify:track:sp-b"
    assert (body["added"], body["autoplay_version"]) == (1, "rules-v1")
    assert svc.append_autoplay.call_args.args[1:] == (MEMBER, QUEUE, ITEM)


def test_append_that_added_nothing_has_no_version(client, svc):
    svc.append_autoplay.return_value = ([_row("a")], 0)

    body = client.post(AUTOPLAY_URL, json={"anchor_item_id": ITEM}).json()

    assert (body["added"], body["autoplay_version"]) == (0, None)


@pytest.mark.parametrize("body", [{}, {"anchor_item_id": "x"}, {"anchor_item_id": ITEM, "n": 1}])
def test_append_rejects_a_malformed_body(client, svc, body):
    assert client.post(AUTOPLAY_URL, json=body).status_code == 422
    svc.append_autoplay.assert_not_called()


def test_remove_passes_the_playing_row_through(client, svc):
    svc.remove_upcoming_autoplay.return_value = [_row("a")]

    resp = client.delete(AUTOPLAY_URL, params={"after_item_id": ITEM})

    assert resp.status_code == 200
    assert [i["id"] for i in resp.json()["items"]] == ["a"]
    assert svc.remove_upcoming_autoplay.call_args.args[1:] == (MEMBER, QUEUE, ITEM)

    client.delete(AUTOPLAY_URL)
    assert svc.remove_upcoming_autoplay.call_args.args[3] is None
    assert client.delete(AUTOPLAY_URL, params={"after_item_id": "x"}).status_code == 422


@pytest.mark.parametrize(
    "error, status",
    [(BucketNotFoundError, 404), (ItemNotFoundError, 404), (BucketTypeError, 400)],
)
def test_errors(client, svc, error, status):
    svc.remove_upcoming_autoplay.side_effect = error("x")
    assert client.delete(AUTOPLAY_URL).status_code == status
    if error is not ItemNotFoundError:
        svc.append_autoplay.side_effect = error("x")
        assert client.post(AUTOPLAY_URL, json={"anchor_item_id": ITEM}).status_code == status


def test_a_malformed_bucket_id_is_404(client, svc):
    url = "/api/buckets/nope/playback-queue/autoplay"
    assert client.post(url, json={"anchor_item_id": ITEM}).status_code == 404
    assert client.delete(url).status_code == 404
    assert not svc.method_calls


def test_replace_forwards_the_autoplay_flag_and_reports_the_version(client, svc):
    svc.replace_playback_queue.return_value = ([_row("a"), _row("b", "same_artist")], [])
    url = f"/api/buckets/{QUEUE}/playback-queue"

    body = client.put(url, json={"track_ids": ["x"], "autoplay": True}).json()

    assert svc.replace_playback_queue.call_args.kwargs["autoplay"] is True
    assert body["autoplay_version"] == "rules-v1"

    svc.replace_playback_queue.return_value = ([_row("a")], [])
    body = client.put(url, json={"track_ids": ["x"]}).json()
    assert svc.replace_playback_queue.call_args.kwargs["autoplay"] is False
    assert body["autoplay_version"] is None


def test_add_item_forwards_the_playing_row(client, svc):
    svc.expand_album_tracks.return_value = []

    resp = client.post(
        f"/api/buckets/{QUEUE}/items",
        json={"item_type": "playback", "source_album_id": ITEM, "after_item_id": ITEM},
    )

    assert resp.status_code == 200
    assert svc.expand_album_tracks.call_args.kwargs["after_item_id"] == ITEM


def _user(choice):
    return SimpleNamespace(
        id=MEMBER,
        email=None,
        handle="h",
        display_name="n",
        avatar_url=None,
        created_at=datetime(2027, 1, 1, tzinfo=timezone.utc),
        autoplay_enabled=choice,
    )


@pytest.mark.parametrize("stored, shown", [(None, True), (True, True), (False, False)])
def test_me_carries_the_members_switch(client, app, stored, shown):
    users = MagicMock()
    users.get_or_create.return_value = _user(stored)
    app.dependency_overrides[get_user_service] = lambda: users
    app.dependency_overrides[get_db] = lambda: MagicMock()

    assert client.get("/api/me").json()["autoplay_enabled"] is shown


def test_patch_me_turns_the_switch_off(client, app):
    users = MagicMock()
    users.update_me.return_value = _user(False)
    app.dependency_overrides[get_user_service] = lambda: users
    app.dependency_overrides[get_db] = lambda: MagicMock()

    resp = client.patch("/api/me", json={"autoplay_enabled": False})

    assert resp.json()["autoplay_enabled"] is False
    assert users.update_me.call_args.kwargs == {"autoplay_enabled": False}
