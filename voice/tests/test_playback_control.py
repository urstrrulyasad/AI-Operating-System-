import httpx
import pytest
from vision_voice.main import _playback_stopped


@pytest.mark.parametrize("payload,stop", [
    ({"muted":False,"playback_id":"f"*32},False),
    ({"muted":True,"playback_id":"f"*32},True),
    ({"muted":False,"playback_id":None},True),
    ({"muted":False,"playback_id":"a"*32},True),
    ({"muted":False},True),
    ({"playback_id":"f"*32},True),
    ([],True),
])
def test_current_playback_only(payload,stop):
    def respond(request):
        return httpx.Response(200,json=payload)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert _playback_stopped("http://127.0.0.1:8765",client,"f"*32) is stop


def test_offline_stops_playback():
    def offline(request):
        raise httpx.ReadTimeout("offline")
    with httpx.Client(transport=httpx.MockTransport(offline)) as client:
        assert _playback_stopped("http://127.0.0.1:8765",client,"f"*32)
