import hashlib,json,uuid
from pathlib import Path
from app.database import database
class AssetStore:
    def register(self,asset_type,uri,*,license_status="unknown",metadata=None):
        path=Path(uri) if not str(uri).startswith(("http://","https://")) else None
        checksum=None
        if path and path.exists() and path.is_file(): checksum=hashlib.sha256(path.read_bytes()).hexdigest()
        asset_id=str(uuid.uuid4())
        with database.connect() as conn:
            if checksum:
                existing=conn.execute("SELECT id FROM assets WHERE asset_type=? AND checksum=? LIMIT 1",(asset_type,checksum)).fetchone()
                if existing:return existing["id"]
            conn.execute("""INSERT INTO assets(id,asset_type,uri,checksum,license_status,metadata_json,created_at) VALUES (?,?,?,?,?,?,datetime('now'))""",(asset_id,asset_type,str(uri),checksum,license_status,json.dumps(metadata or {})))
        return asset_id
