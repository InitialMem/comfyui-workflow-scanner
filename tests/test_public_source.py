import shutil
import subprocess
import sys
from pathlib import Path


EXPORTER = Path(__file__).resolve().parents[1] / "tools/export_public_source.py"


def git(directory, *args):
    return subprocess.check_output(
        ["git", "-C", directory, "-c", "user.name=Internal Developer",
         "-c", "user.email=private@example.invalid", "-c", "commit.gpgSign=false", *args],
        text=True,
    ).strip()


def test_export_creates_a_standalone_repository_from_committed_public_files(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "--template=")
    (source / "tools").mkdir()
    shutil.copy(EXPORTER, source / "tools")
    (source / "README.md").write_text("private draft\n", encoding="utf-8")
    git(source, "add", ".")
    git(source, "commit", "-m", "Internal draft")
    for name, body in {
        "README.md": "Public readme\n",
        "src/comfyui_workflow_scanner/scanner.py": "# source\n",
        "tests/test_scanner.py": "# tests\n",
        "uv.lock": "# dependencies\n",
        ".scratch/tasks.md": "Private work item\n",
        "docs/agents/domain.md": "Private agent notes\n",
        "src/comfyui_workflow_scanner/settings.json": "Private user settings\n",
        "tests/cache/test_cached.py": "Private cache\n",
    }.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    git(source, "add", "--force", ".")
    git(source, "commit", "-m", "Private release preparation")
    head = git(source, "rev-parse", "HEAD")
    (source / "README.md").write_text("local edit\n", encoding="utf-8")
    destination = tmp_path / "public"

    subprocess.run([sys.executable, source / "tools/export_public_source.py", destination], check=True)

    assert set(git(destination, "ls-tree", "-r", "--name-only", "HEAD").splitlines()) == {
        "README.md", "src/comfyui_workflow_scanner/scanner.py", "tests/test_scanner.py",
        "tools/export_public_source.py", "uv.lock",
    }
    assert git(destination, "show", "HEAD:README.md") == "Public readme"
    assert git(destination, "rev-list", "--count", "--all") == "1"
    assert git(destination, "log", "--format=%s%n%ae") == (
        "Initial public source snapshot\ncontributors@workflow-scanner.invalid"
    )
    assert git(destination, "status", "--porcelain") == ""
    assert git(source, "rev-parse", "HEAD") == head
    assert git(source, "rev-list", "--count", "--all") == "2"
    assert (source / "README.md").read_text(encoding="utf-8") == "local edit\n"
