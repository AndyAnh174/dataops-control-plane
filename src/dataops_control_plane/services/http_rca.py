import json
from collections.abc import Mapping
from time import perf_counter
from urllib.parse import quote

import httpx

from dataops_control_plane.services.ai_payloads import (
    non_negative_int,
    rca_transport_schema,
    structured_json_object,
)
from dataops_control_plane.services.rca_agent import (
    LLMResponseInvalid,
    LLMUnavailable,
    RCACompletion,
)


class HTTPRCAClient:
    def __init__(
        self,
        client: httpx.Client,
        *,
        provider: str,
        model_name: str,
        max_output_tokens: int = 1200,
        response_format: str = "json_schema",
        token_limit_parameter: str = "max_completion_tokens",
        reasoning_effort: str = "",
    ) -> None:
        self._client = client
        self._provider = provider
        self._model = model_name.removeprefix("models/") if provider == "gemini" else model_name
        self.model_name = f"{provider}/{self._model}"
        self._max_output_tokens = max_output_tokens
        self._response_format = response_format
        self._token_limit_parameter = token_limit_parameter
        # Only OpenAI-style chat APIs accept reasoning_effort.
        self._reasoning_effort = (
            reasoning_effort if provider in {"openai", "openai_compatible"} else ""
        )
        self.identity = json.dumps(
            [
                self.model_name,
                str(client.base_url),
                max_output_tokens,
                response_format,
                token_limit_parameter,
                *([self._reasoning_effort] if self._reasoning_effort else []),
            ],
            separators=(",", ":"),
        )

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: Mapping[str, object],
    ) -> RCACompletion:
        wire_schema = rca_transport_schema(schema)
        system_prompt += (
            "\nReturn one JSON object using this transport schema. "
            "It overrides the output representation only, not the evidence or safety policy. "
            "Encode recommended_action.parameters as a JSON object string.\n"
            + json.dumps(wire_schema, ensure_ascii=False)
        )
        path, body = self._request(system_prompt, user_prompt, wire_schema)
        started = perf_counter()
        try:
            response = self._client.post(path, json=body)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMUnavailable("LLM service is temporarily unavailable") from exc
        try:
            content, prompt_tokens, completion_tokens = self._response(response.json())
            payload = structured_json_object(content)
        except (AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMResponseInvalid("LLM did not return valid complete structured JSON") from exc
        return RCACompletion(
            payload=payload,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            duration_ms=round((perf_counter() - started) * 1000),
        )

    def _request(self, system: str, user: str, schema: dict) -> tuple[str, dict]:
        if self._provider == "gemini":
            return f"models/{quote(self._model, safe='')}:generateContent", {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "responseJsonSchema": schema,
                    "maxOutputTokens": self._max_output_tokens,
                },
            }
        if self._provider == "anthropic":
            return "messages", {
                "model": self._model,
                "system": system,
                "messages": [{"role": "user", "content": user}],
                "max_tokens": self._max_output_tokens,
                "output_config": {"format": {"type": "json_schema", "schema": schema}},
            }
        output_format: dict = {"type": "json_object"}
        if self._response_format == "json_schema":
            output_format = {
                "type": "json_schema",
                "json_schema": {
                    "name": "dataops_rca",
                    "strict": True,
                    "schema": schema,
                },
            }
        body = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "response_format": output_format,
            self._token_limit_parameter: self._max_output_tokens,
        }
        if self._reasoning_effort:
            body["reasoning_effort"] = self._reasoning_effort
        return "chat/completions", body

    def _response(self, payload: dict) -> tuple[object, int, int]:
        if self._provider == "gemini":
            candidate = payload["candidates"][0]
            if candidate.get("finishReason") != "STOP":
                raise ValueError("Incomplete or refused Gemini response")
            content = "".join(
                part["text"]
                for part in candidate["content"]["parts"]
                if "text" in part and not part.get("thought", False)
            )
            usage = payload.get("usageMetadata") or {}
            return (
                content,
                non_negative_int(usage.get("promptTokenCount")),
                non_negative_int(usage.get("candidatesTokenCount")),
            )
        if self._provider == "anthropic":
            if payload.get("stop_reason") != "end_turn":
                raise ValueError("Incomplete or refused Anthropic response")
            content = "".join(
                part["text"] for part in payload["content"] if part.get("type") == "text"
            )
            usage = payload.get("usage") or {}
            return (
                content,
                non_negative_int(usage.get("input_tokens")),
                non_negative_int(usage.get("output_tokens")),
            )
        choice = payload["choices"][0]
        message = choice["message"]
        if choice.get("finish_reason") != "stop" or message.get("refusal"):
            raise ValueError("Incomplete or refused chat response")
        usage = payload.get("usage") or {}
        return (
            message["content"],
            non_negative_int(usage.get("prompt_tokens")),
            non_negative_int(usage.get("completion_tokens")),
        )

    def close(self) -> None:
        self._client.close()
