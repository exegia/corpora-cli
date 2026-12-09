"""Source previews use the byte locations exported by Core."""

from corpora_cli.tui_dataset import source_fragments


def test_markup_slices_keep_original_bytes_and_self_closing_children():
    source = '<body>é<p title="a > b">A<br/></p><p>B &amp; C</p></body>'.encode()
    ends = source_fragments(source)
    fragments = [source[start:end] for start, end in ends.items()]
    assert b"<br/>" in fragments
    assert b'<p title="a > b">A<br/></p>' in fragments
    assert b"<p>B &amp; C</p>" in fragments
    assert source in fragments
