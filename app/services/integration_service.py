# app/services/integration_service.py
# FEAT-multi-user-accounts Phase 3a/3b — listening/AI integrations.
# user_integrations is the single connect store (V41); Last.fm uses username-only
# (public reads, no OAuth); Spotify (3b-c) stores a KMS-enveloped refresh token in
# `payload`. Mirrors RatingService: holds a UserService so connecting can be a
# member's first-ever authed action (lazy-provision).
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, NamedTuple, Optional

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from myblog_shared_db.lyrics_demand import LyricsDemandStore
from myblog_shared_db.models import (
    LastfmRecentTrack,
    SpotifyMemberNowPlaying,
    User,
    UserIntegration,
)

from app.core import kms_envelope
from app.core.config import settings
from app.services.rating_service import MemberNotFoundError
from app.services.user_service import UserService

logger = logging.getLogger(__name__)

LASTFM_PROVIDER = "lastfm"
SPOTIFY_PROVIDER = "spotify"

# The lyrics discovery origins a Spotify connection feeds (FEAT-lyrics-listening-
# experience Steps 4 and 5). Must stay in step with the worker's
# lyrics_member_demand_service.DISCOVERY_ORIGINS: an origin produced there but missing
# here would keep producing demand after a disconnect — the member would have withdrawn
# their connection while their library, plays and follows still create translation work.
# A change to either list lands in both in the same PR.
SPOTIFY_DISCOVERY_ORIGINS = ("saved", "recent", "follow")

# The public read ignores a now-playing row older than this. Both polls (worker crons
# lastfm_recent_tracks and spotify_member_poll) run every 15 minutes and rewrite the row on
# each pass, so while polling works a row never gets much older than 15; the extra 5 covers
# the worker's own run time (120 s limit) and a late tick. Anything older has missed a poll
# (reauth/error status, an outage, a write that landed after a disconnect), and no song is
# likely to still be playing.
NOW_PLAYING_MAX_AGE = timedelta(minutes=20)

# accounts.spotify.com is the AUTH host (code/token exchange), NOT the Web API
# content host — the rule-#9-blessed exception (same constant as PlaybackService).
_SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"


class PublicNowPlaying(NamedTuple):
    """Source-merged public now-playing pick (see public_now_playing).
    source_username is set ONLY for source='lastfm' — the unverified-username
    provenance the public surface must display."""

    source: str  # 'lastfm' | 'spotify'
    artist: Optional[str]
    track: Optional[str]
    album: Optional[str]
    image_url: Optional[str]
    played_at: Optional[datetime]
    source_username: Optional[str]


class SpotifyConnectNotConfiguredError(Exception):
    """KMS key id or Spotify app creds not provisioned — the route maps this to
    503 fail-closed. Expected until the 3b-a CMK is terraform-applied. Raised
    BEFORE any outbound call so the member's one-time code is not burned, and
    BEFORE any DB write so plaintext is never stored."""


class SpotifyCodeRejectedError(Exception):
    """Spotify 4xx'd the authorization-code exchange (bad/expired/reused code or
    redirect_uri mismatch) — the route maps this to 400."""


class SpotifyProviderError(Exception):
    """Spotify auth endpoint unreachable / 5xx / malformed response — 502."""


