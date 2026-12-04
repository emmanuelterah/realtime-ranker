"""Candidate retrieval for serving from a loaded artifact."""

from __future__ import annotations

from collections.abc import Sequence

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

    def history_items(self, user_id: str) -> list[str]:
        """The user's stored history as item ids, most recent first."""
        tokens = self.artifact.tower.items.tokens
        return [tokens[i - 1] for i in self.artifact.histories.get(user_id) or [] if i > 0]

    def retrieve(
        self,
        user_id: str,
        context: RequestContext,
        n: int,
        history_items: Sequence[str] | None = None,
    ) -> list[tuple[str, float]] | None:
        """Top ``n`` (item_id, cosine) from ``history_items`` (most recent first) or, if not
        given, the stored history; ``None`` if there is no usable history."""
        if history_items is None:
            history = list(self.artifact.histories.get(user_id) or [])
        else:
            history = self.artifact.tower.encode_history(history_items)
        if not history:
            return None
        vector = self.artifact.tower.forward(
            history[: self.history_len], context.surface, context.locale, context.device
        )
        items, scores = self.artifact.search(vector, n)
        return list(zip(items, scores, strict=True))
