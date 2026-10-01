from dataclasses import dataclass,field
from datetime import datetime
from typing import Any
@dataclass
class ReleaseEvent:
    source:str; external_id:str; medium:str; series_id:str; series_title:str; event_type:str
    number:int|float|None; title:str|None; url:str|None; published_at:datetime|None
    metadata:dict[str,Any]=field(default_factory=dict)
    def dedupe_key(self):
        number="" if self.number is None else str(self.number).rstrip('0').rstrip('.') if isinstance(self.number,float) else str(self.number)
        return f"{self.medium}:{self.series_id}:{self.event_type}:{number}"
