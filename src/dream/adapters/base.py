"""The interface of a source adapter.

An adapter reads one source (for example the ``memory/`` folder, the Git
history or the store of one coding agent) and returns normalized records.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from dream.config import Config
from dream.records import Coverage, Record
from dream.repo_identity import RepoIdentity


@dataclass(frozen=True)
class SourceContext:
    """The input of one ``collect`` call.

    ``repo`` is the identity of the local clone. ``config`` is the
    configuration in effect. ``home`` is the home directory that contains the
    agent stores. ``watermark`` is the value that this source returned in the
    last dream that completed, or ``None`` when there is no such dream.
    """

    repo: RepoIdentity
    config: Config
    home: Path
    watermark: str | None = None

    def __post_init__(self) -> None:
        # Path.root is the filesystem root, not the repository directory.
        if not isinstance(getattr(self.repo, "root", None), Path):
            raise TypeError("SourceContext requires a RepoIdentity. Resolve the repository first.")


class SourceAdapter(ABC):
    """Read one source and return normalized records.

    An adapter is read-only. It never writes, moves or deletes a file in the
    repository, in an agent store or in a different location. It does not
    change the state store: the caller saves the new watermark.

    An adapter takes the home directory from ``context.home``. It never calls
    ``Path.home()`` and never reads a home environment variable, so that a
    test can use a temporary directory.

    An adapter never raises for bad source data. For data that it cannot read
    or does not know, it returns a coverage report with the status ``partial``
    or ``failed`` and a reason.
    """

    #: The adapter name. It is the ``source`` value of each record and of the coverage report.
    name: str = ""

    @abstractmethod
    def collect(self, context: SourceContext) -> tuple[list[Record], Coverage, str | None]:
        """Return ``(records, coverage, new_watermark)``.

        ``new_watermark`` is the value to give in ``context.watermark`` of the
        next dream. Return ``context.watermark`` again when nothing changed.
        The caller saves it only after the dream completes.
        """
