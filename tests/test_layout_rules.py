import fitz

from src.openpdf.utils.geom import center


def test_layout_center() -> None:
    c = center(fitz.Rect(0, 0, 10, 20))
    assert c.x == 5
    assert c.y == 10
