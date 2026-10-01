import pytest
from app.production.pipeline import PipelineItem,ProductionPipeline
from app.production.state import ProductionState
def test_valid_transition():
    x=PipelineItem('x'); ProductionPipeline().transition(x,ProductionState.RESEARCHED); assert x.state==ProductionState.RESEARCHED
def test_invalid_transition():
    x=PipelineItem('x')
    with pytest.raises(ValueError): ProductionPipeline().transition(x,ProductionState.PUBLISHED)
