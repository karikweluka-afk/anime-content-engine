from dataclasses import dataclass
from datetime import datetime,timezone
@dataclass
class UsageEvent:
    provider_id:str; capability:str; units:float=1; success:bool=True; error:str|None=None; timestamp:str=''
    def __post_init__(self):
        if not self.timestamp:self.timestamp=datetime.now(timezone.utc).isoformat()
