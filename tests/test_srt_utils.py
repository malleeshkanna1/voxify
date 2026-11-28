from app.shared.subtitles.srt import segments_to_srt


def test_segments_to_srt_preserves_text_and_timestamps():
    result = segments_to_srt([
        {"start": 1.2, "end": 3.5, "text": " Hello there "},
    ])

    assert "00:00:01,200 --> 00:00:03,500" in result
    assert "Hello there" in result
