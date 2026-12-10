import json
from collections.abc import Sequence
from urllib.parse import quote

import httpx

from dataops_control_plane.services.ai_payloads import indexed_embeddings, validate_embeddings
from dataops_control_plane.services.retrieval import EmbeddingUnavailable


class HTTPEmbeddingProvider:
    def __init__(
        self,
        client: httpx.Client,
        *,
        provider: str,
        model_name: str,
        dimensions: int,
        request_dimensions: bool = True,
    ) -> None:
        self._client = client
        self._provider = provider
        self._model = model_name.removeprefix("models/") if provider == "gemini" else model_name
        self.model_name = f"{provider}/{self._model}"
        self.dimensions = dimensions
        self._request_dimensions = request_dimensions
        self.identity = json.dumps(
            [self.model_name, dimensions, str(client.base_url)],
            separators=(",", ":"),
        )

    def embed(self, texts: Sequence[str], *, input_type: str = "document") -> list[list[float]]:
        if input_type not in {"document", "query"}:
            raise ValueError("Embedding input_type must be document or query")
        if not texts:
            return []
        path, body = self._request(texts, input_type)
        try:
            response = self._client.post(path, json=body)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise EmbeddingUnavailable("Embedding service is temporarily unavailable") from exc
        if not isinstance(payload, dict):
            raise EmbeddingUnavailable("Embedding service returned an invalid response")
        if self._provider == "gemini":
            entries = payload.get("embeddings")
            vectors = (
                [item.get("values") if isinstance(item, dict) else None for item in entries]
                if isinstance(entries, list)
                else None
            )
        else:
            vectors = indexed_embeddings(payload.get("data"), count=len(texts))
        return validate_embeddings(vectors, count=len(texts), dimensions=self.dimensions)

    def _request(self, texts: Sequence[str], input_type: str) -> tuple[str, dict]:
        if self._provider == "gemini":
            requests = []
            for text in texts:
                request: dict = {"model": f"models/{self._model}"}
                if self._model.startswith("gemini-embedding-2"):
                    prefix = (
                        "task: search result | query: "
                        if input_type == "query"
                        else "title: none | text: "
                    )
                    text = prefix + text
                else:
                    request["taskType"] = (
                        "RETRIEVAL_QUERY" if input_type == "query" else "RETRIEVAL_DOCUMENT"
                    )
                request["content"] = {"parts": [{"text": text}]}
                if self._request_dimensions:
                    request["outputDimensionality"] = self.dimensions
                requests.append(request)
            return f"models/{quote(self._model, safe='')}:batchEmbedContents", {
                "requests": requests
            }
        body = {"model": self._model, "input": list(texts)}
        if self._provider == "voyage":
            body.update(input_type=input_type, truncation=False, output_dtype="float")
            if self._request_dimensions:
                body["output_dimension"] = self.dimensions
        else:
            body["encoding_format"] = "float"
            if self._request_dimensions:
                body["dimensions"] = self.dimensions
        return "embeddings", body

    def close(self) -> None:
        self._client.close()
