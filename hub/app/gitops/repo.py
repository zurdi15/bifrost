"""A clone of the GitOps repo the hub commits to. The hub never holds local
state: every ensure() resets to origin/<branch>, every commit is pushed at
once, and a push rejected as non-fast-forward re-applies the edit on fresh
content. The token lives only in the clone's remote URL, never on a command
line, never in a log."""

import asyncio
import contextlib
import logging
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger("bifrost.gitops")

ANCESTRY_DEPTH = 500
PUSH_ATTEMPTS = 3

# path → new content; None deletes the file.
Edit = Callable[["GitRepo"], dict[str, str | None]]


class GitError(RuntimeError):
    pass


def with_token(url: str, token: str) -> str:
    """https://host/… → https://x-access-token:<token>@host/…"""
    if token and url.startswith("https://"):
        return "https://x-access-token:" + token + "@" + url[len("https://") :]
    return url


def redact(text: str, token: str) -> str:
    return text.replace(token, "***") if token else text


class GitRepo:
    def __init__(
        self,
        path: Path,
        url: str,
        branch: str = "main",
        *,
        token: str = "",
        ssh_key: Path | None = None,
        author: str = "bifrost <bifrost@localhost>",
    ) -> None:
        self.path = path
        self.url = url
        self.branch = branch
        self.token = token
        self.ssh_key = ssh_key
        self.author = author
        self._head: str | None = None
        # origin/<branch> and its ancestors, newest first, refreshed by ensure():
        # behind() answers from here without a subprocess.
        self._ancestry: list[str] = []

    # ── plumbing ────────────────────────────────────────────────────────

    def _env(self) -> dict[str, str]:
        env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C",
        }
        if self.ssh_key is not None:
            env["GIT_SSH_COMMAND"] = (
                f"ssh -i {self.ssh_key} -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"
            )
        return env

    async def _git(self, *args: str, cwd: Path | None = None, ok_codes: tuple = (0,)) -> str:
        name, _, email = self.author.partition("<")
        process = await asyncio.create_subprocess_exec(
            "git",
            "-c",
            "safe.directory=*",
            "-c",
            f"user.name={name.strip() or 'bifrost'}",
            "-c",
            f"user.email={email.rstrip('>').strip() or 'bifrost@localhost'}",
            *args,
            cwd=str(cwd or self.path),
            env=self._env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await process.communicate()
        if process.returncode not in ok_codes:
            message = redact((err or out).decode(errors="replace").strip(), self.token)
            raise GitError(f"git {args[0]}: {message[:400]}")
        return out.decode(errors="replace")

    @property
    def remote_url(self) -> str:
        return with_token(self.url, self.token)

    @property
    def head_cached(self) -> str | None:
        return self._head

    # ── sync with origin ─────────────────────────────────────────────────

    async def ensure(self) -> str:
        """Clone or reset to origin/<branch>; returns its sha."""
        if not (self.path / ".git").is_dir():
            if self.path.exists():
                shutil.rmtree(self.path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            await self._git(
                "clone",
                "--quiet",
                "--branch",
                self.branch,
                "--single-branch",
                self.remote_url,
                str(self.path),
                cwd=self.path.parent,
            )
        else:
            await self._git("remote", "set-url", "origin", self.remote_url)
            await self._git("fetch", "--quiet", "origin", self.branch)
        await self._git("reset", "--quiet", "--hard", f"origin/{self.branch}")
        await self._git("clean", "--quiet", "-fd")
        listing = await self._git(
            "rev-list", f"--max-count={ANCESTRY_DEPTH}", f"origin/{self.branch}"
        )
        self._ancestry = listing.split()
        self._head = self._ancestry[0] if self._ancestry else None
        return self._head or ""

    async def head(self) -> str:
        return (await self._git("rev-parse", "HEAD")).strip()

    def behind(self, sha: str | None) -> int | None:
        """Commits between `sha` and origin/<branch>; None when sha is not a
        known ancestor (unfetched, or a local commit on that host)."""
        if not sha:
            return None
        for index, candidate in enumerate(self._ancestry):
            if candidate.startswith(sha):
                return index
        return None

    async def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        if not ancestor or not descendant:
            return False
        if ancestor == descendant:
            return True
        code = await self._exit_code("merge-base", "--is-ancestor", ancestor, descendant)
        if code == 128:
            # An unknown sha: origin may have moved since the last fetch.
            with contextlib.suppress(GitError):
                await self._git("fetch", "--quiet", "origin", self.branch)
            code = await self._exit_code("merge-base", "--is-ancestor", ancestor, descendant)
        return code == 0

    async def _exit_code(self, *args: str) -> int:
        process = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=str(self.path),
            env=self._env(),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        return await process.wait()

    # ── reading the working tree ─────────────────────────────────────────

    def resolve(self, rel: str) -> Path:
        """Absolute path of a repo file; refuses anything outside the clone
        and the .git directory."""
        root = self.path.resolve()
        target = (root / rel).resolve()
        if (
            target == root / ".git"
            or (root / ".git") in target.parents
            or root
            not in (
                target,
                *target.parents,
            )
        ):
            raise ValueError(f"path {rel!r} is outside the repo")
        return target

    def exists(self, rel: str) -> bool:
        try:
            return self.resolve(rel).exists()
        except ValueError:
            return False

    def read(self, rel: str) -> str:
        return self.resolve(rel).read_text()

    def ls(self, rel: str) -> list[str]:
        folder = self.resolve(rel)
        if not folder.is_dir():
            return []
        return sorted(
            str(p.relative_to(self.path.resolve()))
            for p in folder.iterdir()
            if p.is_file() and not p.name.startswith(".")
        )

    def glob(self, pattern: str) -> list[str]:
        root = self.path.resolve()
        return sorted(
            str(p.relative_to(root))
            for p in root.glob(pattern)
            if p.is_file() and ".git" not in p.relative_to(root).parts
        )

    # ── writing ──────────────────────────────────────────────────────────

    async def commit(
        self,
        edit: Edit,
        message: "str | Callable[[], str]",
        body: str = "",
        attempts: int = PUSH_ATTEMPTS,
    ) -> tuple[str, list[str]]:
        """Apply `edit` (path → new content, None = delete) on a fresh
        checkout, commit, push.
        A push rejected because origin moved re-runs the edit on the new
        content — the caller's intent, not its bytes, is what gets retried.
        `message` may be a callable, resolved after the edit so it can name
        what actually changed."""
        last_error: GitError | None = None
        for _attempt in range(attempts):
            await self.ensure()
            files = edit(self)
            if not files:
                raise ValueError("nothing to change")
            for rel, content in files.items():
                path = self.resolve(rel)
                if content is None:
                    path.unlink(missing_ok=True)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
            await self._git("add", "--all", "--", *files)
            if not (await self._git("status", "--porcelain")).strip():
                raise ValueError("the repo already says that — nothing to commit")
            text = message() if callable(message) else message
            args = ["commit", "--quiet", "-m", text]
            if body:
                args += ["-m", body]
            await self._git(*args, "--author", self.author)
            sha = await self.head()
            try:
                await self._git("push", "--quiet", "origin", f"HEAD:{self.branch}")
            except GitError as exc:
                last_error = exc
                if not _rejected(exc):
                    raise
                logger.info("push rejected (origin moved), retrying the edit")
                continue
            self._ancestry.insert(0, sha)
            self._head = sha
            return sha, sorted(files)
        raise GitError(f"push kept failing: {last_error}")

    async def revert(
        self, sha: str, message: str, body: str = "", attempts: int = PUSH_ATTEMPTS
    ) -> str:
        last_error: GitError | None = None
        for _attempt in range(attempts):
            await self.ensure()
            try:
                await self._git("revert", "--no-edit", sha)
            except GitError as exc:
                with contextlib.suppress(GitError):
                    await self._git("revert", "--abort")
                raise GitError(f"cannot revert {sha[:7]}: {exc}") from exc
            args = ["commit", "--quiet", "--amend", "-m", message]
            if body:
                args += ["-m", body]
            await self._git(*args, "--author", self.author)
            new_sha = await self.head()
            try:
                await self._git("push", "--quiet", "origin", f"HEAD:{self.branch}")
            except GitError as exc:
                last_error = exc
                if not _rejected(exc):
                    raise
                continue
            self._ancestry.insert(0, new_sha)
            self._head = new_sha
            return new_sha
        raise GitError(f"push kept failing: {last_error}")

    async def log(self, rel: str | None = None, limit: int = 20) -> list[dict]:
        args = ["log", f"--max-count={limit}", "--format=%H%x1f%ct%x1f%an%x1f%s"]
        if rel:
            args += ["--", rel]
        out = await self._git(*args)
        entries = []
        for line in out.splitlines():
            parts = line.split("\x1f")
            if len(parts) != 4:
                continue
            entries.append(
                {"sha": parts[0], "ts": int(parts[1]), "author": parts[2], "message": parts[3]}
            )
        return entries

    async def show(self, sha: str) -> dict | None:
        try:
            out = await self._git("show", "--no-patch", "--format=%H%x1f%ct%x1f%an%x1f%s", sha)
        except GitError:
            return None
        parts = out.strip().split("\x1f")
        if len(parts) != 4:
            return None
        return {"sha": parts[0], "ts": int(parts[1]), "author": parts[2], "message": parts[3]}


def _rejected(exc: GitError) -> bool:
    text = str(exc).lower()
    return "rejected" in text or "fetch first" in text or "non-fast-forward" in text


def now_ts() -> int:
    return int(time.time())
