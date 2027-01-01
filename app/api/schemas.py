# app/api/schemas.py
from pydantic import BaseModel, Field, StringConstraints, model_validator
from typing import Annotated, Optional, List, Literal, Dict, Any
from datetime import date, datetime
from uuid import UUID


# ====== Posts ======

class WritePostRequest(BaseModel):
    model_config = {
        "populate_by_name": True,
        "extra": "ignore",
    }

    title: str = Field(min_length=1)
    body_mdx: Optional[str] = None  # 필수 → 선택 (평점-only 허용)
    description: str = ""
    posted_date: date = Field(default_factory=date.today)
    status: Literal["draft", "published", "archived"] = "published"

    category: Optional[str] = None
    search_index: Optional[bool] = Field(default=None)  # None이면 서비스에서 자동 결정

    # STAB-5 Step 4: review tags (cross-cutting M:N). List of seeded tag *names*;
    # unknown names are rejected (400). Empty list / omitted = no tags.
    tags: List[str] = Field(default_factory=list)

    album_ids: List[str] = Field(default_factory=list)
    artist_ids: List[str] = Field(default_factory=list)

    # FEAT-genre-subgenres: editorial tier-1 sub-genre tags — list of genre *ids*
    # (from the /genres tree palette; unknown ids rejected, 400). The HUMAN layer,
    # distinct from machine album_genres. Empty list / omitted = no tags.
    genre_ids: List[str] = Field(default_factory=list)

    # 평점
    rating: Optional[float] = Field(default=None, ge=0, le=5)

    # 앨범별 명반 여부
    album_classics: Dict[str, bool] = Field(default_factory=dict)
    # 예: {"album-uuid-1": true, "album-uuid-2": false}

    # FEAT-writer-lowfreq-redesign Step 5: writer's BEST NEW MUSIC toggle.
    # When non-null AND exactly one album_ids entry, the service UPDATEs
    # albums.best_new in the same transaction as the post insert/update.
    # Null = "don't touch" (Writer omits the field when no subject is set).
    subject_best_new: Optional[bool] = None

    # 추천 트랙 — FEAT-view-redesign Step 3: set of picked track IDs
    # (no order, no per-row position/note). Album linkage is resolved from
    # `tracks.album_id` server-side; album must be in `album_ids`.
    recommended_track_ids: List[str] = Field(default_factory=list)


class WritePostResponse(BaseModel):
    id: str
    slug: str


