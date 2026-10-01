from app.providers.music.http_music import HTTPMusicAdapter


def test_hosted_music_adapter_is_provider_neutral():
    adapter = HTTPMusicAdapter('music-a', 'https://example.invalid', generate_path='/generate')
    assert adapter.provider_id == 'music-a'
    assert adapter.generate_path == '/generate'
