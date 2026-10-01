def _timestamp(seconds):
    total_ms=max(0,int(round(float(seconds)*1000)))
    h, rem=divmod(total_ms,3600000); m,rem=divmod(rem,60000); s,ms=divmod(rem,1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

def make_srt(segments):
    lines=[]
    for i,segment in enumerate(segments,1):
        lines.extend([str(i),f"{_timestamp(segment['start'])} --> {_timestamp(segment['end'])}",segment['text'].strip(),""])
    return "\n".join(lines)

def timed_segments(caption_segments,total_seconds):
    if not caption_segments:return []
    duration=total_seconds/len(caption_segments)
    return [{"text":seg["text"],"start":i*duration,"end":(i+1)*duration} for i,seg in enumerate(caption_segments)]
