from services.beauty_service import score, _seconds

def test_duration_parser():
    assert _seconds("PT1M") == 60
    assert _seconds("PT1H2M3S") == 3723

def test_interest_and_seen_affect_score():
    video={"video_id":"v1","interest_tags":["skincare"],"age_groups":["40s"],"published_at":"2099-01-01T00:00:00+00:00","view_count":1000}
    assert score(video,"40s",{"skincare"},set()) > score(video,"20s",{"hair"},{"v1"})
