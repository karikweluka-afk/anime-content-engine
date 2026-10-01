from dataclasses import dataclass
from datetime import datetime, timezone
from app.database import database
from app.production.state import ProductionState, can_transition

@dataclass
class PipelineItem:
    content_id: str
    state: ProductionState = ProductionState.PLANNED

class ProductionPipeline:
    def load(self, content_id, default_type="short"):
        with database.connect() as conn:
            row=conn.execute("SELECT status FROM content_items WHERE id=?",(content_id,)).fetchone()
            if row: return PipelineItem(content_id,ProductionState(row["status"]))
            now=datetime.now(timezone.utc).isoformat()
            conn.execute("INSERT INTO content_items(id,type,status,created_at,updated_at) VALUES (?,?,?,?,?)",(content_id,default_type,ProductionState.PLANNED.value,now,now))
            return PipelineItem(content_id)
    def transition(self,item,new_state):
        new_state=ProductionState(new_state)
        now=datetime.now(timezone.utc).isoformat()
        with database.connect() as conn:
            row=conn.execute("SELECT status FROM content_items WHERE id=?",(item.content_id,)).fetchone()
            if row is None:
                conn.execute("INSERT INTO content_items(id,type,status,created_at,updated_at) VALUES (?,?,?,?,?)",(item.content_id,"short",item.state.value,now,now))
            else:
                persisted=ProductionState(row["status"])
                if persisted != item.state:
                    item.state=persisted
                if item.state == new_state:
                    return item
            if not can_transition(item.state,new_state):
                raise ValueError(f"Invalid production transition: {item.state} -> {new_state}")
            cur=conn.execute("UPDATE content_items SET status=?,updated_at=? WHERE id=? AND status=?",(new_state.value,now,item.content_id,item.state.value))
            if cur.rowcount!=1: raise RuntimeError(f"Production state changed concurrently for {item.content_id}")
        item.state=new_state
        return item
