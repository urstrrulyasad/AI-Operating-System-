from vision_voice.task_commands import parse_interruption


def test_stop_grammar():
    for text in ("cancel", "stop", "Stop the current execution!", "abort current task", "stop working"):
        assert parse_interruption(text) == (True, "")
    assert parse_interruption("stop current task and open IntelliJ") == (True, "open IntelliJ")
    assert parse_interruption("cancel and then start new task: open files") == (True, "open files")


def test_distinguishes_privacy_and_regular_actions():
    for text in ("stop listening", "go to sleep", "stop Spotify", "open calculator", "cancel my subscription"):
        assert parse_interruption(text) == (False, text)


def test_malformed_voice_task_responses_do_not_raise():
    import httpx
    from vision_voice.task_commands import submission_result, finished_task_result
    assert submission_result(httpx.Response(502, text="<html>proxy error</html>"))[0] is None
    assert submission_result(httpx.Response(202, text="not json"))[0] is None
    assert submission_result(httpx.Response(202, json={"task_id": []}))[0] is None
    assert submission_result(httpx.Response(202, json={"task_id": "a" * 32}))[0] == "a" * 32
    assert submission_result(httpx.Response(409, json={"detail": "A task is running."}))[1] == "A task is running."
    assert finished_task_result(httpx.Response(200, text="not JSON")) is None
    assert finished_task_result(httpx.Response(200, json={"state": "finished", "result": []})) is None
    assert finished_task_result(httpx.Response(200, json={"state": "finished", "result": {"task_status": "cancelled"}})) == {"task_status": "cancelled"}


def test_cancel_requires_explicit_acknowledgement():
    import httpx
    from vision_voice.task_commands import cancel_acknowledged
    assert cancel_acknowledged(httpx.Response(200, json={"ok": True}))
    assert not cancel_acknowledged(httpx.Response(200, text="<html>proxy</html>"))
    assert not cancel_acknowledged(httpx.Response(200, json={"ok": False}))
    assert not cancel_acknowledged(httpx.Response(503, json={"ok": True}))