class IntegrationService:
    def __init__(self, users: Optional[UserService] = None):
        self._users = users or UserService()

    def list_integrations(
        self, db: Session, member_id: uuid.UUID
    ) -> List[UserIntegration]:
        return list(
            db.scalars(
                select(UserIntegration)
                .where(UserIntegration.user_id == member_id)
                .order_by(UserIntegration.provider)
            )
        )

    def connect_lastfm(
        self,
        db: Session,
        member_id: uuid.UUID,
        claims: Optional[Dict[str, Any]],
        username: str,
    ) -> UserIntegration:
        """Store/replace the member's Last.fm username. Rule-#9 principle: NO
        synchronous Last.fm call here — the worker validates the handle on its first
        poll (a bad handle → status transitions to 'error'), so a user-facing write
        never blocks on an external API. Idempotent on (user_id, provider)."""
        user = self._users.get_or_create(db, member_id, claims)
        username = username.strip()
        row = db.scalar(
            select(UserIntegration).where(
                UserIntegration.user_id == user.id,
                UserIntegration.provider == LASTFM_PROVIDER,
            )
        )
        if row is None:
            row = UserIntegration(
                user_id=user.id,
                provider=LASTFM_PROVIDER,
                username=username,
                status="connected",
            )
            db.add(row)
        else:
            row.username = username
            row.status = "connected"
        db.commit()
        db.refresh(row)
        return row

    # ── Spotify (3b-c): server-side code exchange + KMS token custody ──

    def _spotify_app_creds(self) -> tuple[str, str]:
        """(client_id, client_secret) — env/settings override first (local/test
        determinism), then the myblog/spotify secret (SSM preferred; reuses
        PlaybackService's reader). Either missing ⇒ fail-closed, no exchange."""
        cid = settings.SPOTIFY_CLIENT_ID
        csec = settings.SPOTIFY_CLIENT_SECRET
        if cid and csec:
            return cid, csec
        from app.services.playback_service import PlaybackService

        payload = PlaybackService()._read_spotify_secret()
        return (
            cid or payload.get("client_id", ""),
            csec or payload.get("client_secret", ""),
        )

    def _kms_encrypt(self, plaintext: str) -> str:
        """KMS-encrypt → base64 ciphertext. ANY failure (key not yet applied,
        AccessDenied, network) ⇒ SpotifyConnectNotConfiguredError (503) — never
        store plaintext, never silently skip encryption. The error is logged
        without the plaintext or the ciphertext."""
        try:
            return kms_envelope.kms_encrypt_b64(plaintext)
        except Exception as e:
            logger.error("KMS encrypt for spotify connect failed: %s", type(e).__name__)
            raise SpotifyConnectNotConfiguredError() from None

    def connect_spotify(
        self,
        db: Session,
        member_id: uuid.UUID,
        claims: Optional[Dict[str, Any]],
        code: str,
        client: Optional[httpx.Client] = None,
    ) -> UserIntegration:
        """Exchange the member's authorization code server-side, KMS-encrypt the
        refresh token, upsert the provider='spotify' row. Rule #9: this is a
        member-initiated MUTATION against the Spotify *auth* host (the blessed
        playback-mint exception), never a content call on a read path.

        Fail-closed order: config gates FIRST (503 before any outbound call —
        the one-time code survives a dormant deploy), then the exchange, then
        KMS, and only then the DB write. Tokens are never logged or returned;
        `payload` holds {v, ciphertext (b64 KMS envelope of the refresh token),
        scope, expires_in, obtained_at} — ciphertext only for the token itself.
        """
        if not settings.USER_TOKENS_KMS_KEY_ID:
            raise SpotifyConnectNotConfiguredError()
        client_id, client_secret = self._spotify_app_creds()
        if not client_id or not client_secret:
            raise SpotifyConnectNotConfiguredError()

        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": settings.SPOTIFY_MEMBER_REDIRECT_URI,
        }
        owns_client = client is None
        client = client or httpx.Client(timeout=10)
        try:
            resp = client.post(
                _SPOTIFY_TOKEN_URL, data=data, auth=(client_id, client_secret)
            )
        except httpx.HTTPError as e:
            raise SpotifyProviderError(f"Spotify token endpoint unreachable: {e}")
        finally:
            if owns_client:
                client.close()

        if 400 <= resp.status_code < 500:
            # invalid_grant / redirect_uri mismatch — logged WITHOUT the body
            # (Spotify error bodies are safe, but stay conservative).
            logger.warning(
                "Spotify code exchange rejected: status=%s", resp.status_code
            )
            raise SpotifyCodeRejectedError()
        if resp.status_code != 200:
            logger.warning("Spotify code exchange failed: status=%s", resp.status_code)
            raise SpotifyProviderError("Spotify token exchange failed")
        try:
            body = resp.json()
        except ValueError:
            raise SpotifyProviderError("Spotify token response was not valid JSON")
        refresh_token = body.get("refresh_token")
        if not refresh_token:
            raise SpotifyProviderError("Spotify token response missing refresh_token")

        ciphertext = self._kms_encrypt(refresh_token)
        payload = json.dumps(
            {
                "v": 1,
                "ciphertext": ciphertext,
                "scope": body.get("scope", ""),
                "expires_in": int(body.get("expires_in", 3600)),
                "obtained_at": datetime.now(timezone.utc).isoformat(),
            }
        )

        user = self._users.get_or_create(db, member_id, claims)
        row = db.scalar(
            select(UserIntegration).where(
                UserIntegration.user_id == user.id,
                UserIntegration.provider == SPOTIFY_PROVIDER,
            )
        )
        if row is None:
            row = UserIntegration(
                user_id=user.id,
                provider=SPOTIFY_PROVIDER,
                payload=payload,
                status="connected",
            )
            db.add(row)
        else:
            row.payload = payload
            row.status = "connected"
        db.commit()
        db.refresh(row)
        return row

    def disconnect(self, db: Session, member_id: uuid.UUID, provider: str) -> bool:
        """Remove the member's integration for a provider. Idempotent (returns False
        if there was nothing to disconnect). Scrobble history is left in place (it is
        the member's own data and cascades on account deletion). The now-playing row is
        not history: only the poll clears it and a disconnected member is no longer
        polled, so it goes in the same transaction or it stays on the public profile.

        Disconnecting Spotify also revokes that member's lyrics discovery scopes in
        the SAME transaction as the credential delete (OQ6, resolved 2026-09-09).
        Atomicity is the whole point: between a committed delete and a separate
        revoke there is a window where the member has withdrawn their connection
        while their saved albums and plays still create translation demand. The
        revoke rotates each origin's generation fence, so an observation already
        in flight in a worker tick is rejected rather than resurrecting removed
        demand. Completed global translations are retained — they are shared catalog
        work, not this member's data (OQ6 again).

        A failure inside the revoke therefore rolls the delete back too, and the
        member sees an error instead of a disconnect that silently kept producing.
        """
        row = db.scalar(
            select(UserIntegration).where(
                UserIntegration.user_id == member_id,
                UserIntegration.provider == provider,
            )
        )
        if row is None:
            return False
        db.delete(row)
        if provider == LASTFM_PROVIDER:
            db.execute(
                delete(LastfmRecentTrack).where(
                    LastfmRecentTrack.user_id == member_id,
                    LastfmRecentTrack.is_now_playing.is_(True),
                )
            )
        if provider == SPOTIFY_PROVIDER:
            db.execute(
                delete(SpotifyMemberNowPlaying).where(
                    SpotifyMemberNowPlaying.user_id == member_id
                )
            )
            db.flush()
            store = LyricsDemandStore(db.connection())
            store.revoke_scopes(member_id, list(SPOTIFY_DISCOVERY_ORIGINS))
            # Step 5's second artefact, and the second half of what OQ6 asks for. The
            # revoke above removes the member's demand; this removes the copy of WHOM
            # THEY FOLLOW that Step 5 writes into their site tracking. Without it a
            # disconnected member keeps a row-for-row copy of their Spotify follow graph
            # for ever — they are no longer polled, so the reconciler that used to prune
            # it cannot run either, and their only remedy would be deleting the artists
            # one at a time. Manual edges survive: only the 'spotify_follow' origin goes.
            store.revoke_provider_follows(member_id)
        db.commit()
        return True

    def lastfm_now_playing(
        self, db: Session, member_id: uuid.UUID
    ) -> Optional[LastfmRecentTrack]:
        """The member's current Last.fm now-playing row (worker-written), or None."""
        return db.scalar(
            select(LastfmRecentTrack).where(
                LastfmRecentTrack.user_id == member_id,
                LastfmRecentTrack.is_now_playing.is_(True),
            )
        )

    def public_now_playing(
        self, db: Session, handle: str
    ) -> Optional["PublicNowPlaying"]:
        """Handle-scoped public read of a member's now-playing, merged across
        BOTH worker-written caches (2026-07-14 audit / RFC OQ7): the Last.fm
        now-playing row (present ⇒ playing; the poller delete+inserts it) and
        the Spotify member singleton (V45, is_playing flag). The actively
        playing source wins; when both play, the most recently written wins.
        A row older than NOW_PLAYING_MAX_AGE is ignored.

        Provenance: Last.fm connects are unverified usernames, so a Last.fm
        pick carries `source_username` for the public "via Last.fm @x" label.
        Spotify is OAuth-proven — no username exposed.

        Raises MemberNotFoundError for an unknown handle (route maps to 404);
        a member without integrations and one with nothing playing are both
        plain None — the public profile hides the section either way, and not
        distinguishing them keeps integration status private."""
        user = db.scalar(select(User).where(User.handle == handle.lower()))
        if user is None:
            raise MemberNotFoundError(handle)

        # Both timestamps are server-defaulted and rewritten on every poll.
        oldest = datetime.now(timezone.utc) - NOW_PLAYING_MAX_AGE
        lastfm = self.lastfm_now_playing(db, user.id)
        if lastfm is not None and lastfm.created_at < oldest:
            lastfm = None
        spotify = db.get(SpotifyMemberNowPlaying, user.id)
        spotify_playing = (
            spotify is not None and bool(spotify.is_playing) and spotify.updated_at >= oldest
        )

        if lastfm is None and not spotify_playing:
            return None

        pick = "lastfm" if lastfm is not None else "spotify"
        if lastfm is not None and spotify_playing:
            # Both claim to be playing — trust the most recently written cache.
            pick = "spotify" if spotify.updated_at > lastfm.created_at else "lastfm"  # type: ignore[union-attr]

        if pick == "lastfm":
            assert lastfm is not None
            username = db.scalar(
                select(UserIntegration.username).where(
                    UserIntegration.user_id == user.id,
                    UserIntegration.provider == LASTFM_PROVIDER,
                )
            )
            return PublicNowPlaying(
                source="lastfm",
                artist=lastfm.artist_name,
                track=lastfm.track_name,
                album=lastfm.album_name,
                image_url=lastfm.image_url,
                played_at=lastfm.played_at,
                source_username=username,
            )

        assert spotify is not None
        return PublicNowPlaying(
            source="spotify",
            artist=spotify.artist_name,
            track=spotify.track_name,
            album=spotify.album_name,
            image_url=spotify.image_url,
            played_at=None,
            source_username=None,
        )
