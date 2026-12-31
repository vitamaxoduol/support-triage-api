"""Turn text into vectors, so texts with a similar meaning can be found."""

from collections.abc import Sequence
from typing import Protocol

from google.genai import types

from support_triage.providers.base import TriageError
from support_triage.providers.gemini import connect

EMBEDDING_MODEL = "gemini-embedding-2"
DIMENSIONS = 768

Vector = list[float]


class EmbeddingProvider(Protocol):
    model: str

    def embed_documents(self, documents: Sequence[tuple[str, str]]) -> list[Vector]:
        """Embed (title, text) pairs."""

    def embed_queries(self, queries: Sequence[str]) -> list[Vector]: ...


class GeminiEmbedder:
    model = EMBEDDING_MODEL

    # This model reads the task from these text formats. It rejects task_type.
    def embed_documents(self, documents: Sequence[tuple[str, str]]) -> list[Vector]:
        return self._embed([f"title: {title} | text: {text}" for title, text in documents])

    def embed_queries(self, queries: Sequence[str]) -> list[Vector]:
        return self._embed([f"task: search result | query: {query}" for query in queries])

    def _embed(self, texts: Sequence[str]) -> list[Vector]:
        with connect() as client:
            response = client.models.embed_content(
                model=self.model,
                # One Content each. A plain list of strings returns one merged vector.
                contents=[types.Content(parts=[types.Part(text=text)]) for text in texts],
                config=types.EmbedContentConfig(output_dimensionality=DIMENSIONS),
            )
        vectors = [list(item.values or []) for item in response.embeddings or []]
        if len(vectors) != len(texts) or any(len(vector) != DIMENSIONS for vector in vectors):
            raise TriageError(502, "Gemini returned invalid embeddings.")
        return vectors


def get_embedder() -> EmbeddingProvider:
    return GeminiEmbedder()
