from content_engine.naver.generator import _style_highlights


def test_naver_highlight_uses_inline_background_style():
    html = "<p>이 문장은 <mark>핵심 구절</mark>입니다.</p>"

    styled = _style_highlights(html)

    assert "<mark>" not in styled
    assert 'background-color:#fff59d' in styled
    assert "핵심 구절" in styled


def test_naver_highlight_handles_mark_with_attributes():
    html = '<p><mark data-kind="important">강조</mark></p>'

    styled = _style_highlights(html)

    assert 'data-kind="important"' not in styled
    assert styled.count('background-color:#fff59d') == 1
