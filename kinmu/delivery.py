"""Prepare a set of output files before replacing any existing reports."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


def _same(a: Path, b: Path) -> bool:
    return a.resolve() == b.resolve() or (a.exists() and b.exists() and a.samefile(b))


def validate_paths(targets: list[Path], sources: list[Path]) -> None:
    for index, target in enumerate(targets):
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"通常のファイルを出力先に指定してください: {target}")
        if any(_same(target, other) for other in sources + targets[:index]):
            raise ValueError(f"入力と各出力に別のファイルを指定してください: {target}")


@contextmanager
def staged_reports(
    targets: list[Path], sources: list[Path]
) -> Iterator[dict[Path, Path]]:
    """Use sibling staging directories even if reports live on separate disks."""
    validate_paths(targets, sources)
    staged: dict[Path, Path] = {}
    backups: dict[Path, Path] = {}
    with ExitStack() as stack:
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            folder = Path(stack.enter_context(TemporaryDirectory(dir=target.parent, prefix=".kinmu-")))
            staged[target] = folder / ("new" + target.suffix)
        yield staged
        validate_paths(targets, sources)
        for target, prepared in staged.items():
            if not prepared.is_file() or not prepared.stat().st_size:
                raise OSError(f"出力を作成できませんでした: {target}")
            if target.exists():
                backup = prepared.parent / "previous"
                shutil.copy2(target, backup)
                backups[target] = backup
                prepared.chmod(target.stat().st_mode & 0o777)

        published: list[Path] = []
        try:
            for target, prepared in staged.items():
                prepared.replace(target)
                published.append(target)
        except BaseException:
            for target in reversed(published):
                if target in backups:
                    backups[target].replace(target)
                else:
                    target.unlink(missing_ok=True)
            raise
