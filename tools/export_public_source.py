"""Export the public files of a local Git commit into a standalone repository."""

import argparse
import io
import os
from pathlib import Path, PurePosixPath
import subprocess
import tempfile
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_FILES = {
    ".gitignore",
    ".python-version",
    "GLOSSARY.md",
    "LICENSE",
    "README.md",
    "README.en.md",
    "docs/assets/gallery.png",
    "docs/build.md",
    "docs/gallery-benchmark.md",
    "docs/portable-use.md",
    "docs/scan-samples.md",
    "pyproject.toml",
    "tools/benchmark_gallery.py",
    "tools/build_portable.py",
    "tools/check_portable.py",
    "tools/desktop.py",
    "tools/export_public_source.py",
    "tools/portable_hooks/hook-PIL.Image.py",
    "uv.lock",
}
PUBLIC_DIRECTORIES = {
    "src/comfyui_workflow_scanner": ".py",
    "tests": ".py",
    "licenses": ".txt",
}


def public_file(name):
    path = PurePosixPath(name)
    return name in PUBLIC_FILES or path.suffix == PUBLIC_DIRECTORIES.get(path.parent.as_posix())


def git(directory, *args, env=None):
    return subprocess.check_output(["git", "-C", directory, *args], env=env)


def export(destination, ref):
    if destination.exists():
        raise ValueError(f"Destination already exists: {destination}")

    commit = git(ROOT, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()
    entries = git(ROOT, "ls-tree", "-r", "-z", commit).decode().split("\0")[:-1]
    files = []
    for entry in entries:
        metadata, name = entry.split("\t", 1)
        if public_file(name):
            if metadata.split()[0] not in {"100644", "100755"}:
                raise ValueError(f"Public path must be a regular file: {name}")
            files.append(name)
    if not files:
        raise ValueError(f"No public files at {ref}")

    data = git(ROOT, "--literal-pathspecs", "archive", "--format=zip", commit, "--", *files)
    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    git_env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staging = Path(temp) / "source"
        staging.mkdir()
        with ZipFile(io.BytesIO(data)) as archive:
            for name in files:
                archive.extract(name, staging)
        git(staging, "init", "--quiet", "--initial-branch=main", "--template=", env=git_env)
        git(staging, "add", "--force", "--all", env=git_env)
        git(staging, "-c", "user.name=ComfyUI Workflow Scanner contributors",
            "-c", "user.email=contributors@workflow-scanner.invalid", "commit", "--quiet",
            "-m", "Initial public source snapshot", env=git_env)
        staging.rename(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new directory under an existing parent")
    parser.add_argument("--ref", default="HEAD", help="local source commit or ref (default: HEAD)")
    args = parser.parse_args()
    try:
        export(args.destination.resolve(), args.ref)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Public source export failed: {error}\n")


if __name__ == "__main__":
    main()
