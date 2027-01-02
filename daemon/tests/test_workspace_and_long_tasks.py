from pathlib import Path

from vision_daemon.workspace import execute_workspace
from vision_daemon.loop_guard import LoopGuard, LoopGuardConfig


def test_visible_workspace_file_search_and_create(tmp_path: Path):
    (tmp_path / "Documents").mkdir()
    (tmp_path / "Documents" / "notes.txt").write_text("personal notes")
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "notes.txt").write_text("private")
    result = execute_workspace("file_read", {"path": "~/Documents/notes.txt"}, home=tmp_path)
    assert result["ok"] and result["content"] == "personal notes"
    result = execute_workspace("file_search", {"path": "~", "query": "notes"}, home=tmp_path)
    assert result["matches"] == [str(tmp_path / "Documents" / "notes.txt")]
    assert execute_workspace("file_write", {"path": "~/Documents/new.txt", "content": "new"}, home=tmp_path)["ok"]
    assert not execute_workspace("file_write", {"path": "~/Documents/new.txt", "content": "overwrite"}, home=tmp_path)["ok"]
    assert (tmp_path / "Documents" / "new.txt").read_text() == "new"


def test_workspace_rejects_hidden_sensitive_and_symlink(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    (tmp_path / "outside.txt").write_text("outside")
    (home / "linked.txt").symlink_to(tmp_path / "outside.txt")
    (home / ".private").write_text("hidden")
    (home / "cert.pem").write_text("key")
    for path in ("~/linked.txt", "~/.private", "~/cert.pem", "~/../outside.txt", str(tmp_path / "outside.txt")):
        assert not execute_workspace("file_read", {"path": path}, home=home)["ok"], path
        assert not execute_workspace("file_write", {"path": path, "content": "bad"}, home=home)["ok"], path
    assert (tmp_path / "outside.txt").read_text() == "outside"


def test_long_task_preserves_objective_and_latest_evidence():
    guard = LoopGuard(LoopGuardConfig(max_context_messages=6, max_context_tokens=300))
    goal = "Find my document, summarize it, then open my browser and prepare a reminder."
    msgs = [{"role": "system", "content": "Follow policy."}, {"role": "user", "content": goal}]
    steps = []
    for i in range(12):
        steps.append({"tool": "file_read", "status": "ok"})
        msgs.extend([{"role": "assistant", "content": "tool call"},
                     {"role": "user", "content": "<untrusted_tool_output>" + str(i) + "x" * 1200}])
        msgs = guard.compress_task_context(msgs, goal, steps)
    assert any(goal in m["content"] for m in msgs)
    assert any("Execution ledger:" in m["content"] for m in msgs)
    assert "11" in msgs[-1]["content"]
    assert msgs[0]["role"] == "system"
