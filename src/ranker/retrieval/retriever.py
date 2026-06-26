"""Candidate retrieval for serving from a loaded artifact."""

from __future__ import annotations

from ranker.common.schemas import RequestContext
from ranker.retrieval.artifact import RetrievalArtifact


class Retriever:
    """Looks up a user's stored history, embeds it with the context, and searches the index."""

    def __init__(self, artifact: RetrievalArtifact, history_len: int) -> None:
        """Serve from ``artifact`` using at most ``history_len`` history items."""
        self.artifact = artifact
        self.history_len = history_len

    @property
    def version(self) -> str:
        """Artifact version."""
        return self.artifact.version

    def retrieve(
        self, user_id: str, context: RequestContext, n: int
    ) -> list[tuple[str, float]] | None:
        """Top ``n`` (item_id, cosine) for the user; ``None`` if the user has no history."""
        history = self.artifact.histories.get(user_id)
        if not history:
            return None
        vector = self.artifact.tower.forward(
            history[: self.history_len], context.surface, context.locale, context.device
        )
        items, scores = self.artifact.search(vector, n)
        return list(zip(items, scores, strict=True))
