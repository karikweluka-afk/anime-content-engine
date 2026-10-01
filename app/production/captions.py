import re


def make_caption_segments(text, words_per_segment=7):
    words = re.findall(r"\S+", text)
    segments = []
    for i in range(0, len(words), words_per_segment):
        chunk = words[i:i + words_per_segment]
        segments.append({
            "index": len(segments),
            "text": " ".join(chunk),
        })
    return segments
