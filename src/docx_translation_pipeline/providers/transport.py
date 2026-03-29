from __future__ import annotations

import json
import os
import socket
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any
from urllib import error, request

from ..core.enums import IssueSeverity
from ..exceptions import PipelineError
from ..models import ProviderConfig, TranslationIssue, TranslationPromptBatch


class TransportExecutionError(PipelineError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retriable: bool,
        metadata: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.retriable = retriable
        self.metadata = metadata or {}

    def to_issue(self) -> TranslationIssue:
        severity = IssueSeverity.ERROR
        return TranslationIssue(
            code=self.code,
            message=str(self),
            severity=severity,
            metadata={
                **self.metadata,
                "retriable": self.retriable,
            },
        )


class LLMTransport(ABC):
    name: str

    @abstractmethod
    def complete(
        self,
        prompt: TranslationPromptBatch,
        *,
        provider_config: ProviderConfig,
    ) -> str:
        raise NotImplementedError


class UnconfiguredLLMTransport(LLMTransport):
    name = "unconfigured"

    def complete(
        self,
        prompt: TranslationPromptBatch,
        *,
        provider_config: ProviderConfig,
    ) -> str:
        raise TransportExecutionError(
            "transport.unconfigured",
            "Provider kind 'llm_json' requires either dry_run=true or a configured transport. "
            "Use transport='static_responses' for local validation or transport='openai_compatible' "
            "with API configuration for a live backend.",
            retriable=False,
        )


class StaticResponseTransport(LLMTransport):
    name = "static_responses"

    def __init__(self, responses: list[str]) -> None:
        if not responses:
            raise TransportExecutionError(
                "transport.static.no_responses",
                "StaticResponseTransport requires at least one configured response.",
                retriable=False,
            )
        self._responses = responses
        self._cursor = 0

    @classmethod
    def from_files(cls, paths: list[Path]) -> "StaticResponseTransport":
        return cls([path.read_text(encoding="utf-8") for path in paths])

    def complete(
        self,
        prompt: TranslationPromptBatch,
        *,
        provider_config: ProviderConfig,
    ) -> str:
        if self._cursor >= len(self._responses):
            raise TransportExecutionError(
                "transport.static.exhausted",
                "Static response transport ran out of configured responses "
                f"while handling batch {prompt.batch_id}.",
                retriable=False,
                metadata={"batch_id": prompt.batch_id},
            )
        response_text = self._responses[self._cursor]
        self._cursor += 1
        return response_text


class OpenAICompatibleTransport(LLMTransport):
    name = "openai_compatible"

    def __init__(
        self,
        *,
        api_base_url: str,
        api_key: str,
        endpoint_path: str,
        timeout_seconds: float,
        use_json_mode: bool,
        extra_headers: dict[str, str] | None = None,
        organization: str | None = None,
        project: str | None = None,
    ) -> None:
        self._api_base_url = api_base_url.rstrip("/")
        self._api_key = api_key
        self._endpoint_path = endpoint_path if endpoint_path.startswith("/") else f"/{endpoint_path}"
        self._timeout_seconds = timeout_seconds
        self._use_json_mode = use_json_mode
        self._extra_headers = extra_headers or {}
        self._organization = organization
        self._project = project

    @classmethod
    def from_config(cls, provider_config: ProviderConfig) -> "OpenAICompatibleTransport":
        api_key = provider_config.api_key
        if not api_key and provider_config.api_key_env_var:
            api_key = os.getenv(provider_config.api_key_env_var)
        if not api_key:
            env_name = provider_config.api_key_env_var or "OPENAI_API_KEY"
            raise TransportExecutionError(
                "transport.openai_compatible.missing_api_key",
                f"No API key is configured for the live LLM transport. Set {env_name} or provide provider.api_key.",
                retriable=False,
                metadata={"api_key_env_var": env_name},
            )

        api_base_url = provider_config.api_base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1"

        extra_headers = cls._read_extra_headers(provider_config)
        organization = cls._read_string_option(provider_config, "organization")
        project = cls._read_string_option(provider_config, "project")
        use_json_mode = bool(provider_config.options.get("use_json_mode", True))

        return cls(
            api_base_url=api_base_url,
            api_key=api_key,
            endpoint_path=provider_config.endpoint_path,
            timeout_seconds=provider_config.timeout_seconds,
            use_json_mode=use_json_mode,
            extra_headers=extra_headers,
            organization=organization,
            project=project,
        )

    @staticmethod
    def _read_string_option(provider_config: ProviderConfig, key: str) -> str | None:
        value = provider_config.options.get(key)
        if value is None:
            return None
        return str(value)

    @staticmethod
    def _read_extra_headers(provider_config: ProviderConfig) -> dict[str, str]:
        raw_headers = provider_config.options.get("extra_headers", {})
        if raw_headers is None:
            return {}
        if not isinstance(raw_headers, dict):
            raise TransportExecutionError(
                "transport.openai_compatible.invalid_headers",
                "provider.options.extra_headers must be an object mapping header names to header values.",
                retriable=False,
            )
        return {str(key): str(value) for key, value in raw_headers.items()}

    def complete(
        self,
        prompt: TranslationPromptBatch,
        *,
        provider_config: ProviderConfig,
    ) -> str:
        if not provider_config.model_name:
            raise TransportExecutionError(
                "transport.openai_compatible.missing_model",
                "provider.model_name is required for transport='openai_compatible'.",
                retriable=False,
            )

        payload = self._build_request_payload(prompt, provider_config=provider_config)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            response_text = self._post_json(body)
        except TransportExecutionError as exc:
            if self._supports_retry_without_temperature(exc, provider_config=provider_config, payload=payload):
                payload = dict(payload)
                payload.pop("temperature", None)
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                response_text = self._post_json(body)
            else:
                raise
        return self._extract_response_text(response_text)

    def _build_request_payload(
        self,
        prompt: TranslationPromptBatch,
        *,
        provider_config: ProviderConfig,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": provider_config.model_name,
            "messages": [
                {"role": "system", "content": prompt.system_prompt},
                {"role": "user", "content": prompt.user_prompt},
            ],
        }
        if provider_config.temperature is not None:
            payload["temperature"] = provider_config.temperature
        if self._use_json_mode:
            use_json_schema = bool(provider_config.options.get("use_json_schema", True))
            if use_json_schema:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "translation_batch",
                        "strict": True,
                        "schema": dict(prompt.response_schema),
                    },
                }
            else:
                payload["response_format"] = {"type": "json_object"}

        passthrough_keys = [
            "max_tokens",
            "max_completion_tokens",
            "top_p",
            "frequency_penalty",
            "presence_penalty",
            "seed",
        ]
        for key in passthrough_keys:
            if key in provider_config.options:
                payload[key] = provider_config.options[key]
        return payload

    def _post_json(self, body: bytes) -> str:
        request_url = f"{self._api_base_url}{self._endpoint_path}"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            **self._extra_headers,
        }
        if self._organization:
            headers["OpenAI-Organization"] = self._organization
        if self._project:
            headers["OpenAI-Project"] = self._project

        http_request = request.Request(
            url=request_url,
            data=body,
            headers=headers,
            method="POST",
        )

        try:
            with request.urlopen(http_request, timeout=self._timeout_seconds) as response:
                return response.read().decode("utf-8", errors="replace")
        except error.HTTPError as exc:
            body_text = exc.read().decode("utf-8", errors="replace")
            raise self._http_error(exc.code, body_text) from exc
        except error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise TransportExecutionError(
                    "transport.timeout",
                    f"Timed out while waiting for the live LLM transport response from {request_url}.",
                    retriable=True,
                    metadata={"url": request_url, "timeout_seconds": self._timeout_seconds},
                ) from exc
            raise TransportExecutionError(
                "transport.network_error",
                f"Network error while calling the live LLM transport at {request_url}: {reason}",
                retriable=True,
                metadata={"url": request_url},
            ) from exc
        except TimeoutError as exc:
            raise TransportExecutionError(
                "transport.timeout",
                f"Timed out while waiting for the live LLM transport response from {request_url}.",
                retriable=True,
                metadata={"url": request_url, "timeout_seconds": self._timeout_seconds},
            ) from exc

    def _http_error(self, status_code: int, body_text: str) -> TransportExecutionError:
        retriable = status_code in {408, 409, 429} or status_code >= 500
        message = self._extract_http_error_message(body_text) or f"HTTP {status_code} from the live LLM transport."
        return TransportExecutionError(
            "transport.http_error",
            message,
            retriable=retriable,
            metadata={
                "status_code": status_code,
                "response_excerpt": body_text[:2000],
            },
        )

    @staticmethod
    def _supports_retry_without_temperature(
        exc: TransportExecutionError,
        *,
        provider_config: ProviderConfig,
        payload: dict[str, Any],
    ) -> bool:
        if provider_config.temperature is None:
            return False
        if "temperature" not in payload:
            return False
        if exc.code != "transport.http_error":
            return False
        status_code = exc.metadata.get("status_code")
        if status_code != 400:
            return False
        message = str(exc).lower()
        response_excerpt = str(exc.metadata.get("response_excerpt", "")).lower()
        if "temperature" not in message and "temperature" not in response_excerpt:
            return False
        return "only the default (1) value is supported" in message or "only the default (1) value is supported" in response_excerpt

    @staticmethod
    def _extract_http_error_message(body_text: str) -> str | None:
        try:
            payload = json.loads(body_text)
        except json.JSONDecodeError:
            return None

        if isinstance(payload, dict):
            error_payload = payload.get("error")
            if isinstance(error_payload, dict):
                message = error_payload.get("message")
                if isinstance(message, str) and message.strip():
                    return message.strip()
            message = payload.get("message")
            if isinstance(message, str) and message.strip():
                return message.strip()
        return None

    def _extract_response_text(self, response_text: str) -> str:
        try:
            payload = json.loads(response_text)
        except json.JSONDecodeError as exc:
            raise TransportExecutionError(
                "transport.invalid_response_envelope",
                f"Live transport returned a non-JSON HTTP response envelope: {exc.msg}",
                retriable=True,
                metadata={"response_excerpt": response_text[:2000]},
            ) from exc

        if not isinstance(payload, dict):
            raise TransportExecutionError(
                "transport.invalid_response_envelope",
                "Live transport returned an unexpected non-object JSON envelope.",
                retriable=True,
                metadata={"response_excerpt": response_text[:2000]},
            )

        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise TransportExecutionError(
                "transport.invalid_response_envelope",
                "Live transport response does not contain a chat-completions choices array.",
                retriable=True,
                metadata={"response_excerpt": response_text[:2000]},
            )

        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            raise TransportExecutionError(
                "transport.invalid_response_envelope",
                "Live transport response contains an invalid first choice envelope.",
                retriable=True,
                metadata={"response_excerpt": response_text[:2000]},
            )

        message = first_choice.get("message")
        if not isinstance(message, dict):
            raise TransportExecutionError(
                "transport.invalid_response_envelope",
                "Live transport response does not contain a message object in the first choice.",
                retriable=True,
                metadata={"response_excerpt": response_text[:2000]},
            )

        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            text_parts: list[str] = []
            for item in content:
                if not isinstance(item, dict):
                    continue
                text_value = item.get("text")
                if isinstance(text_value, str):
                    text_parts.append(text_value)
            if text_parts:
                return "".join(text_parts)

        refusal = message.get("refusal")
        if isinstance(refusal, str) and refusal.strip():
            raise TransportExecutionError(
                "transport.model_refusal",
                f"Live transport response was a refusal instead of JSON content: {refusal.strip()}",
                retriable=False,
                metadata={"response_excerpt": response_text[:2000]},
            )

        raise TransportExecutionError(
            "transport.invalid_response_envelope",
            "Live transport response does not contain a textual assistant message content field.",
            retriable=True,
            metadata={"response_excerpt": response_text[:2000]},
        )


def build_transport(provider_config: ProviderConfig) -> LLMTransport:
    response_files = provider_config.all_response_files()
    inline_responses = provider_config.options.get("static_responses")

    if provider_config.transport == "static_responses":
        responses: list[str] = []
        if response_files:
            responses.extend(path.read_text(encoding="utf-8") for path in response_files)
        if isinstance(inline_responses, list):
            responses.extend(str(item) for item in inline_responses)
        elif isinstance(inline_responses, str):
            responses.append(inline_responses)
        return StaticResponseTransport(responses)

    if provider_config.transport == "openai_compatible":
        return OpenAICompatibleTransport.from_config(provider_config)

    if response_files or inline_responses:
        responses = []
        if response_files:
            responses.extend(path.read_text(encoding="utf-8") for path in response_files)
        if isinstance(inline_responses, list):
            responses.extend(str(item) for item in inline_responses)
        elif isinstance(inline_responses, str):
            responses.append(inline_responses)
        return StaticResponseTransport(responses)

    return UnconfiguredLLMTransport()