class PostListItem(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    slug: str
    title: str
    description: str
    status: str
    posted_date: date
    rating: Optional[float]
    category: Optional[str] = None
    # FEAT-member-dashboard-realdata Step 3: album cover for the /profile draft card
    # (Post.album_cover_url). Lets a draft review render a cover without a second fetch.
    album_cover_url: Optional[str] = None
    # STAB-5 Step 4: review tag names attached to the post (admin list view).
    tags: List[str] = Field(default_factory=list)


class PostListResponse(BaseModel):
    posts: List[PostListItem]


class UpdatePostRequest(BaseModel):
    model_config = {"extra": "ignore"}

    title: Optional[str] = None
    description: Optional[str] = None
    body_mdx: Optional[str] = None
    posted_date: Optional[date] = None
    status: Optional[Literal["draft", "published", "archived"]] = None
    rating: Optional[float] = Field(default=None, ge=0, le=5)

    # BUG-10: editing a draft must be able to change category + linked
    # albums/artists, not just scalar text fields. None on these means "not
    # provided in this request" (no change); to clear, pass an empty list /
    # empty string. exclude_unset on the route side preserves that distinction.
    category: Optional[str] = None
    album_ids: Optional[List[str]] = None
    artist_ids: Optional[List[str]] = None
    # STAB-5 Step 4: review tag names. Empty list = explicit clear; None = "not
    # provided" (no change). exclude_unset on the route preserves the distinction.
    tags: Optional[List[str]] = None
    # FEAT-genre-subgenres: editorial sub-genre tag ids. Empty list = explicit
    # clear; None = "not provided" (no change). exclude_unset preserves the distinction.
    genre_ids: Optional[List[str]] = None
    # Same shape as create — set of track IDs (no position/note).
    # Empty list = explicit clear; None = "not provided" (no change).
    recommended_track_ids: Optional[List[str]] = None
    # FEAT-writer-lowfreq-redesign Step 5: same semantics as on create — null
    # means "no change," non-null triggers the album-level UPDATE.
    subject_best_new: Optional[bool] = None


class PostDetailResponse(BaseModel):
    id: str
    slug: str
    title: str
    description: str
    body_mdx: Optional[str]
    status: str
    posted_date: date
    rating: Optional[float]
    category: Optional[str]
    album_ids: List[str]
    artist_ids: List[str]
    # STAB-5 Step 4: review tag names (seeds the writer's tag picker on edit).
    tags: List[str] = Field(default_factory=list)
    # FEAT-genre-subgenres: editorial sub-genre tag ids (seeds the writer's genre picker on edit).
    genre_ids: List[str] = Field(default_factory=list)
    recommended_track_ids: List[str] = Field(default_factory=list)
    # FEAT-writer-lowfreq-redesign Step 5: joined from the post's subject album
    # so the writer's edit flow can seed the BEST NEW pill on load. Null when
    # the post has zero or many albums (no single subject to read from).
    subject_best_new: Optional[bool] = None


# ====== Review buckets (FEAT-review-bucket-board) ======

class CreateBucketRequest(BaseModel):
    name: str = Field(min_length=1)
    color: Optional[str] = None
    # FEAT-my-buckit-artist (V32): the bucket-level type discriminator. 'general' (default,
    # today's polymorphic membership — every existing caller unchanged) | 'artist' (accepts
    # artist members only). Set once at create; immutable in v1 (see update_bucket guard).
    type: Literal["general", "artist"] = "general"


class UpdateBucketRequest(BaseModel):
    model_config = {"extra": "ignore"}

    # All optional; exclude_unset on the route distinguishes "not provided" from
    # an explicit clear. is_done toggles the single "작성 완료" column.
    name: Optional[str] = None
    color: Optional[str] = None
    position: Optional[int] = None
    is_done: Optional[bool] = None
    # FEAT-album-research-notes: opt-in auto-research scope for this bucket. A PATCH
    # to 'all'/'selected' enqueues note-less in-scope items (fire-and-forget).
    research_mode: Optional[Literal["off", "all", "selected"]] = None
    # FEAT-public-bucket-multiuser Scope A: opt-in public visibility. When true this
    # bucket appears in the public read-only viewer (GET /api/buckets/public). Default
    # false (private); the owner toggles it per bucket. spotify_library is never public.
    is_public: Optional[bool] = None


class SnapshotCaptureRequest(BaseModel):
    """FEAT-pocket-buckit Step 6 (OQ7) — the frozen capture for a snapshot-kind membership.
    The caller (an analysis/period drop) sends the contemporaneous values it is displaying;
    the server APPEND-ONLY INSERTs them into bucket_item_snapshots (never an UPDATE — a
    refresh is a new row). `frozen` is the verbatim payload; the typed header columns drive
    later querying. captured_at + schema_version are server-stamped."""
    kind: str = Field(min_length=1)            # e.g. 'period' | 'signal' | 'trend'
    as_of: datetime                            # the data horizon the snapshot reflects
    frozen: Dict[str, Any]                     # verbatim captured payload (never reinterpreted)
    metric: Optional[str] = None
    range_from: Optional[datetime] = None
    range_to: Optional[datetime] = None
    unit: Optional[str] = None
    total: Optional[float] = None
    unresolved: int = 0
    unclassified: int = 0
    # Typed as UUID so a malformed id is a clean 422 at request validation rather than an
    # uncaught ValueError -> 500 in the snapshot capture.
    source_album_ids: List[UUID] = Field(default_factory=list)


class AddBucketItemRequest(BaseModel):
    # FEAT-pocket-buckit: generalized typed membership — the STEP-2 relax (V30/V31) is live, so
    # non-album writes are now enabled. item_type defaults 'album' so every existing caller is
    # unchanged; each kind carries its own typed target, validated below. album_id is now
    # optional (only album rows carry it).
    item_type: Literal["album", "track", "review", "playback", "snapshot", "artist"] = "album"
    album_id: Optional[str] = None             # required for item_type='album'
    track_id: Optional[str] = None             # required for item_type in {'track','playback'}
    review_target_id: Optional[str] = None     # required for item_type='review'
    note: Optional[str] = None
    snapshot: Optional[SnapshotCaptureRequest] = None  # required for item_type='snapshot'
    # FEAT-my-buckit-artist (V32): item_type='artist' carries EITHER a direct artist_id (add
    # one known artist) OR exactly one source_* (a featuring track / compilation album the
    # server EXPANDS into its credited artists — the source itself is never stored). The
    # validator below enforces the either/or.
    artist_id: Optional[str] = None            # a direct artist add (item_type='artist')
    # source_* triggers a server-side EXPANSION of the named source; the source row itself is
    # never stored. Two expansions share these fields, discriminated by item_type:
    #   item_type='artist'   → the source's credited ARTISTS   (FEAT-my-buckit-artist V32)
    #   item_type='playback' → source_album_id's TRACKS, in album order
    #                          (FEAT-playback-bucket-player — album dropped on the queue)
    source_album_id: Optional[str] = None      # expand this album (artists, or tracks)
    source_track_id: Optional[str] = None      # expand this track's credited artists
    # FEAT-playback-autoplay: a playback add only. The queue row playing now; the added
    # songs go before the first autoplay row after it. Omitted = the head of the queue.
    after_item_id: Optional[UUID] = None

    @model_validator(mode="after")
    def _require_typed_target(self) -> "AddBucketItemRequest":
        # Reject a write that names a kind but omits its typed target up front (422) rather
        # than leaking a downstream IntegrityError / NOT-NULL violation.
        if self.item_type == "playback":
            # FEAT-playback-bucket-player: a queue write is EITHER one track (track_id) OR an
            # album to expand into its tracks (source_album_id) — exactly one, mirroring the
            # artist either/or below. source_track_id is not a playback source: a track needs
            # no expansion, it is already the unit the queue holds.
            if self.source_track_id:
                raise ValueError(
                    "playback item does not accept source_track_id; use track_id"
                )
            provided = [v for v in (self.track_id, self.source_album_id) if v]
            if len(provided) != 1:
                raise ValueError(
                    "playback item requires exactly one of track_id / source_album_id"
                )
            return self
        if self.item_type == "artist":
            # Exactly one of {artist_id, source_album_id, source_track_id}. A direct add names
            # the artist; a source_* triggers server-side expansion (mutually exclusive).
            provided = [
                v for v in (self.artist_id, self.source_album_id, self.source_track_id) if v
            ]
            if len(provided) != 1:
                raise ValueError(
                    "artist item requires exactly one of artist_id / source_album_id / "
                    "source_track_id"
                )
            return self
        # 'artist' and 'playback' returned above (each has its own either/or rule).
        required = {
            "album": self.album_id,
            "track": self.track_id,
            "review": self.review_target_id,
            "snapshot": self.snapshot,
        }[self.item_type]
        if not required:
            raise ValueError(f"{self.item_type} item requires its typed target")
        return self


class UpdateBucketItemRequest(BaseModel):
    model_config = {"extra": "ignore"}

    note: Optional[str] = None
    status: Optional[Literal["candidate", "drafting", "published"]] = None
    post_id: Optional[str] = None
    # FEAT-album-research-notes: per-item checkbox, meaningful only while the parent
    # bucket's research_mode='selected'. Checking it (in 'selected' mode) enqueues.
    research_selected: Optional[bool] = None
    # FEAT-editor-buckit Stage 1: the "오늘 밤 키우기" gate. When true, the nightly $0
    # memo→skeleton job is cleared to process this item's `note` memo. Write-only here;
    # no enqueue/side-effect (the offline job reads it, the API just stores it).
    prep_tonight: Optional[bool] = None


class NightlyGrowRequest(BaseModel):
    """FIX-nightly-draft-identity: the nightly draft agent's grow-once call.

    After delivering a draft the 03:00 job marks the source memo processed. It
    cannot use the generic item PATCH (member-scoped; the agent owns no buckets →
    404 by design), so this request names only the album and the created draft.
    The server derives WHOSE items to touch from OWNER_SUB — never from this
    body — so the agent identity cannot become an impersonation primitive.
    """
    model_config = {"extra": "ignore"}

    album_id: UUID
    post_id: UUID


class NightlyGrowResponse(BaseModel):
    # Number of bucket items stamped + unchecked. 0 on a repeat call (idempotent).
    grown: int


class ReorderBucket(BaseModel):
    id: str
    item_ids: List[str] = Field(default_factory=list)


class ReorderRequest(BaseModel):
    buckets: List[ReorderBucket] = Field(default_factory=list)
    # FEAT-playback-autoplay: the row the member moved. Moving an autoplay row makes it
    # their own; without this the server infers it from the new order.
    moved_item_id: Optional[UUID] = None


class AlbumBrief(BaseModel):
    id: str
    title: str
    cover_url: Optional[str] = None
    release_date: Optional[date] = None
    popularity: Optional[int] = None
    artist_names: List[str] = Field(default_factory=list)
    # FEAT-bucket-organize Step 2: high-confidence tier-0 genre labels (album_genres
    # join), ordered by the genre's display position so element [0] is the album's
    # primary genre (the single "home" for the crate's group-by-genre, OQ5); the full
    # list drives the genre filter. HIGH-confidence only (OQ4) — empty when the album
    # has no high-confidence rows. Additive + front-graceful.
    genres: List[str] = Field(default_factory=list)


class TrackBrief(BaseModel):
    """FEAT-pocket-buckit Step 6: minimal track display for a track/playback membership row,
    so the front can render the track without a second resolve. ARCH-global-playback-experience
    Step 3: a playback-kind row has no `.album` on the membership itself, so the front has
    nothing to resolve a cover from — `cover_url` is resolved server-side off the track's own
    `album_id` instead."""
    id: str
    title: str
    album_id: Optional[str] = None
    cover_url: Optional[str] = None
    artist_names: List[str] = Field(default_factory=list)
    duration_sec: Optional[int] = None


class ArtistBrief(BaseModel):
    """FEAT-my-buckit-artist (V32): minimal artist display for an artist-kind membership row
    (Artist Buckit member) and for the expansion added/skipped lists. Member click-through
    targets the existing /artist/[id] page (no new detail modal)."""
    id: str
    name: str
    photo_url: Optional[str] = None


class BucketItemExpansion(BaseModel):
    """FEAT-my-buckit-artist (V32): the result of a source_* artist add — a featuring track /
    compilation album expanded into its credited artists (Various Artists excluded). Present
    ONLY on the add response for a source_* artist add; the source row itself is never stored.
    `added` = artists newly inserted this call; `skipped` = credited artists already present
    in the bucket (dedup), so the front can toast "N 담음 · M 중복 건너뜀"."""
    added: List[ArtistBrief] = Field(default_factory=list)
    skipped: List[ArtistBrief] = Field(default_factory=list)


class ArtistExpansionResponse(BaseModel):
    """FEAT-my-buckit-artist (V32): the add-item response for a source_* artist expansion (a
    featuring track / compilation album expanded into its credited artists). This is a DISTINCT
    shape from BucketItemResponse — there is no single membership row to echo, only the
    added/skipped lists — so BucketItemResponse stays strict (id/position/status required) and
    POST /items returns a Union of the two. The front discriminates on the presence of
    `expansion` (only this shape carries it)."""
    item_type: Literal["artist"] = "artist"
    expansion: BucketItemExpansion


class TrackExpansion(BaseModel):
    """FEAT-playback-bucket-player: the tracks an album drop appended to the Playback Bucket.

    No `skipped` list, unlike BucketItemExpansion: the queue allows duplicates by design
    (FEAT-pocket-buckit D8 — no partial unique on item_type='playback'), so every track of the
    album is appended and nothing is dropped. `added` is in the order the rows were appended
    (album order), so the front can render the new queue tail without a re-read."""
    added: List[TrackBrief] = Field(default_factory=list)


class TrackExpansionResponse(BaseModel):
    """FEAT-playback-bucket-player: the add-item response for an album dropped on the Playback
    Bucket. Like ArtistExpansionResponse this is a DISTINCT shape from BucketItemResponse (there
    is no single membership row to echo), so POST /items returns a Union of the three and the
    front discriminates on the presence of `expansion` (+ item_type to tell the two apart)."""
    item_type: Literal["playback"] = "playback"
    expansion: TrackExpansion


class BucketItemResponse(BaseModel):
    id: str
    # FEAT-pocket-buckit Step 3: typed membership discriminator (defaults 'album'). The
    # serializer is now non-album-TOLERANT — album_id/album are Optional and null on a
    # non-album row (track/review/playback/snapshot). This read-side change ships and is
    # prod-verified BEFORE the STEP-2 relax that lets such rows exist, so the first
    # non-album row can never 500 GET /api/buckets (the carried serializer-before-relax
    # gate). track_id/review_target_id echo the typed FK when set.
    item_type: str = "album"
    album_id: Optional[str] = None
    track_id: Optional[str] = None
    review_target_id: Optional[str] = None
    # FEAT-my-buckit-artist (V32): the artist FK for an artist-kind row (else null).
    artist_id: Optional[str] = None
    position: int
    note: Optional[str] = None
    status: str
    post_id: Optional[str] = None
    rec_reason: Optional[str] = None
    # Advisory badge: album already has a published review (in post_albums).
    already_reviewed: bool = False
    # FEAT-album-research-notes: per-item auto-research checkbox (see UpdateBucketItemRequest).
    research_selected: bool = False
    # FEAT-album-research-notes: latest research-note status for this album
    # ('queued'|'running'|'done'|'failed'), or null when never researched. Lets the
    # cover badge render the done/in-progress dot on first paint without a per-cover
    # GET (the note GET stays the on-open / live-poll source of truth).
    research_status: Optional[str] = None
    # FEAT-editor-buckit Stage 1: "오늘 밤 키우기" gate (see UpdateBucketItemRequest).
    prep_tonight: bool = False
    # Optional (FEAT-pocket-buckit Step 3): present on album rows, null on non-album rows.
    album: Optional[AlbumBrief] = None
    # Optional (FEAT-pocket-buckit Step 6): present on track/playback rows, null otherwise.
    track: Optional[TrackBrief] = None
    # FEAT-my-buckit-artist (V32): present on artist rows, null otherwise. (A source_* artist
    # EXPANSION returns the separate ArtistExpansionResponse, not this model.)
    artist: Optional[ArtistBrief] = None
    # ARCH-playback-queue-atomic-replace Step 1: `spotify:track:<tracks.spotify_id>` on a
    # playback row (null on every other kind), so the player plays the row without a
    # per-track GET /api/playback/resolve. tracks.spotify_id is NOT NULL UNIQUE.
    spotify_uri: Optional[str] = None
    # FEAT-playback-autoplay: why autoplay added a playback row; null on a row the
    # member added (or moved).
    autoplay_reason: Optional[str] = None


# ARCH-playback-queue-atomic-replace Step 1 (OQ3): the largest replace one request may carry.
# A ▶ sends one album; an Undo replays the queue it displaced, which can be longer. 200 bounds
# the transaction and the insert count without clipping any album in the catalog.
PLAYBACK_QUEUE_REPLACE_MAX_TRACKS = 200

PlaybackTrackRef = Annotated[str, StringConstraints(min_length=1, max_length=64)]


class ReplacePlaybackQueueRequest(BaseModel):
    """PUT /api/buckets/{id}/playback-queue body: EXACTLY ONE of ``album_id`` (the album's
    tracks, in album order — a ▶ on an album) or ``track_ids`` (these tracks, in this order —
    a ▶ on a track, or an Undo replaying ``displaced_track_ids``). A track id is our UUID or a
    Spotify track id, resolved the same way as POST /items."""
    model_config = {"extra": "forbid"}

    album_id: Optional[UUID] = None
    track_ids: Optional[List[PlaybackTrackRef]] = Field(
        default=None, min_length=1, max_length=PLAYBACK_QUEUE_REPLACE_MAX_TRACKS
    )
    # FEAT-playback-autoplay: also queue songs picked from the catalogue after these.
    # The client sends it only while shuffle and repeat are off.
    autoplay: bool = False

    @model_validator(mode="after")
    def _exactly_one_source(self) -> "ReplacePlaybackQueueRequest":
        if (self.album_id is None) == (self.track_ids is None):
            raise ValueError("requires exactly one of album_id / track_ids")
        return self


class ReplacePlaybackQueueResponse(BaseModel):
    """The queue after the replace, and what it displaced.

    ``items`` are the new playback rows in queue order, each carrying ``spotify_uri``.
    ``displaced_track_ids`` are the replaced rows' track ids in their old order — send them
    back as ``track_ids`` to undo — replayable only when it holds 1..200 ids, so a client offers
    no Undo when it is empty or longer than the request cap. Both empty ⇒ nothing to queue (an
    album with no synced tracks) and the queue was left untouched."""
    items: List[BucketItemResponse] = Field(default_factory=list)
    displaced_track_ids: List[str] = Field(default_factory=list)
    # The picking rule's version when ``items`` holds autoplay rows, else null.
    autoplay_version: Optional[str] = None


class AutoplayAppendRequest(BaseModel):
    """POST /api/buckets/{id}/playback-queue/autoplay body: the queue row playing now."""
    model_config = {"extra": "forbid"}

    anchor_item_id: UUID


class PlaybackQueueAutoplayResponse(BaseModel):
    """The whole queue after an autoplay request, in order. ``added`` is the number of
    rows this request appended; ``autoplay_version`` is set when it appended any."""
    items: List[BucketItemResponse] = Field(default_factory=list)
    added: int = 0
    autoplay_version: Optional[str] = None


class BucketResponse(BaseModel):
    id: str
    name: str
    position: int
    color: Optional[str] = None
    is_done: bool
    # FEAT-spotify-library-sync: 'review' (normal kanban column) or 'spotify_library'
    # (the single bucket mirroring the owner's Spotify saved-albums Library). Lets the
    # FRONT identify/filter the special bucket out of the normal tree.
    kind: str = "review"
    # FEAT-my-buckit-artist (V32): bucket-level type discriminator — 'general' (today's
    # polymorphic membership) | 'artist' (artist members only). Orthogonal to `kind`
    # (role/system). Every existing & system bucket is 'general'. The front renders the
    # General/Artist segmented control + type-filter chips off this.
    type: str = "general"
    # FEAT-album-research-notes: auto-research scope for this bucket
    # ('off' | 'all' | 'selected'). The front renders the off/전체/선택 control.
    research_mode: str = "off"
    # FEAT-public-bucket-multiuser Scope A: whether this bucket is published to the
    # public read-only viewer. Owner-only view (GET /api/buckets is now Cognito-gated).
    is_public: bool = False
    items: List[BucketItemResponse] = Field(default_factory=list)
    # FEAT-member-dashboard Step 5: nested tree. A bucket's descendants are
    # inlined here (recursive). The top-level BucketsResponse.buckets list holds
    # only roots (parent_id IS NULL); every level is ordered (position, created_at).
    # No parent_id field — the tree is explicit via this children nesting.
    children: List["BucketResponse"] = Field(default_factory=list)


# Resolve the forward reference in the recursive `children` annotation.
BucketResponse.model_rebuild()


class BucketsResponse(BaseModel):
    buckets: List[BucketResponse] = Field(default_factory=list)


# ── Public bucket viewer (FEAT-public-bucket-multiuser Scope A) ──────────────────
# A deliberately WHITELISTED projection served unauthenticated at
# GET /api/buckets/public. It exposes ONLY album-shelf information for is_public=true,
# kind='review' buckets. It intentionally OMITS every private field — bucket items'
# `note` / `rec_reason` / `status` / `post_id` / `research_*`, and the bucket's
# `is_done` / `kind` / `research_mode` / nesting. Never widen this without review.

class PublicAlbumBrief(BaseModel):
    id: str
    title: str
    cover_url: Optional[str] = None
    release_date: Optional[date] = None
    artist_names: List[str] = Field(default_factory=list)
    genres: List[str] = Field(default_factory=list)


class PublicBucketItem(BaseModel):
    album_id: str
    position: int
    # Public-safe: the album already has a published (public) review on this site.
    already_reviewed: bool = False
    album: PublicAlbumBrief


class PublicBucketOwner(BaseModel):
    # Public attribution for a published bucket (FEAT-multi-user-accounts P2:
    # any member can publish a bucket, so the viewer must say whose shelf it is).
    # handle/display_name only — both already public via /api/members.
    handle: str
    display_name: Optional[str] = None


class PublicBucket(BaseModel):
    id: str
    name: str
    position: int
    color: Optional[str] = None
    owner: PublicBucketOwner
    items: List[PublicBucketItem] = Field(default_factory=list)


class PublicBucketsResponse(BaseModel):
    buckets: List[PublicBucket] = Field(default_factory=list)


# ====== Album research notes (FEAT-album-research-notes) ======

class ResearchTriggerRequest(BaseModel):
    model_config = {"extra": "ignore"}

    # No mode = first-time manual trigger (no-op if a row already exists).
    # 'restart' = full redo (clears the note); 'refine' = incremental update that
    # keeps the existing note and applies `instruction` (valid on a done row only).
    mode: Optional[Literal["restart", "refine"]] = None
    instruction: Optional[str] = None


class AlbumResearchResponse(BaseModel):
    album_id: str
    prompt_version: str
    status: str  # queued | running | done | failed
    model: Optional[str] = None
    result_md: Optional[str] = None
    tokens_in: Optional[int] = None
    tokens_out: Optional[int] = None
    search_count: Optional[int] = None
    error: Optional[str] = None
    refine_count: int = 0
    last_instruction: Optional[str] = None
    requested_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class ResearchStatusMapResponse(BaseModel):
    """Batched album_id -> research status, for the cover dots. One query for a
    whole board instead of one GET per cover (the per-cover fan-out throttled the
    Lambda → 503s). Albums with no note are simply absent from the map."""
    statuses: Dict[str, str]


class MoveBucketRequest(BaseModel):
    # FEAT-member-dashboard Step 5: reparent + reposition a bucket.
    # parent_id null => move to root. position is the target slot among the new
    # parent's children (siblings renumbered 0..n contiguous after the move).
    parent_id: Optional[str] = None
    position: int


# ====== Spotify Library sync (FEAT-spotify-library-sync) ======
# The single kind='spotify_library' bucket mirrors the owner's Spotify saved-albums
# Library. POST .../sync only ENQUEUES an async job (rule #9 — never calls Spotify);
# the worker does the reads/diffs/writes. GET .../state reads the worker-written
# spotify_library_albums table for the /profile board badges + banners.

class SpotifyLibrarySyncResponse(BaseModel):
    # "queued" = a sync job was enqueued; "in_flight" = a requested sync has not
    # finished yet, so this call joined it (no new job); "debounced" = a sync
    # finished within the server-side window (~30s) so this call was a no-op.
    status: str


class SpotifyLibraryAlbumState(BaseModel):
    album_id: str
    spotify_id: str
    # source: "myblog_added" | "preexisting" (first-touch stamp by the worker).
    source: str
    # state: "pending" | "synced" | "failed" | "needs_attention".
    state: str
    # Bucket intent vs last-observed Spotify Library membership.
    in_bucket: bool
    in_spotify: bool
    last_error: Optional[str] = None
    # When the album was saved to the Spotify Library (Spotify `added_at`); null
    # until a sync observes it saved. Drives the newest-saved order.
    spotify_added_at: Optional[datetime] = None


class SpotifyLibraryStateResponse(BaseModel):
    # Null when the special bucket doesn't exist yet (no sync ever run).
    bucket_id: Optional[str] = None
    # max(spotify_library_albums.last_synced_at) — the UI polls this after a manual
    # sync until it advances, then refetches (mirrors recently-listened's poll).
    last_synced_at: Optional[datetime] = None
    # From get_spotify_connection_status(): the worker's last refresh hit invalid_grant.
    needs_reauth: bool = False
    # Read-only mirror of the worker write gate (SPOTIFY_LIBRARY_WRITES_ENABLED), for
    # the "검토 모드" banner. False = plan-only; the worker issues no real Spotify writes.
    writes_enabled: bool = False
    # FEAT-spotify-library-autosync — the sync run row (V61). The board polls until
    # sync_finished_at passes the request it made; sync_in_flight is the server's
    # own verdict (requested, not finished, not stale).
    sync_requested_at: Optional[datetime] = None
    sync_finished_at: Optional[datetime] = None
    sync_in_flight: bool = False
    albums: List[SpotifyLibraryAlbumState] = Field(default_factory=list)


# ====== Playback token (FEAT-pocket-buckit Step 3, D3 / OQ8) ======
# GET /api/playback/spotify-token async-mints a short-lived Spotify Web Playback SDK
# access token from the owner's per-listener `streaming`-scope refresh token (rule #9:
# the play path is client-side; the server only mints/refreshes a token, never proxies a
# Spotify content call). Dormant until the Step-5 `streaming` OAuth consent provisions the
# refresh token — until then the route is a real Cognito-JWT route that returns 503.

class SpotifyStreamingTokenResponse(BaseModel):
    # The short-lived Web Playback SDK access token + its lifetime (Spotify returns ~3600s).
    # The front re-mints before expiry; the token itself is never persisted server-side.
    access_token: str
    expires_in: int
    token_type: str = "Bearer"


class PlaybackResolveResponse(BaseModel):
    # A Spotify URI resolved from a catalog DB id via the stored spotify_id (FEAT-spotify-
    # streaming-playback Step 2). spotify:track:<id> is played as a uris[] entry;
    # spotify:album:<id> as a context_uri (full-album context).
    uri: str


# --- FEAT-youtube-playback-provider Step A3: mapping writes ---

class YouTubeMappingRequest(BaseModel):
    # A YouTube videoId: 11 chars of the URL-safe base64 alphabet. Constrained
    # here so a malformed value is a 422 at the boundary rather than a wasted
    # videos.list call — and so nothing shaped like a path or a URL reaches the
    # client's `id=` parameter.
    video_id: str = Field(..., pattern=r"^[A-Za-z0-9_-]{11}$")


class YouTubeMappingResponse(BaseModel):
    track_id: str
    provider: str
    video_id: str
    duration_sec: Optional[int] = None
    verified_at: datetime


# ====== Member library (FEAT-member-dashboard Step 2, D18) ======
# Two sources: 들을 것 (to-listen queue, a real table) and 평론한 앨범 (reviewed,
# a derived view over published posts). 최근 들은 앨범 is Step 3.

class AddToListenRequest(BaseModel):
    album_id: str = Field(min_length=1)
    note: Optional[str] = None


class ToListenReorderRequest(BaseModel):
    # Top→bottom item order for the single queue (same idempotent mechanism as
    # /api/buckets/reorder; one list since to-listen has no columns).
    item_ids: List[str] = Field(default_factory=list)


class ToListenItemResponse(BaseModel):
    id: str
    album_id: str
    position: int
    note: Optional[str] = None
    added_at: datetime
    album: AlbumBrief


class ToListenResponse(BaseModel):
    items: List[ToListenItemResponse] = Field(default_factory=list)


class ReviewedAlbumResponse(BaseModel):
    # Card unit = album (D20); review_ids are the album's published posts (M:N).
    album_id: str
    review_ids: List[str] = Field(default_factory=list)
    album: AlbumBrief


class ReviewedResponse(BaseModel):
    items: List[ReviewedAlbumResponse] = Field(default_factory=list)


# ====== Member listening (FEAT-member-dashboard Step 3, D25/D26/D5) ======
# 최근 들은 앨범 + now-playing, read from a worker/EventBridge-fed Spotify cache
# (spotify_recent_albums / spotify_now_playing). No synchronous Spotify call from
# these endpoints (hard rule #9).

class RecentlyListenedItem(BaseModel):
    album_id: str
    last_played_at: datetime
    album: AlbumBrief


class RecentlyListenedResponse(BaseModel):
    items: List[RecentlyListenedItem] = Field(default_factory=list)
    # When the worker last wrote this cache (max synced_at), or None when empty.
    # The /profile UI polls this after a manual refresh until it advances (D31),
    # instead of guessing with a fixed delay.
    last_synced_at: Optional[datetime] = None


class NowPlayingResponse(BaseModel):
    is_playing: bool = False
    track: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None
    album_id: Optional[str] = None
    # Catalog cover for the playing album (Album.cover_url via the album_id FK),
    # so the now-playing UI can show real art instead of a letter tile. None when
    # the album isn't in our catalog or nothing is playing.
    album_cover_url: Optional[str] = None
    # progress_ms/duration_ms intentionally omitted (D28): now-playing is an
    # intentionally-public single-admin vanity read, so we don't expose
    # fine-grained real-time position; a <=1h-stale snapshot also can't advance
    # a progress bar, so it'd only ever render a misleading frozen one.
    updated_at: Optional[datetime] = None


class SpotifyConnectionResponse(BaseModel):
    # Status for the /profile → 연동 tab. Reflects token *validity*, not mere presence
    # (D30): connected = a refresh token is stored; needs_reauth = the worker's last
    # refresh hit invalid_grant (token revoked/expired → "재인증 필요");
    # last_successful_refresh_at = when the token last worked. (in-app OAuth still
    # deferred per D27; token is bootstrapped out-of-band.)
    connected: bool = False
    needs_reauth: bool = False
    last_successful_refresh_at: Optional[datetime] = None


class RefreshRecentResponse(BaseModel):
    status: str  # "queued"


# ====== Member listening — durable data (FEAT-member-dashboard-realdata) ======
# Goal 5 keeps these distinct from the cache above:
#   - 최근 재생 트랙  → spotify_recent_tracks (rolling track-level CACHE, D-B). Its
#     head doubles as the "최근 재생" (latest-played) now-playing fallback (D-C).
#   - 들은 앨범(누적) → aggregate of spotify_play_events (append-only log), NOT a
#     table (D-A): per-album play_count + first/last play, the durable archive.

class RecentTrackItem(BaseModel):
    spotify_track_id: str
    track_name: str
    artist_name: Optional[str] = None
    album_name: Optional[str] = None
    # Resolved catalog album id + brief when the track's album is in our catalog;
    # null/None for tracks whose album we don't have (still shown, denormalized).
    album_id: Optional[str] = None
    album: Optional[AlbumBrief] = None
    played_at: datetime


class RecentTracksResponse(BaseModel):
    items: List[RecentTrackItem] = Field(default_factory=list)
    # When the worker last wrote the recent-tracks cache (max synced_at), or None.
    last_synced_at: Optional[datetime] = None


class ListenedAlbumItem(BaseModel):
    album_id: str
    play_count: int
    first_played_at: datetime
    last_played_at: datetime
    album: AlbumBrief


class ListenedAlbumsResponse(BaseModel):
    items: List[ListenedAlbumItem] = Field(default_factory=list)
    # Total distinct listened albums (for pagination / a "N albums" stat).
    total: int = 0


# ====== 분석 버킷: saved tracks + genre/artist distribution (FEAT-genre-artist-distribution) ======
# One shared DistributionResponse shape for BOTH sources (좋아요 / 재생) so the front
# chart component is source-agnostic. items is a clean partition:
#   sum(item.count) + unclassified_count == total.

class SavedTrackItem(BaseModel):
    spotify_track_id: str
    # Resolved catalog TRACK id, mirroring album_id below. None for saved tracks
    # whose track we don't have (still shown, denormalized). Load-bearing for the
    # 오늘의 곡 좋아요 tab: daily_picks.track_id is NOT NULL, so a row without this
    # cannot be posted or queued (FEAT-todays-pick-liked-tab).
    track_id: Optional[str] = None
    track_name: str
    artist_name: Optional[str] = None
    # RFC-ui-surface-unification Step 4: primary catalog-artist id for the
    # resolved album — lights the LikedBoard artist link. None when the track's
    # album isn't in the catalog (artist_name stays the denormalized string).
    artist_id: Optional[str] = None
    album_name: Optional[str] = None
    album_sid: Optional[str] = None
    # Resolved catalog album id + brief when the track's album is in our catalog;
    # None for saved tracks whose album we don't have (still shown, denormalized).
    album_id: Optional[str] = None
    album: Optional[AlbumBrief] = None
    added_at: datetime
    # FEAT-liked-tracks-workbench Step 4: track length (ms) from /me/tracks.
    # None for rows synced before the worker started writing it (backfills on
    # the next weekly mode=full sync).
    duration_ms: Optional[int] = None


class SavedTracksResponse(BaseModel):
    items: List[SavedTrackItem] = Field(default_factory=list)
    total: int = 0
    last_synced_at: Optional[datetime] = None


class DistItem(BaseModel):
    label: str
    count: int


class UnclassifiedBreakdown(BaseModel):
    # Genre charts only (artist charts leave it null). uncatalogued = album not in our
    # catalog (album_id NULL); ungenred = catalog-present but no album_genres (needs
    # the iTunes backfill). These sum to the genre chart's unclassified_count.
    uncatalogued: int = 0
    ungenred: int = 0


class DistributionResponse(BaseModel):
    items: List[DistItem] = Field(default_factory=list)
    # 미분류: items with no resolved genre / no artist. Shown on the chart as a chip,
    # with "전체 N곡 중" as the stated denominator (total).
    unclassified_count: int = 0
    total: int = 0
    # Genre charts carry the uncatalogued/ungenred breakdown; artist charts null.
    unclassified_breakdown: Optional[UnclassifiedBreakdown] = None
    last_synced_at: Optional[datetime] = None


# ====== 분석 버킷: lifetime stream history (FEAT-listening-history-import) ======
# Ungated count/time top-N over spotify_stream_history (the GDPR Extended Streaming
# History import). Coverage-INDEPENDENT: aggregates the denormalized track/artist text
# + the stable spotify_track_uri, no catalog FK — so it ships regardless of the album
# resolution rate (the album/era/genre panels are the gated ones). `value` carries
# plays when unit="count" and ms_played when unit="ms" (the front Count↔Time toggle);
# `unit` names the axis so one chart component renders both.

class StreamRankItem(BaseModel):
    label: str                                  # track name (top-tracks) | artist name (top-artists)
    artist: Optional[str] = None                # the track's (album) artist — top-tracks only
    spotify_track_uri: Optional[str] = None     # drill-down handle — top-tracks only
    value: int                                  # plays (unit="count") or ms_played (unit="ms")


class StreamRankResponse(BaseModel):
    items: List[StreamRankItem] = Field(default_factory=list)
    unit: str = "count"                         # "count" | "ms" — the Count↔Time axis
    # 미분류 weight (plays or ms) for the coverage-GATED genre/era panels: streams whose
    # album is uncatalogued OR has no genre / no release_date. 0 for the ungated
    # track/artist rankings (Step 4). Shown as the chart's 미분류 bar.
    unclassified: int = 0
    # Honesty captions (mirrors #194): the population denominator + the import horizon.
    total_streams: int = 0                      # music streams in scope (≥30s, not skipped, not podcast)
    total_ms: int = 0                           # total listening time (ms) in the same scope
    as_of: Optional[datetime] = None            # max import ts — the lifetime/live boundary + staleness horizon
    # FEAT-listening-live-merge: plays folded in from the live recently-played tail
    # (event after as_of). >0 ⇒ the time figure includes an ESTIMATE (poller has no ms).
    live_streams: int = 0


# ── Step 5 (GATED on the Step-3 coverage rate): album / era / genre / retrospective ──
# All need the catalog FK (+ Album.release_date for era). Gate PASSED at 99.7% album /
# 99.96% release_date (Step 3), so these ship; the `unresolved`/`unclassified` weights
# carry the residual 미분류 for the honesty caption.

class StreamAlbumRankItem(BaseModel):
    album: AlbumBrief
    value: int                                  # plays (unit="count") or ms_played (unit="ms")


class StreamAlbumRankResponse(BaseModel):
    items: List[StreamAlbumRankItem] = Field(default_factory=list)
    unit: str = "count"                         # "count" | "ms"
    unresolved: int = 0                         # in-scope streams (weight) with no catalog album — the gate caption
    total_streams: int = 0
    total_ms: int = 0
    as_of: Optional[datetime] = None
    live_streams: int = 0                        # plays from the live tail (estimated time) — FEAT-listening-live-merge


class RetroYearStat(BaseModel):
    year: int                                   # KST calendar year (ts AT TIME ZONE 'Asia/Seoul')
    plays: int
    ms_played: int


class OnThisDayItem(BaseModel):
    year: int                                   # the KST year this stream fell on today's month/day
    track_name: Optional[str] = None
    artist_name: Optional[str] = None
    album_id: Optional[str] = None
    album: Optional[AlbumBrief] = None          # populated when the track's album is catalogued
    plays: int
    ms_played: int


class RetrospectiveResponse(BaseModel):
    per_year: List[RetroYearStat] = Field(default_factory=list)
    # "on this day" across past years (today's month+day in KST, server now()).
    on_this_day: List[OnThisDayItem] = Field(default_factory=list)
    today_kst: str                              # "MM-DD" the server bucketed on (front caption)
    as_of: Optional[datetime] = None
    live_streams: int = 0                        # plays from the live tail (estimated time) — FEAT-listening-live-merge


# ── FEAT-analysis-explore: item drill-down + listening clock ────────────────────────
# Re-aggregations of the same lifetime+live union under an optional [from, to) range
# (raw timestamps; the front maps presets → from/to). The drill-down keys one entity
# (artist | catalog album | track); the clock is a KST hour×weekday matrix. Honesty
# fields (as_of, live_streams) carry through — count exact, live-tail time estimated.

class StreamItemDetailResponse(BaseModel):
    type: str                                   # "artist" | "album" | "track" (echo)
    id: str                                     # the entity key (artist_name | album_id | track uri) — echo
    label: str                                  # display name (artist name / album title / track name)
    artist: Optional[str] = None                # the entity's artist line (album/track); null for an artist entity
    unit: str = "count"                         # "count" | "ms" — names the top_tracks/top_albums `value` axis
    count: int = 0                              # plays in range
    time_ms: int = 0                            # listening time (ms) in range
    first_listen: Optional[datetime] = None     # earliest event_ts in range (null when no plays)
    last_listen: Optional[datetime] = None      # latest event_ts in range
    per_year: List[RetroYearStat] = Field(default_factory=list)   # KST per-year mini-history
    # An artist entity also carries its own top tracks/albums (same shape as the panels);
    # album/track entities leave these empty.
    top_tracks: List[StreamRankItem] = Field(default_factory=list)
    top_albums: List[StreamAlbumRankItem] = Field(default_factory=list)
    as_of: Optional[datetime] = None            # global import horizon (staleness marker)
    live_streams: int = 0                        # this entity's live-tail plays (>0 ⇒ time is an estimate)


class StreamClockCell(BaseModel):
    weekday: int                                # Postgres extract(dow): 0=Sun … 6=Sat (Asia/Seoul)
    hour: int                                   # 0..23 (Asia/Seoul)
    plays: int
    ms_played: int


class StreamClockResponse(BaseModel):
    # Only the non-empty cells (≤168); the front fills the 7×24 grid with zeros.
    cells: List[StreamClockCell] = Field(default_factory=list)
    unit: str = "count"                         # "count" | "ms" — which weight the front colours by
    total_streams: int = 0
    total_ms: int = 0
    as_of: Optional[datetime] = None
    live_streams: int = 0


class ClassifyResponse(BaseModel):
    # 분류하기: catalog-absent unclassified albums enqueued for catalog sync (→ S1
    # genres). Catalog-present-but-ungenred tracks can't be fixed via SQS (they need
    # the iTunes backfill), surfaced as skipped_needs_backfill rather than enqueued.
    enqueued: int = 0
    skipped_needs_backfill: int = 0
    status: str = "queued"


class FillGenresResponse(BaseModel):
    # 장르 채우기: enqueue an on-demand genre-backfill run (the local poller runs the
    # existing S1→S2→S3 pipeline). "already_pending" when a request is already waiting
    # for the poller (deduped to one pending request).
    status: str = "queued"  # "queued" | "already_pending"


# ====== Sections (STAB-5) ======
# Read-only seeded taxonomy. The post request/response bodies keep the JSON
# field name `category` for now (contract rename deferred to Step 5); only the
# DB axis + this list endpoint moved to `section`.

class SectionItem(BaseModel):
    name: str
    slug: str


class SectionListResponse(BaseModel):
    sections: List[SectionItem]


# ====== Tags (STAB-5 Step 4) ======
# Read-only seeded review-tag vocabulary. Cross-cutting M:N over `post_tags`,
# distinct from the single-FK section. No create endpoint (mirrors sections).

class TagItem(BaseModel):
    name: str
    slug: str


class TagListResponse(BaseModel):
    tags: List[TagItem]


# ====== Metrics ======

class MetricsBatchRequest(BaseModel):
    slugs: List[str]


class PostMetrics(BaseModel):
    likes: int
    comments: int


class MetricsBatchResponse(BaseModel):
    data: Dict[str, PostMetrics]


# ====== Genres (FEAT-genre-system Step 4) ======
# Machine-labeled tier-0 taxonomy (12 fixed nodes) + owner-editable definitions.
# parent_id ships now so the tier-1 sub-genre RFC attaches without migration.
# GET /api/genres/tree is public (edge_guard catch-all); POST/PUT are Cognito-JWT.

class GenreNode(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    slug: str
    label: str
    parent_id: Optional[str] = None
    definition_md: str = ""
    position: int = 0
    # Albums tagged with this genre in `album_genres` (all confidences). Drives the
    # /genres map's share-bar distribution (e.g. Hip-Hop ~49%). Read-only, derived —
    # NOT the human-editable surface. Direct attachments only (children roll up
    # their own; tier-0 genres are attached directly by the machine pipeline).
    album_count: int = 0
    # Nested children (tier-1 under tier-0). Empty for leaf/tier-1 nodes today.
    children: List["GenreNode"] = Field(default_factory=list)


class GenreEdge(BaseModel):
    """A tier-1 relationship edge (FEAT-genre-subgenres). Drives the /genres
    ego-view + the related-review recommendation. `type` ∈ influenced_by | related
    | parent (the multi-parent fallback, unused in v1)."""
    from_id: str
    to_id: str
    type: str


class GenreTreeResponse(BaseModel):
    genres: List[GenreNode]
    # FEAT-genre-subgenres: the relationship graph (read-only here; owner authoring
    # is Step 6). Empty until edges are seeded/added.
    edges: List[GenreEdge] = Field(default_factory=list)


class GenreRootSlim(BaseModel):
    """Tier-0 genre reduced to what the homepage share-bars render
    (PERF-home-genre-payload, audit E-1). The full tree ships 742 KB decoded —
    dominated by the 2,064-entry `edges` array and per-node `definition_md` —
    of which `/` reads exactly these three fields."""

    slug: str
    label: str
    album_count: int = 0


class GenreRootsResponse(BaseModel):
    genres: List[GenreRootSlim]


class GenreAlbumItem(BaseModel):
    id: str
    title: str
    cover_url: Optional[str] = None
    release_date: Optional[date] = None
    artist_names: List[str] = Field(default_factory=list)


class GenreAlbumsResponse(BaseModel):
    """One page of the albums tagged with a genre. `total` is the same number
    the genre map shows as that genre's `album_count`."""

    items: List[GenreAlbumItem]
    total: int


class CreateGenreRequest(BaseModel):
    slug: str = Field(min_length=1)
    label: str = Field(min_length=1)
    parent_id: Optional[str] = None
    definition_md: str = ""
    position: Optional[int] = None


class UpdateGenreRequest(BaseModel):
    model_config = {"extra": "ignore"}

    # All optional; exclude_unset on the route distinguishes "not provided" from an
    # explicit clear (definition_md=""). slug/parent_id are not mutable here — the
    # taxonomy shape is owner-stable; only label/definition/order are edited.
    label: Optional[str] = None
    definition_md: Optional[str] = None
    position: Optional[int] = None


# ====== Today's pick (FEAT-today-buckit Step 4) ======
# Owner-curated "song of the day" store. GETs are public (edge_guard catch-all,
# self-contained via the denormalized display cols); PUT/DELETE are owner-only
# (require_owner). `pick_date` is server-pinned to today on upsert, so it is
# absent from the request and present on the response. cover_url is nullable
# (album art may be missing from Spotify); the rest are NOT NULL (V39 schema).
# The queue request mirrors the upsert payload and its response omits only the
# daily-pick-specific date/update columns (V48 schema).

class DailyPickItem(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    pick_date: date
    track_id: str
    album_id: str
    title: str
    artist: str
    # RFC-ui-surface-unification Step 4: primary artist's catalog id, resolved
    # at read time from the pick's album (albums→album_artists join) — the pick
    # row itself stays denormalized. None when the album has no artist rows.
    artist_id: Optional[str] = None
    cover_url: Optional[str] = None
    spotify_track_id: str
    created_at: datetime
    updated_at: datetime


class UpsertTodaysPickRequest(BaseModel):
    model_config = {"extra": "ignore"}

    track_id: UUID
    album_id: UUID
    title: str = Field(min_length=1)
    artist: str = Field(min_length=1)
    cover_url: Optional[str] = None
    spotify_track_id: str = Field(min_length=1)


class DailyPickQueueItem(BaseModel):
    model_config = {"from_attributes": True}

    id: str
    track_id: str
    album_id: str
    title: str
    artist: str
    cover_url: Optional[str] = None
    spotify_track_id: str
    created_at: datetime


class AddToPickQueueRequest(BaseModel):
    model_config = {"extra": "ignore"}

    track_id: UUID
    album_id: UUID
    title: str = Field(min_length=1)
    artist: str = Field(min_length=1)
    cover_url: Optional[str] = None
    spotify_track_id: str = Field(min_length=1)


# ====== Lyrics (FEAT-lyrics-viewer Step 1) ======
# Normalized payload spec pinned in ARCH-lyrics-normalization-model (2026-07-02).
# JWT-gated /api/lyrics read ONLY — never referenced by any public/edge-cached response
# (track_lyrics privacy bar: "never in any shared response").

class LyricsSegment(BaseModel):
    # Index-keyed (not id-keyed) so a future split/merge can rewrite the list without
    # breaking the viewer; text=="" is the stanza-gap discriminator (no extra field);
    # start_ms is optional-from-day-one so estimated timing lands as an additive upgrade.
    i: int
    text: str
    start_ms: Optional[int] = None
    # Korean line (FEAT-lyrics-translation Step 2): populated ONLY when the track's
    # translation is done AND its source_fingerprint matches the current normalization;
    # a mismatch reads as translation.status == "stale" with text_ko omitted.
    text_ko: Optional[str] = None
    # True when this line continues the previous line's sentence
    # (FEAT-lyrics-sonnet-local Step 5). Served under the same rule as text_ko;
    # otherwise null — translations made before the mark simply have none.
    cont: Optional[bool] = None


class LyricsTranslationInfo(BaseModel):
    # "none" = no request row yet; "stale" is computed at read time (stored fingerprint
    # != current normalization), never stored — DB rows only hold requested|done|failed.
    status: Literal["none", "requested", "done", "failed", "stale"]
    origin: Optional[Literal["poller", "manual"]] = None
    lang: Optional[str] = None


class LyricsAnnotation(BaseModel):
    # FEAT-lyrics-annotations Thread 1. One Genius annotation, already anchored.
    #
    # start_i/end_i are LyricsSegment.i values — the same coordinate the viewer keys
    # on — recomputed per request by app/services/genius_anchor.py. They are NEVER
    # persisted: a stored offset would rot the first time the track is re-matched
    # against a different LRCLIB upload.
    id: int                      # Genius's own annotation id (the natural key)
    ordinal: int                 # referent document order; the ordering tiebreak
    status: Literal["unique", "partial", "repeated", "section", "unmatched"]
    # Present iff the fragment resolved to a span. Inclusive.
    start_i: Optional[int] = None
    end_i: Optional[int] = None
    # >1 means a chorus: render on the first occurrence and say so. Never a failure.
    occurrences: int = 0
    fragment: str
    # Korean body. Withheld when translation_status != "done" — including "stale",
    # which means the Genius source changed after the translation was made.
    body_ko: Optional[str] = None
    translation_status: Literal["pending", "done", "failed", "stale"] = "pending"
    body_source_lang: Optional[str] = None
    votes_total: int = 0
    # Derived, not stored. A negative-vote reading must never be drawn in the
    # endorsing highlight — the site would read as agreeing with it.
    disputed: bool = False
    genius_url: Optional[str] = None


class LyricsResponse(BaseModel):
    availability: Literal["ok", "no_lyrics", "unavailable"]
    # Present iff availability == "ok".
    source_kind: Optional[Literal["synced", "plain"]] = None
    # True iff ≥1 non-gap segment carries start_ms — drives the viewer's optional
    # one-shot initial focus; false → first-segment focus.
    trackable: bool = False
    # Cache-invalidation hook (mirrors matcher_version).
    normalizer_version: int = 1
    # [] unless availability == "ok"; file order preserved.
    segments: List[LyricsSegment] = Field(default_factory=list)
    # Present iff availability == "ok" (additive, FEAT-lyrics-translation Step 2).
    translation: Optional[LyricsTranslationInfo] = None
    # FEAT-lyrics-annotations Thread 1. Ordered by position in the lyrics —
    # (start_i, ordinal), unanchored rows by ordinal alone. NEVER by votes: vote
    # order surfaces translations, an explicit non-goal.
    # Attached even when availability != "ok" — 2 of 15 LUX tracks carry 12
    # annotations and no synced lyrics, and that standalone mode is the whole
    # reason the store does not depend on track_lyrics.
    annotations: List[LyricsAnnotation] = Field(default_factory=list)


# ====== Lyrics candidate panel (FEAT-lyrics-match-correction Step 3a, owner-only) ======

class AdminLyricsCurrent(BaseModel):
    """What the track serves now, and whether the owner's lock is on it."""
    # None when the track has never been evaluated (no track_lyrics row).
    match_status: Optional[Literal["matched", "no_lyrics", "not_found", "ambiguous", "review_required"]] = None
    match_basis: Optional[str] = None
    lrclib_id: Optional[int] = None
    matcher_version: Optional[str] = None
    # "manual" = a panel decision (basis 'manual'); "manual_fix" = a pre-panel hand fix.
    lock: Optional[Literal["manual", "manual_fix"]] = None
    # Why an unresolved row is parked (evidence.reason), e.g. "owner_rejected".
    reason: Optional[str] = None
    updated_at: Optional[datetime] = None


class AdminLyricsCandidate(BaseModel):
    """One LRCLIB candidate as the last explicit re-check judged it. Metadata and a short
    preview only — never the lyric body."""
    lrclib_id: int
    title: str
    artist: str
    album: Optional[str] = None
    duration_sec: Optional[float] = None
    has_synced: bool
    has_plain: bool
    instrumental: bool
    preview: Optional[str] = None
    # Same-stance plausible candidates sharing this body, itself included; None when it
    # took no part in the vote (failed a metadata gate, or rejected).
    cluster_size: Optional[int] = None
    # Why it won or lost under the matcher that judged it: picked | same_body | outvoted |
    # version_mismatch | fuzzy_title | no_body | undecided | artist_mismatch |
    # title_mismatch | duration_mismatch | rejected. Open set: new verdicts may appear.
    verdict: str
    # Read-time facts, not part of the stored judgement.
    rejected: bool
    current: bool


class AdminLyricsCandidates(BaseModel):
    spotify_track_id: str
    track_title: str
    track_artists: List[str] = Field(default_factory=list)
    duration_sec: Optional[float] = None
    current: AdminLyricsCurrent
    candidates: List[AdminLyricsCandidate] = Field(default_factory=list)
    # When the stored set was fetched; None = nothing stored yet (refresh fills it).
    fetched_at: Optional[datetime] = None
    matcher_version: Optional[str] = None
    # True when nothing is stored, the set is over a week old, or the lyric the track
    # serves now is not in it — the panel then offers a refresh before a decision.
    stale: bool
    # Every id rejected for this track, including ones the stored set no longer holds.
    rejected_lrclib_ids: List[int] = Field(default_factory=list)


class AdminLyricsRefreshResult(BaseModel):
    # False only when no queue is configured (local/dev): nothing was sent.
    enqueued: bool


class AdminLyricsDecisionRequest(BaseModel):
    model_config = {"extra": "forbid"}
    # keep (3b) = "what it serves is right": closes the track's open reports, changes
    # nothing else (no lock).
    action: Literal["pick", "no_lyrics", "reject", "unlock", "keep"]
    # Required for pick and reject, ignored otherwise.
    lrclib_id: Optional[int] = Field(default=None, ge=1, le=2**63 - 1)

    @model_validator(mode="after")
    def _id_for_candidate_actions(self):
        if self.action in ("pick", "reject") and self.lrclib_id is None:
            raise ValueError("lrclib_id is required for pick and reject")
        return self


class AdminLyricsDecisionResult(BaseModel):
    action: Literal["pick", "no_lyrics", "reject", "unlock", "keep"]
    # applied = written now; enqueued = the worker writes it (pick); no_change = nothing to do.
    outcome: Literal["applied", "enqueued", "no_change"]
    # Whether a worker re-check was sent (reject of the served lyric, unlock).
    recheck_enqueued: bool = False
    # Open member/system reports this decision closed (3b): keep, no_lyrics, pick, and a
    # reject of the served lyric close them; unlock and other rejects do not.
    reports_resolved: int = 0
    current: AdminLyricsCurrent


# ====== Lyrics reports (FEAT-lyrics-match-correction Step 3b) ======

class LyricsReportResult(BaseModel):
    # reported = recorded now; already_reported = this member already has one open for the
    # track (nothing recorded, the daily cap untouched).
    outcome: Literal["reported", "already_reported"]


class AdminLyricsReported(BaseModel):
    # What the latest open report saw being served.
    match_status: Optional[str] = None
    lrclib_id: Optional[int] = None


class AdminLyricsReport(BaseModel):
    spotify_track_id: str
    track_title: str
    track_artists: List[str] = Field(default_factory=list)
    report_count: int
    member_count: int
    # Step 4 signal names among the open reports; empty for member-only tracks.
    system_reasons: List[str] = Field(default_factory=list)
    first_reported_at: datetime
    last_reported_at: datetime
    reported: AdminLyricsReported
    current: AdminLyricsCurrent
    # auto_resolved = what the track serves changed since the latest report (a re-check
    # switched it); the owner confirms with a decision. Derived at read, never stored.
    state: Literal["open", "auto_resolved"]


class AdminLyricsReports(BaseModel):
    items: List[AdminLyricsReport] = Field(default_factory=list)
    # Tracks with an open report; items holds at most 200 of them.
    total_tracks: int
    truncated: bool


# ====== Me (FEAT-multi-user-accounts Phase 0 / 0d) ======

class MeResponse(BaseModel):
    id: str
    email: Optional[str] = None
    handle: str
    display_name: str
    avatar_url: Optional[str] = None
    created_at: datetime
    # FEAT-playback-autoplay: the member's switch (stored choice, else the default).
    autoplay_enabled: bool = True


# ── FEAT-multi-user Phase 3a — listening/AI integrations (Last.fm this step) ──
class IntegrationResponse(BaseModel):
    provider: str
    username: Optional[str] = None
    status: str
    last_synced_at: Optional[datetime] = None
    # Granted OAuth scope string (Spotify only), extracted from payload.
    # The payload itself (including ciphertext) is never serialized.
    scope: Optional[str] = None


class IntegrationsResponse(BaseModel):
    integrations: list[IntegrationResponse]


class ConnectLastfmRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class ConnectSpotifyRequest(BaseModel):
    # FEAT-multi-user 3b-c: the one-time authorization code captured by the front
    # callback page (?code=...). Exchanged server-side; never stored or logged.
    # NOTE: IntegrationResponse deliberately has NO payload field — the KMS
    # ciphertext must never serialize out of the API.
    code: str = Field(min_length=1, max_length=2048)


class LastfmNowPlayingResponse(BaseModel):
    is_playing: bool
    artist: Optional[str] = None
    track: Optional[str] = None
    album: Optional[str] = None
    image_url: Optional[str] = None
    played_at: Optional[datetime] = None


class MemberNowPlayingResponse(LastfmNowPlayingResponse):
    """Public member now-playing (GET /api/members/{handle}/now-playing).

    Extends the self-scoped Last.fm shape with provenance (2026-07-14 audit,
    RFC OQ7): Last.fm connects are unverified usernames, so the public surface
    must say where the data comes from — `source_username` carries the Last.fm
    username ONLY while playing via Last.fm ("via Last.fm @x"). Spotify rows
    are OAuth-proven, so source='spotify' needs no username. Both fields stay
    None when nothing is playing (미연동 ≡ idle — integration-status privacy)."""
    source: Optional[Literal["lastfm", "spotify"]] = None
    source_username: Optional[str] = None


class UpdateMeRequest(BaseModel):
    model_config = {"extra": "ignore"}

    # Mirrors ck_users_handle_format (V36) so a bad handle 422s at the edge
    # instead of surfacing as a CHECK-violation 500. None = field not updated
    # (neither column is nullable, so an explicit null is treated as omitted).
    handle: Optional[str] = Field(
        default=None, pattern=r"^[a-z0-9][a-z0-9_-]{1,28}[a-z0-9]$"
    )
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    autoplay_enabled: Optional[bool] = None


# ====== Album ratings (FEAT-multi-user-accounts Phase 1) ======
# 평가 = a member's public star + one-liner for an album. One per member per
# album; aggregates (avg/count) computed live at read time (OQ2).
#
# FEAT-album-review-authoring Step 1 turned that row into "the member's STATE
# for this album": the rating is its public facet, `review_candidate` a private
# one. Two schema families follow from that split and MUST NOT be merged:
#   - AlbumRating*        → public. Only ever built from rating-bearing rows.
#   - MyAlbumState*       → the author's own row, private facet included. Only
#                           ever returned on a JWT route, to that author.

# One-liner ceiling. 60 chars, from the real render widths — one line is ~35
# chars on the 460px album overlay and ~25 on a 390px phone, so 60 holds an
# 이동진-style one-liner (15–35 in practice) while making a paragraph physically
# impossible. That impossibility is the point: the owner filed 89 albums and
# rated 0 because a 평가 felt as heavy as a 평론 (RFC diagnosis 1, owner decision
# 2026-07-31). Applies to new writes and edits only — prod holds no rows.
RATING_COMMENT_MAX = 60


class AlbumRatingUpsertRequest(BaseModel):
    """A PARTIAL update of the caller's state for one album.

    Only the fields actually present in the request body are applied, so the
    album surface can save a star without knowing about the mark and the bucket
    surface can flip the mark without knowing the star — neither can wipe the
    other's facet with a stale value. `rating: null` and `comment: null` are
    real instructions ("clear it"); an explicit `review_candidate: null` is not
    an instruction and is ignored, since the mark has no absent state.
    """
    model_config = {"extra": "ignore"}

    # Mirrors ck_album_reviews_rating_halfstep (V38, widened V50): 0.5–5.0 in
    # half-steps, so a bad rating 422s at the edge instead of surfacing as a
    # CHECK-violation 500. Optional since V50 — a state can exist with no rating
    # (the mark may be placed before listening).
    rating: Optional[float] = Field(default=None, ge=0.5, le=5.0, multiple_of=0.5)
    comment: Optional[str] = Field(default=None, max_length=RATING_COMMENT_MAX)
    review_candidate: Optional[bool] = None

    def changes(self) -> Dict[str, Any]:
        """The fields the caller actually sent, with the no-op null dropped."""
        sent = {
            name: getattr(self, name)
            for name in ("rating", "comment", "review_candidate")
            if name in self.model_fields_set
        }
        if sent.get("review_candidate") is None:
            sent.pop("review_candidate", None)
        return sent


class RatingAuthor(BaseModel):
    """The public reviewer identity embedded in an album's review list.

    Deliberately NO `id`: users.id IS the Cognito sub, and the old field
    published every reviewer's sub on an unauthenticated endpoint (2026-07-14
    audit F4.3). `handle` is unique — clients identify authors (incl. "my
    review") by handle."""
    handle: str
    display_name: str
    avatar_url: Optional[str] = None


class AlbumRatingResponse(BaseModel):
    id: str
    album_id: str
    author: RatingAuthor
    rating: float
    comment: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class AlbumRatingAggregateResponse(BaseModel):
    """Album-page block: live avg/count + the full public rating list.

    Counts rating-bearing rows ONLY. A state with just a private mark is not a
    평가 and never appears here — see RatingService.album_aggregate.
    """
    album_id: str
    average: Optional[float] = None  # None when count == 0
    count: int
    # albums.best_new (V4), read alongside the aggregate so the rating surface
    # can show/toggle current state without a second fetch. Same column the
    # writer sets at post-publish time — see RatingService.set_best_new.
    best_new: bool = False
    reviews: List[AlbumRatingResponse] = Field(default_factory=list)


class AlbumBestNewUpdateRequest(BaseModel):
    """Owner-only: mark/unmark an album BEST NEW from the rating surface.

    Writes the same `albums.best_new` column the post editor sets at publish
    time (`subject_best_new` on POST/PUT /api/posts) — this is a second entry
    point onto that column, not a new per-review flag. BEST NEW stays a
    property of the album itself, not of any one person's 평가.
    """
    best_new: bool


class AlbumBestNewResponse(BaseModel):
    album_id: str
    best_new: bool


class MyAlbumStateResponse(BaseModel):
    """The CALLER'S OWN state for one album (FEAT-album-review-authoring Step 1).

    Carries `review_candidate`, which is private (RFC C6 — visible to others it
    becomes a promise, and a promise can't be marked lightly). This schema is
    therefore only ever returned on a JWT route, to the row's own author. Never
    embed it in an album's public list or a public profile.

    `rating: null` is a legitimate state: the mark can be placed before
    listening. A null rating implies a null comment (DB CHECK).
    """
    album_id: str
    rating: Optional[float] = None
    comment: Optional[str] = None
    review_candidate: bool = False
    created_at: datetime
    updated_at: datetime


class MyAlbumStateListResponse(BaseModel):
    """Every album the caller has a state for — the album and bucket surfaces
    read this once and render their marks without a per-cover request."""
    states: List[MyAlbumStateResponse] = Field(default_factory=list)


class ReviewCandidateResponse(BaseModel):
    """One row of the caller's "평론 쓸 것" queue (Step 2 — the harvest side of C6).

    Same private class as MyAlbumStateResponse (it exists only because a mark
    exists) but a different shape, because it answers a different question. The
    state response says "what is my state for THIS album", so the caller already
    knows the album; this one says "which albums did I mark", so it has to carry
    the album's identity — a mark can sit on an album in no bucket, with no
    rating, and the row would otherwise be a bare uuid.

    `rating`/`comment` ride along so the queue can show what is already written
    without a second read: a marked album may be unrated, rated, or rated with a
    one-liner, and those read as different amounts of work left.

    `updated_at` is the state's last change, not a mark timestamp — there is no
    separate "marked at" column, and the queue orders by it.
    """
    album_id: str
    album_title: str
    album_cover_url: Optional[str] = None
    artist_id: Optional[str] = None
    artist_name: Optional[str] = None
    rating: Optional[float] = None
    comment: Optional[str] = None
    updated_at: datetime


class ReviewCandidateListResponse(BaseModel):
    candidates: List[ReviewCandidateResponse] = Field(default_factory=list)


class PlannedRatingResponse(BaseModel):
    """One row of the caller's 평가 예정 ("plan to rate") list.

    Strictly separate from ReviewCandidateResponse (평론 쓸 것): a planned
    rating carries no rating/comment fields at all — its existence is the
    entire fact. Album context is carried the same way (a planned album may
    have no bucket entry and no rating row), so the join shape matches.
    """

    album_id: str
    album_title: str
    album_cover_url: Optional[str] = None
    artist_id: Optional[str] = None
    artist_name: Optional[str] = None
    created_at: datetime


class PlannedRatingListResponse(BaseModel):
    planned: List[PlannedRatingResponse] = Field(default_factory=list)


class MemberReratingResponse(BaseModel):
    """One open 재평가 on a member's PUBLIC profile (FEAT-album-rerating).

    Public by owner decision: seeing that someone pulled an album back for
    another listen is part of their profile. The withdrawn score is NOT here —
    `previous_rating`/`previous_comment` live only on MyReratingResponse. A
    withdrawn verdict must not be published; the whole feature rests on the star
    being gone.
    """

    album_id: str
    album_title: str
    album_cover_url: Optional[str] = None
    artist_id: Optional[str] = None
    artist_name: Optional[str] = None
    created_at: datetime


class MyReratingResponse(MemberReratingResponse):
    """The caller's own view of an open 재평가 — the public fields plus the
    withdrawn 평가, which only its author may read (it powers the 이전 ★ hint and
    the 재평가 취소 restore)."""

    previous_rating: float
    previous_comment: Optional[str] = None


class MyReratingListResponse(BaseModel):
    reratings: List[MyReratingResponse] = Field(default_factory=list)


class MemberRatingResponse(BaseModel):
    """One row in a member's public profile feed — the review plus enough album
    context to render + link without a second fetch."""
    id: str
    album_id: str
    album_title: str
    album_cover_url: Optional[str] = None
    # RFC-ui-surface-unification Step 4 (평가 artist line): the album's primary
    # artist, resolved at read time (albums→album_artists join). Both None when
    # the album has no artist rows.
    artist_name: Optional[str] = None
    artist_id: Optional[str] = None
    rating: float
    comment: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class MemberProfileResponse(BaseModel):
    """Public profile at /members/{handle}: identity + newest-first review feed."""
    handle: str
    display_name: str
    avatar_url: Optional[str] = None
    created_at: datetime
    review_count: int
    reviews: List[MemberRatingResponse] = Field(default_factory=list)
    # FEAT-album-rerating: albums whose 평가 was withdrawn and is being redone.
    # Disjoint from `reviews` by construction — a withdrawn rating is gone from
    # album_reviews, so the same album cannot appear in both lists, and
    # `review_count` (len(reviews)) drops while a 재평가 is open.
    reratings: List[MemberReratingResponse] = Field(default_factory=list)


class MemberSummary(BaseModel):
    handle: str
    display_name: str
    avatar_url: Optional[str] = None
    review_count: int


class MemberListResponse(BaseModel):
    """Handle index for the front's getStaticPaths (static profile prerender)."""
    members: List[MemberSummary] = Field(default_factory=list)


# FEAT-personal-release-tracking Step 2 (tracked artists)

class TrackedArtistPreviewRequest(BaseModel):
    bucket_id: UUID


class TrackedArtistCandidate(BaseModel):
    artist_id: UUID
    name: str
    photo_url: Optional[str] = None
    already_tracked: bool


class TrackedArtistPreviewResponse(BaseModel):
    candidates: List[TrackedArtistCandidate] = Field(default_factory=list)


class AddTrackedArtistsRequest(BaseModel):
    artist_ids: List[UUID] = Field(default_factory=list)


class AddTrackedArtistsResponse(BaseModel):
    added: int
    already_tracked: int


class TrackedArtistResponse(BaseModel):
    artist_id: UUID
    name: str
    photo_url: Optional[str] = None
    added_at: datetime


# FEAT-for-you-releases Step 2: async Spotify followed-artists import trigger.
# queued=False = degraded no-op (no SQS queue configured, e.g. local dev).
class SpotifyFollowImportResponse(BaseModel):
    queued: bool


# FEAT-personal-release-tracking Step 3 (release feed)

class ReleaseFeedItem(BaseModel):
    artist_id: UUID
    artist_name: str
    title: str
    release_date: date
    release_type: Optional[str] = None
    status: str
    trust: Literal["확정", "예정", "불확실"]
    spotify_album_id: Optional[str] = None
    # FEAT-for-you-releases Step 1: catalog linkage for the home "나를 위한 새
    # 앨범" cover strip — NULL when the event's Spotify album isn't in the
    # catalog (announced-only or not yet ingested).
    album_id: Optional[UUID] = None
    cover_url: Optional[str] = None


class ReleaseFeedResponse(BaseModel):
    upcoming: List[ReleaseFeedItem] = Field(default_factory=list)
    recent: List[ReleaseFeedItem] = Field(default_factory=list)


# ====== FEAT-automation-admin 2b: owner automation snapshot ======
# Read-only. `declared_state` is the Step 1 inventory (catalog_as_of), never
# runtime evidence; `liveness` is the only runtime claim a job row makes, and
# it is "fresh" only with an observed_at inside the job's staleness bound.

class AutomationLiveness(BaseModel):
    # failing (2d, EventBridge rows only): AWS reports the rule failing now —
    # its newest delivery attempt failed, a failure falls inside its staleness
    # bound, or its alarm is in ALARM. EventBridge counts a failed delivery as an invocation, so without
    # this state a failing rule would read as fresh.
    status: Literal["fresh", "stale", "failing", "unknown"]
    observed_at: Optional[datetime] = None
    age_seconds: Optional[int] = None
    reason: str


class AutomationControlState(BaseModel):
    # FEAT-automation-admin 3b: the owner's pause flag for a job whose `controls`
    # include "pause". `paused` None = the DB read failed (unknown, never "running").
    # `confirmed`: paused AND the executor has skipped since (honored_at >= changed_at).
    # `confirmation_overdue`: paused, unconfirmed, and one schedule interval has passed
    # since the change — before that, "not yet" is expected (a weekly cron waits a week).
    paused: Optional[bool] = None
    changed_at: Optional[datetime] = None
    honored_at: Optional[datetime] = None
    confirmed: bool = False
    confirmation_overdue: bool = False


class AutomationRunView(BaseModel):
    # FEAT-automation-admin 3c: one owner run-now, as the audit row records it.
    # outcome (the backend's): requested = recorded, invoke not yet answered (or the
    # backend died before it was); invoked = Lambda accepted the async invoke;
    # invoke_failed = it did not — final for this request_id, and no cooldown.
    # The rest is the worker's: started_at / finished_at / run_outcome (ok = the
    # handler returned, error = it raised and Lambda's async retries apply,
    # skipped_paused = the job was paused when the run began).
    request_id: UUID
    outcome: Literal["requested", "invoked", "invoke_failed"]
    requested_at: datetime
    invoked_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    run_outcome: Optional[Literal["ok", "error", "skipped_paused"]] = None


class AutomationRunState(BaseModel):
    # unknown = the DB read failed: `last` and `cooldown_until` are then null and
    # mean nothing — never "no run yet".
    status: Literal["ok", "unknown"]
    last: Optional[AutomationRunView] = None
    # The job cannot be run again before this instant (null = it can run now).
    cooldown_until: Optional[datetime] = None
    # The last run started, never finished, and one cooldown has passed since: a
    # Lambda timeout kills the process before it can stamp an end. Read it as
    # "result unknown", never as "running".
    stalled: bool = False


class AutomationJob(BaseModel):
    key: str
    group: Literal["aws_schedule", "aws_scheduler", "aws_queue_message", "local_agent", "other_scheduler"]
    name: str
    purpose: str
    trigger: str
    timezone: Optional[str] = None
    executor: str
    location: Literal["aws", "mac", "windows", "github"]
    declared_state: Literal["active", "disabled", "obsolete", "manual_only", "consumer_only", "dropped"]
    drains: List[str] = Field(default_factory=list)
    queue_keys: List[str] = Field(default_factory=list)
    ai_provider: Optional[str] = None
    note: Optional[str] = None
    controls: List[str] = Field(default_factory=list)
    heartbeat_key: Optional[str] = None
    stale_after_seconds: Optional[int] = None
    liveness: AutomationLiveness
    control: Optional[AutomationControlState] = None
    # Step 3c: present exactly when `controls` include "run".
    run: Optional[AutomationRunState] = None


class AutomationRunRequest(BaseModel):
    # FEAT-automation-admin 3c. `request_id` is minted once per confirmation by the
    # client: a resend replays the stored row and never invokes again.
    model_config = {"extra": "forbid"}
    job_key: str = Field(min_length=1, max_length=64)
    request_id: UUID


class AutomationRunResult(BaseModel):
    request_id: UUID
    job_key: str
    outcome: Literal["requested", "invoked", "invoke_failed"]
    # True when this request_id had already been processed: nothing was invoked
    # again; `run` is the stored row as it reads now (the worker may have stamped it).
    replayed: bool
    run: AutomationRunState


class AutomationRunRejection(BaseModel):
    # The 409 body's `detail`. job_paused: resume first (the 3b interaction).
    # cooldown: retry after `cooldown_until`. request_id_conflict: the id was used
    # for another job or action — mint a new one.
    code: Literal["job_paused", "cooldown", "request_id_conflict"]
    cooldown_until: Optional[datetime] = None
    retry_after_seconds: Optional[int] = None


class AutomationRunRejectionBody(BaseModel):
    # The 409 response body of POST /api/admin/automation/runs.
    detail: AutomationRunRejection


class AutomationControlRequest(BaseModel):
    # FEAT-automation-admin 3b. `request_id` is minted once per confirmation by the
    # client: a resend (double click, network retry) replays the stored result.
    model_config = {"extra": "forbid"}
    job_key: str = Field(min_length=1, max_length=64)
    action: Literal["pause", "resume"]
    request_id: UUID


class AutomationControlResult(BaseModel):
    request_id: UUID
    job_key: str
    action: Literal["pause", "resume"]
    # applied = the flag changed; no_change = it already had that value.
    outcome: Literal["applied", "no_change"]
    # True when this request_id had already been processed: nothing was done again,
    # `outcome` is the stored one and `control` is the CURRENT state.
    replayed: bool
    control: AutomationControlState


class AutomationQueue(BaseModel):
    key: str
    table: str
    label: str
    frozen: bool
    waiting_states: List[str]
    # unknown = the DB read failed; counts are then null, never an empty {}.
    status: Literal["ok", "unknown"]
    observed_at: Optional[datetime] = None
    counts: Optional[Dict[str, int]] = None
    oldest_waiting_at: Optional[datetime] = None
    last_update_at: Optional[datetime] = None
    stale_running: Optional[int] = None


class AutomationReasonCount(BaseModel):
    state: str
    # A reason CODE: cut from the row's reason column in SQL, `unrecognized`
    # when the stored value is not code-shaped (its text is never returned), or
    # null when the row has none or the table records no reason codes.
    reason: Optional[str] = None
    count: int
    # Rows still backing off (`next_attempt_at` ahead). Null when the table has
    # no retry schedule.
    deferred: Optional[int] = None


class AutomationQueueFlow(BaseModel):
    window_hours: int
    # Null = this table cannot measure it; the basis says why.
    entered: Optional[int] = None
    left: Optional[int] = None
    entered_basis: str
    left_basis: str


class AutomationWaitingItem(BaseModel):
    id: str
    title: Optional[str] = None
    state: str
    reason: Optional[str] = None
    attempts: Optional[int] = None
    waiting_since: Optional[datetime] = None
    next_attempt_at: Optional[datetime] = None


class AutomationQueueDetail(BaseModel):
    key: str
    table: str
    label: str
    frozen: bool
    waiting_states: List[str]
    # unknown = the DB read failed; reasons/flow/oldest_waiting are then null.
    status: Literal["ok", "unknown"]
    observed_at: Optional[datetime] = None
    reasons_note: Optional[str] = None  # set when the table records no reason codes
    reasons: Optional[List[AutomationReasonCount]] = None
    flow: Optional[AutomationQueueFlow] = None
    wait_basis: str
    oldest_limit: int
    oldest_waiting: Optional[List[AutomationWaitingItem]] = None


class AutomationHeartbeatView(BaseModel):
    agent_key: str
    observed_at: datetime
    age_seconds: int
    enabled: Optional[bool] = None
    last_outcome: Optional[str] = None
    details: Dict[str, Any] = Field(default_factory=dict)
    catalogued: bool


class AutomationSource(BaseModel):
    key: Literal["catalog", "db", "heartbeat", "aws"]
    status: Literal["ok", "unavailable", "not_wired"]
    observed_at: Optional[datetime] = None
    detail: Optional[str] = None


# ── 2d: AWS evidence ──────────────────────────────────────────────────────────
# Names only — never an ARN or the account id. Every item carries its own
# status and observed_at; `unknown` means that read failed or was not made, and
# its numbers are then null, never 0.


class AutomationAwsRule(BaseModel):
    job_key: str
    rule: str
    status: Literal["ok", "unknown"]
    observed_at: Optional[datetime] = None
    state: Optional[str] = None  # ENABLED / DISABLED as EventBridge reports it
    schedule: Optional[str] = None
    # Start of the newest metric period with a delivery (the delivery is within
    # that period), so an age measured from it is never younger than the real one.
    last_delivery_at: Optional[datetime] = None
    delivered_24h: Optional[int] = None
    failed_24h: Optional[int] = None
    lookback_hours: Optional[int] = None  # how far back last_delivery_at was searched
    alarm: Optional[str] = None  # the rule's FailedInvocations alarm name, if any
    # The newest delivery attempt in the lookback had failures (last_delivery_at
    # is the last SUCCESSFUL one). A delivered tick says nothing about whether
    # the async handler then succeeded.
    last_attempt_failed: Optional[bool] = None


class AutomationAwsQueue(BaseModel):
    name: str
    role: Literal["work", "dead_letter"]
    label: str
    status: Literal["ok", "unknown"]
    observed_at: Optional[datetime] = None
    visible: Optional[int] = None
    in_flight: Optional[int] = None
    delayed: Optional[int] = None


class AutomationAwsFunction(BaseModel):
    name: str
    label: str
    status: Literal["ok", "unknown"]
    observed_at: Optional[datetime] = None
    invocations_24h: Optional[int] = None
    errors_24h: Optional[int] = None
    throttles_24h: Optional[int] = None


class AutomationAwsAlarm(BaseModel):
    name: str
    status: Literal["ok", "unknown"]
    observed_at: Optional[datetime] = None
    state: Optional[str] = None  # OK / ALARM / INSUFFICIENT_DATA
    state_updated_at: Optional[datetime] = None


class AutomationAws(BaseModel):
    rules: List[AutomationAwsRule]
    queues: List[AutomationAwsQueue]
    functions: List[AutomationAwsFunction]
    alarms: List[AutomationAwsAlarm]


class AutomationSnapshot(BaseModel):
    generated_at: datetime
    catalog_as_of: date
    sources: List[AutomationSource]
    jobs: List[AutomationJob]
    queues: List[AutomationQueue]
    heartbeats: List[AutomationHeartbeatView]
    # Null only when no AWS reader is configured; a reader whose calls all
    # failed still returns every item, each `unknown`.
    aws: Optional[AutomationAws] = None
