"""Synthetic regression cases: no private subtitle files or live calls."""
from contextlib import contextmanager

from docx import Document
import pytest

from transcli import cli, documents, language


TW = "我們明天會一起搭車去臺灣的圖書館。"
CN = "我们明天会一起搭车去台湾的图书馆。"
NAMES = ["עשרים ואחת", "עשרים ושניים", "עשרים ושלושה", "עשרים וארבע"]


@pytest.mark.parametrize("text,code", [
    (TW, "zh-TW"), (CN, "zh-CN"), ("これは日本語で書かれた文章です。", "ja"),
])
def test_chinese_script_votes_and_japanese(text, code):
    assert language.detect(text) == code
    assert language.vote([text] * 600) == code
    assert language.target_script(code).search(text)


def test_chinese_requires_evidence_or_explicit_source(tmp_path):
    for sample in ("今天我和你一起去公司", TW + CN):
        with pytest.raises(ValueError, match="--from"):
            language.detect(sample)
    assert language.vote([CN] * 200 + [TW] * 400) == "zh-TW"
    path = tmp_path / "unknown.txt"
    path.write_text("今天晚上一起吃飯", "utf8")
    args = cli.arguments([str(path), "--from", "zh-TW", "--to", "zh-CN"])
    assert (args.source, args.to) == ("zh-TW", "zh-CN")


def _track(ids, dialogue):
    rows = []
    for n, label in enumerate(ids):
        rows.extend([label, f"00:00:0{n},000 --> 00:00:0{n+1},000", dialogue, "21", ""])
    return rows


@pytest.mark.parametrize("failure", [None, "misaligned", "duplicate", "unchanged"])
def test_single_upload_preserves_dialogue_and_only_restores_source_ids(
        tmp_path, monkeypatch, failure):
    ids = ["021", "22", "23", "24"]
    original = _track(ids, TW)
    src = tmp_path / "subtitles.srt"
    src.write_bytes("\r\n".join(original).encode("utf-8-sig"))
    before = src.read_bytes()
    output = tmp_path / "subtitles-TRANS-he.srt"
    output.write_bytes(b"keep previous output")
    calls = []

    class Fake:
        def document(self, upload, download, source, target, ui):
            calls.append((source, target))
            doc = Document(upload)
            assert [p.text for p in doc.paragraphs] == original
            returned = _track(NAMES, "<i>עשרים ואחת</i>")
            if failure == "misaligned":
                returned[1], returned[6] = returned[6], returned[1]
            elif failure == "duplicate":
                returned[5] = "021"
            elif failure == "unchanged":
                returned = _track(NAMES, TW)
            for p, value in zip(doc.paragraphs, returned, strict=True):
                p.text = value
            doc.save(download)

    @contextmanager
    def session(*args, **kwargs):
        yield Fake()

    monkeypatch.setattr(cli, "chromium", session)
    rc = cli.main([str(src), "--to", "he", "--overwrite"])
    assert calls == [("zh-TW", "he")]
    assert src.read_bytes() == before
    assert not list(tmp_path.glob(".trans-*"))
    if failure:
        assert rc == 1 and output.read_bytes() == b"keep previous output"
    else:
        expected = _track(ids, "<i>עשרים ואחת</i>")
        assert rc == 0
        assert output.read_bytes() == "\r\n".join(expected).encode("utf-8-sig")


@pytest.mark.parametrize("change", ["missing", "merged", "empty", "separator", "bad_id",
                                    "mixed_id", "duplicate_time", "added_time", "reordered"])
def test_never_repair_ambiguous_or_invalid_structure(change):
    original = _track(["21", "22", "23", "24"], TW)
    rows = _track(NAMES, "שורת דיאלוג")
    if change == "missing":
        del rows[:5]
    elif change == "merged":
        rows[2:4] = ["טקסט מאוחד"]
    elif change == "empty":
        rows[2] = ""
    elif change == "separator":
        rows[4] = "חדש"
    elif change == "bad_id":
        rows[5] = "23"
    elif change == "mixed_id":
        rows[5] = "מזהה 22"
    elif change == "duplicate_time":
        rows[6] = original[6] = original[1]
    elif change == "added_time":
        rows[3] = rows[6]
    elif change == "reordered":
        rows[:10] = rows[5:10] + rows[:5]
    untouched = rows.copy()
    with pytest.raises(ValueError):
        documents._align_srt(original, rows, "zh-TW", "he")
    assert rows == untouched


def test_no_id_and_number_only_dialogue_are_not_headers():
    timing = "00:00:03,000 --> 00:00:04,000"
    original = [timing, TW, "21", "", "035", "00:00:07,000 --> 00:00:08,000", TW]
    rows = [timing, "שלום", "עשרים ואחת", "", "035", original[5], "שלום"]
    assert documents._align_srt(original, rows, "zh-TW", "he") == 0
    assert rows[2] == "עשרים ואחת" and rows[4] == "035"
