from scripts.audit_music import compare


def test_mismatch_and_ambiguous_archive_candidates():
    rows = [
        {"id": 303, "performer": "ARO", "title": "Қимастық жыры", "duration_sec": 255},
        {"id": 4, "performer": "Band", "title": "Song", "duration_sec": 210},
        {"id": 5, "performer": "Band", "title": "Two", "duration_sec": 180},
    ]
    posts = {
        309: (None, None, 255, "Aaron Smith — Dancing"),
        11: ("Band", "Song", 210, "#qzimport"),
        12: (None, None, 210, "Band — Song"),
        13: ("Band", "Two/@channel", 180, ""),
        14: ("Band", "Two", 200, ""),
    }
    result = compare(rows, posts)
    assert result["counts"] == {"missing": 1, "ambiguous": 1, "matched": 1}
    assert result["unpaired_archive_posts"] == [14, 309]
    assert result["review"][0]["archive_candidates"] == []
    assert result["review"][1]["archive_candidates"] == [11, 12]
