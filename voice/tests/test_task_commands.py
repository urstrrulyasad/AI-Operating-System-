from vision_voice.task_commands import parse_interruption


def test_stop_grammar():
    for text in ("cancel", "stop", "Stop the current execution!", "abort current task", "stop working"):
        assert parse_interruption(text) == (True, "")
    assert parse_interruption("stop current task and open IntelliJ") == (True, "open IntelliJ")
    assert parse_interruption("cancel and then start new task: open files") == (True, "open files")


def test_distinguishes_privacy_and_regular_actions():
    for text in ("stop listening", "go to sleep", "stop Spotify", "open calculator", "cancel my subscription"):
        assert parse_interruption(text) == (False, text)
