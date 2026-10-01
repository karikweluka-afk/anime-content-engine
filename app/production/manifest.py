from dataclasses import dataclass,field,asdict
from typing import Any
@dataclass
class ProductionManifest:
    content_id:str; state:str; narration:str=''; audio_path:str|None=None; subtitle_path:str|None=None; visual_paths:list[str]=field(default_factory=list); video_path:str|None=None; metadata:dict[str,Any]=field(default_factory=dict); qa:dict[str,Any]=field(default_factory=dict)
    def to_dict(self): return asdict(self)
