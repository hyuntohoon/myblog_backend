"""FEAT-playback-autoplay: the ship gate computed by scripts/judge_autoplay.py."""

import pytest

from scripts.judge_autoplay import score


def _judged(kept: dict, shown: int = 10):
    """One song per line; ``kept[picker]`` of each picker's ``shown`` are kept."""
    lines, key, number = [], {}, 0
    for picker, keep in kept.items():
        for index in range(shown):
            number += 1
            mark = "k" if index < keep else "s"
            lines.append(f"- [{mark}] {number}. song")
            key[str(number)] = [picker]
    return "\n".join(lines), key


@pytest.mark.parametrize(
    "kept, verdict",
    [
        ({"rules-v1": 7, "genre": 5, "artist": 6}, "ship rules-v1"),
        ({"rules-v1": 7, "genre": 6, "artist": 6}, "do not ship"),
        ({"rules-v1": 6, "genre": 2, "artist": 5}, "do not ship"),
        ({"rules-v1": 8, "genre": 2, "artist": 8}, "ship baseline B"),
    ],
)
def test_ship_gate(kept, verdict):
    rates, got = score(*_judged(kept))
    assert got.startswith(verdict)
    assert rates["rules-v1"] == (kept["rules-v1"] / 10, 10)


def test_unmarked_song_stops_the_score():
    sheet, key = _judged({"rules-v1": 7, "genre": 5, "artist": 6})
    with pytest.raises(SystemExit):
        score(sheet.replace("- [k] 1.", "- [ ] 1."), key)
