#!/usr/bin/env python3
"""FEAT-playback-autoplay: judge the picks before they reach members (the gate for Step 4).

Three commands, read-only against ``DATABASE_URL``:

    seeds  --out seeds.json           choose fixed seeds once: single songs and short
                                      playlists, Korean and not, as "tune" and "judge" sets
    sheet  --seeds seeds.json --set judge --user-id <uuid> --out sheet.md
                                      one unlabelled, shuffled list per seed drawn from
                                      rules-v1 and both baselines, plus sheet.md.key.json
    score  --sheet sheet.md           keep rate per picker and the ship decision

Mark each line of the sheet ``[k]`` (keep) or ``[s]`` (would skip), then run ``score``.

Pickers: ``rules-v1``; ``genre`` (baseline A, a random track with the same top-level
genre); ``artist`` (baseline B, same artist and worked-together artists only).

    ENV=local DATABASE_URL=postgresql+psycopg://… PYTHONPATH=. \
        python scripts/judge_autoplay.py seeds --out seeds.json
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import uuid
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.repositories.autoplay_repository import MIN_TRACK_SECONDS, SKIP_TITLE
from app.services import autoplay_service as rule

PICKERS = ("rules-v1", "genre", "artist")
KEEP_BAR = 0.70
MARGIN_OVER_GENRE = 0.20
MARK = re.compile(r"^- \[([ kKsS])\] (\d+)\. ")

# Seeds: popular enough that the owner can judge them, one random track per album.
SEED_TRACKS = text(
    """
    SELECT DISTINCT ON (a.id) t.spotify_id, t.title, a.name AS artist,
           EXISTS (SELECT 1 FROM jsonb_array_elements_text(a.genres) g(v)
                    WHERE g.v ~* '^k-|korean') AS korean
      FROM artists a
      JOIN track_artists ta ON ta.artist_id = a.id
      JOIN tracks t ON t.id = ta.track_id
     WHERE a.popularity >= 45 AND jsonb_array_length(a.genres) > 0
       AND t.duration_sec >= :min_seconds AND t.title !~* :skip_title
     ORDER BY a.id, md5(CAST(t.id AS text) || :salt)
    """
)

GENRE_BASELINE = text(
    """
    WITH seed AS (SELECT id, album_id FROM tracks WHERE spotify_id = ANY(:refs))
    SELECT t.id FROM tracks t
     WHERE t.album_id IN (
               SELECT ag.album_id FROM album_genres ag
                WHERE ag.genre_id IN (
                          SELECT s.genre_id FROM album_genres s
                            JOIN genres g ON g.id = s.genre_id AND g.parent_id IS NULL
                           WHERE s.album_id IN (SELECT album_id FROM seed)))
       AND t.id NOT IN (SELECT id FROM seed)
       AND t.duration_sec >= :min_seconds AND t.title !~* :skip_title
     ORDER BY md5(CAST(t.id AS text) || :salt)
     LIMIT :n
    """
)

DESCRIBE = text(
    """
    SELECT t.id, t.title, al.title AS album, string_agg(a.name, ', ' ORDER BY a.name) AS artists
      FROM tracks t
      JOIN albums al ON al.id = t.album_id
      LEFT JOIN track_artists ta ON ta.track_id = t.id
      LEFT JOIN artists a ON a.id = ta.artist_id
     WHERE t.id = ANY(CAST(:ids AS uuid[]))
     GROUP BY t.id, al.title
    """
)

FILTERS = {"min_seconds": MIN_TRACK_SECONDS, "skip_title": SKIP_TITLE}


def choose_seeds(db: Session, rng: random.Random) -> dict:
    rows = db.execute(SEED_TRACKS, {**FILTERS, "salt": str(rng.random())}).all()
    rng.shuffle(rows)
    pools = {flag: [r for r in rows if r.korean is flag] for flag in (True, False)}

    def take(flag: bool, size: int) -> dict:
        chosen = [pools[flag].pop() for _ in range(size)]
        return {
            "name": ("KR " if flag else "INT ")
            + " + ".join(f"{r.title} ({r.artist})" for r in chosen),
            "tracks": [r.spotify_id for r in chosen],
        }

    # Per set: three single songs and two short playlists for each side.
    return {
        name: [take(flag, size) for flag in (True, False) for size in (1, 1, 1, 4, 5)]
        for name in ("tune", "judge")
    }


def picks_for(db: Session, refs: list[str], user_id: uuid.UUID, n: int, seed: int) -> dict:
    def run(**sources) -> list[str]:
        picks = rule.pick_autoplay(
            rule.AutoplayContext(
                db=db,
                user_id=user_id,
                seed_refs=refs,
                current=refs[0],
                tail=refs[-1],
                rng=random.Random(seed),
                **sources,
            ),
            n,
        )
        return [track_id for track_id, _ in picks]

    baseline = db.execute(
        GENRE_BASELINE, {**FILTERS, "refs": refs, "salt": str(seed), "n": n}
    ).scalars()
    return {
        "rules-v1": run(),
        "genre": [str(i) for i in baseline],
        "artist": run(use_genre=False, use_own_buckets=False),
    }


def write_sheet(db: Session, args: argparse.Namespace) -> None:
    seeds = json.loads(Path(args.seeds).read_text())[args.set]
    rng = random.Random(args.rng_seed)
    lines = ["# Autoplay judging", "", "Mark every line `[k]` (keep) or `[s]` (would skip).", ""]
    key: dict[str, list[str]] = {}
    number = 0
    for index, seed in enumerate(seeds):
        picked = picks_for(db, seed["tracks"], args.user_id, args.per_picker, rng.randrange(2**32))
        ids = sorted({i for chosen in picked.values() for i in chosen})
        rng.shuffle(ids)
        about = {str(r.id): r for r in db.execute(DESCRIBE, {"ids": ids})}
        lines += [f"## Seed {index + 1}: {seed['name']}", ""]
        for track_id in ids:
            number += 1
            row = about[track_id]
            lines.append(f"- [ ] {number}. {row.title} — {row.artists} · {row.album}")
            key[str(number)] = [p for p in PICKERS if track_id in picked[p]]
        lines.append("")
        short = {p: len(c) for p, c in picked.items() if len(c) < args.per_picker}
        if short:
            print(f"seed {index + 1}: short pickers {short}", file=sys.stderr)
    Path(args.out).write_text("\n".join(lines))
    Path(f"{args.out}.key.json").write_text(json.dumps(key))
    print(f"wrote {args.out} ({number} songs) and {args.out}.key.json")


def score(sheet: str, key: dict[str, list[str]]) -> tuple[dict, str]:
    """Keep rate per picker over the songs it chose, and what the gate says."""
    marks = {m[2]: m[1].lower() for m in map(MARK.match, sheet.splitlines()) if m}
    unmarked = [n for n in key if marks.get(n, " ") == " "]
    if unmarked:
        raise SystemExit(f"{len(unmarked)} songs are not marked, first: {unmarked[0]}")
    rates = {}
    for picker in PICKERS:
        chosen = [n for n, pickers in key.items() if picker in pickers]
        rates[picker] = (
            sum(marks[n] == "k" for n in chosen) / len(chosen) if chosen else 0.0,
            len(chosen),
        )
    ours, genre, artist = (rates[p][0] for p in PICKERS)
    if ours <= artist:
        verdict = "ship baseline B (artist): rules-v1 does not beat it"
    elif ours >= KEEP_BAR and ours - genre >= MARGIN_OVER_GENRE - 1e-9:
        verdict = "ship rules-v1"
    else:
        verdict = "do not ship: rules-v1 misses the bar (70% and 20 points above genre)"
    return rates, verdict


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    seeds = sub.add_parser("seeds")
    seeds.add_argument("--out", required=True)
    seeds.add_argument("--rng-seed", type=int, default=20270101)
    sheet = sub.add_parser("sheet")
    sheet.add_argument("--seeds", required=True)
    sheet.add_argument("--set", choices=("tune", "judge"), default="judge")
    sheet.add_argument("--user-id", type=uuid.UUID, required=True, help="whose buckets count")
    sheet.add_argument("--out", required=True)
    sheet.add_argument("--per-picker", type=int, default=8)
    sheet.add_argument("--rng-seed", type=int, default=1)
    scored = sub.add_parser("score")
    scored.add_argument("--sheet", required=True)
    args = parser.parse_args()

    if args.command == "score":
        rates, verdict = score(
            Path(args.sheet).read_text(),
            json.loads(Path(f"{args.sheet}.key.json").read_text()),
        )
        for picker, (rate, total) in rates.items():
            print(f"{picker:9} {rate:6.1%} of {total}")
        print(verdict)
        return

    engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
    with engine.connect() as connection:
        connection = connection.execution_options(postgresql_readonly=True)
        with Session(bind=connection) as db:
            if args.command == "seeds":
                chosen = choose_seeds(db, random.Random(args.rng_seed))
                Path(args.out).write_text(json.dumps(chosen, ensure_ascii=False, indent=1))
                print(f"wrote {args.out}")
            else:
                write_sheet(db, args)


if __name__ == "__main__":
    main()
