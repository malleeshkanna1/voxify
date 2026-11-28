from datetime import timedelta

import srt


def segments_to_srt(segments: list[dict]) -> str:
    subtitles = []
    for index, segment in enumerate(segments, start=1):
        start = max(0.0, float(segment.get("start", 0.0)))
        end = max(start, float(segment.get("end", start)))
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        subtitles.append(
            srt.Subtitle(
                index=index,
                start=timedelta(seconds=start),
                end=timedelta(seconds=end),
                content=text,
            )
        )
    return srt.compose(subtitles)
