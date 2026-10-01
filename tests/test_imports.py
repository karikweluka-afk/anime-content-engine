def test_project_imports():
    from app.main import app
    from app.database.database import initialize
    from app.providers.base import Provider
    assert app.title == "Anime Content Engine"
    assert callable(initialize)
