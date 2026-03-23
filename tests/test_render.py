from src.openpdf.rendering.reports import init_render_report


def test_render_report_shape() -> None:
    rep = init_render_report()
    assert "missing_callouts" in rep
    assert "missing_arrows" in rep
