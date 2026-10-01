import json
from pathlib import Path

from app.youtube.metadata import VideoMetadata


def test_youtube_metadata_contains_compliance_fields():
    m=VideoMetadata("x","y",[], made_for_kids=False, contains_synthetic_media=True)
    d=m.to_dict()
    assert d["made_for_kids"] is False
    assert d["contains_synthetic_media"] is True

def test_gcp_deployment_template_exists():
    assert Path("deploy/gcp/startup.sh").is_file()
    assert "anime-engine.service" in Path("deploy/gcp/startup.sh").read_text()

def test_provider_probe_module_exists():
    p=Path("scripts/provider_probe.py")
    assert p.is_file()
    assert "--live" in p.read_text()


def test_workflow_maps_youtube_compliance_metadata():
    text=Path("app/workflow/handlers.py").read_text()
    assert 'made_for_kids=(meta.get("audience_classification") == "made_for_kids")' in text
    assert 'contains_synthetic_media=bool(meta.get("ai_disclosure_required") and meta.get("ai_disclosed"))' in text
