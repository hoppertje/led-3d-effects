from pathlib import Path

import numpy as np
import pytest

from led_3d_effects.ledmap import LedMap, MapError

SAMPLE = Path(__file__).parent.parent / "sample_tree.csv"
HEAD = "index,x,y,z\n"
ROWS = "0,0,0,0\n1,1,5,0\n3,3,15,1\n4,0,20,1\n"


def test_sample() -> None:
    m = LedMap.from_marimapper(SAMPLE)
    assert (m.count, int(m.known.sum()), m.up) == (447, 252, "y")
    assert np.isfinite(m.xyz).all()
    assert m.aspect > 0.5


def test_interpolates_missing_and_picks_axis() -> None:
    m = LedMap.from_csv_text(HEAD + ROWS)
    assert m.up == "y"
    assert m.known.tolist() == [True, True, False, True, True]
    assert m.xyz[2] == pytest.approx((m.xyz[1] + m.xyz[3]) / 2)
    assert m.z[0] < m.z[4]


def test_options_bom_and_crlf() -> None:
    m = LedMap.from_csv_text("\ufeff" + (HEAD + ROWS).replace("\n", "\r\n"), 10, "x", True)
    assert (m.count, m.up) == (10, "x")
    assert m.z[0] > m.z[3]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "not a MariMapper"),
        ("index,u,v\n0,1,2\n", "not a MariMapper"),
        (HEAD, "no LEDs"),
        (HEAD + "0,a,1,1\n", "Line 2"),
        (HEAD + "0,nan,1,1\n", "Line 2"),
        (HEAD + "0,inf,1,1\n", "Line 2"),
        (HEAD + "0,1\n", "Line 2"),
        (HEAD + "-1,1,1,1\n", "negative"),
        (HEAD + "5000,1,1,1\n", "too high"),
        (HEAD + "0,1,1,1\n", "at least 4"),
    ],
)
def test_bad_files(text: str, message: str) -> None:
    with pytest.raises(MapError, match=message):
        LedMap.from_csv_text(text)


def test_led_count_too_small() -> None:
    with pytest.raises(MapError, match="None of the LEDs"):
        LedMap.from_csv_text(HEAD + "7,1,1,1\n", led_count=5)
