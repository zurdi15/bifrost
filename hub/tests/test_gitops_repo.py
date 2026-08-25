import asyncio
import subprocess

import pytest

from app.gitops.repo import GitRepo, with_token


def _run(*args, cwd):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def origin(tmp_path):
    """A bare repo with one commit on main, usable as a file:// remote."""
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _run("git", "init", "--bare", "--initial-branch=main", ".", cwd=bare)
    seed = tmp_path / "seed"
    seed.mkdir()
    _run("git", "init", "--initial-branch=main", ".", cwd=seed)
    _run("git", "config", "user.email", "seed@test", cwd=seed)
    _run("git", "config", "user.name", "seed", cwd=seed)
    (seed / "k8s").mkdir()
    (seed / "k8s" / "app.yaml").write_text("image: app:1.0\n")
    _run("git", "add", "-A", cwd=seed)
    _run("git", "commit", "-m", "seed", cwd=seed)
    _run("git", "remote", "add", "origin", str(bare), cwd=seed)
    _run("git", "push", "-u", "origin", "main", cwd=seed)
    return bare, seed


def repo_for(tmp_path, origin_path) -> GitRepo:
    return GitRepo(tmp_path / "clone", f"file://{origin_path}", "main", author="bifrost <b@test>")


def test_ensure_commit_push_and_behind(tmp_path, origin):
    bare, _ = origin
    repo = repo_for(tmp_path, bare)

    async def scenario():
        head0 = await repo.ensure()
        assert repo.behind(head0) == 0

        def edit(r):
            return {"k8s/app.yaml": "image: app:2.0\n"}

        sha, changed = await repo.commit(edit, "bump app", "body")
        assert changed == ["k8s/app.yaml"]
        assert repo.behind(head0) == 1  # origin moved one past the old head
        assert repo.behind(sha) == 0
        # The push reached origin.
        show = subprocess.run(
            ["git", "show", "main:k8s/app.yaml"], cwd=bare, capture_output=True, text=True
        )
        assert show.stdout == "image: app:2.0\n"
        assert await repo.is_ancestor(head0, sha)
        assert not await repo.is_ancestor(sha, head0)

        revert_sha = await repo.revert(sha, "revert bump app")
        text = subprocess.run(
            ["git", "show", "main:k8s/app.yaml"], cwd=bare, capture_output=True, text=True
        ).stdout
        assert text == "image: app:1.0\n"
        assert revert_sha != sha

    asyncio.run(scenario())


def test_commit_retries_on_a_concurrent_push(tmp_path, origin):
    bare, seed = origin
    repo = repo_for(tmp_path, bare)
    calls = {"n": 0}

    async def scenario():
        await repo.ensure()

        def edit(r):
            calls["n"] += 1
            # On the first pass, sneak a commit into origin so our push is
            # rejected and the edit must re-run on fresh content.
            if calls["n"] == 1:
                (seed / "other.txt").write_text("race\n")
                _run("git", "add", "-A", cwd=seed)
                _run("git", "commit", "-m", "race", cwd=seed)
                _run("git", "push", "origin", "main", cwd=seed)
            current = r.read("k8s/app.yaml")
            return {"k8s/app.yaml": current.replace("1.0", "9.9")}

        sha, _ = await repo.commit(edit, "bump to 9.9")
        assert calls["n"] == 2  # re-applied after the rejection
        text = subprocess.run(
            ["git", "show", "main:k8s/app.yaml"], cwd=bare, capture_output=True, text=True
        ).stdout
        assert text == "image: app:9.9\n"
        # The racing commit is still there — we rebased onto it, not over it.
        assert (
            subprocess.run(
                ["git", "cat-file", "-e", "main:other.txt"], cwd=bare, capture_output=True
            ).returncode
            == 0
        )

    asyncio.run(scenario())


def test_token_lives_only_in_the_remote_url():
    url = with_token("https://github.com/o/r.git", "ghp_secret")
    assert url == "https://x-access-token:ghp_secret@github.com/o/r.git"
    # ssh urls are left alone.
    assert with_token("git@github.com:o/r.git", "x") == "git@github.com:o/r.git"


def test_resolve_refuses_paths_outside_the_repo(tmp_path, origin):
    bare, _ = origin
    repo = repo_for(tmp_path, bare)
    asyncio.run(repo.ensure())
    with pytest.raises(ValueError):
        repo.resolve("../escape")
    with pytest.raises(ValueError):
        repo.resolve(".git/config")
    assert repo.read("k8s/app.yaml") == "image: app:1.0\n"
