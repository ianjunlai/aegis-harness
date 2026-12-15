from __future__ import annotations

import json
import uuid
from typing import Any, Callable

from backend.router.mock_provider import MockProvider
from backend.router.models import (
    ContentBlock,
    ModelResponse,
    RouterLedger,
    TextBlock,
    ToolUseBlock,
    UsageStats,
)
from config.settings import Settings, get_settings, load_routing_config

RouteEventCallback = Callable[[dict[str, Any]], None]


class _MessagesEndpoint:
    """Duck-typed namespace mimicking `anthropic.Anthropic().messages`."""

    def __init__(self, router: HybridRouterClient) -> None:
        self._router = router

    def create(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        system: str = "",
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        retry_attempt: int = 0,
        **kwargs: Any,
    ) -> ModelResponse:
        return self._router.dispatch(
            model_or_role=model,
            messages=messages,
            system=system,
            tools=tools,
            max_tokens=max_tokens,
            retry_attempt=retry_attempt,
            **kwargs,
        )


class HybridRouterClient:
    """Tiered model router supporting primary/fast cloud models, reserved local endpoints, and mock mode."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        routing_config: dict[str, Any] | None = None,
        mock_provider: MockProvider | None = None,
        on_route_event: RouteEventCallback | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.routing_config = routing_config or load_routing_config()
        self.mock_provider = mock_provider or MockProvider()
        self.on_route_event = on_route_event
        self.ledger = RouterLedger()
        self.messages = _MessagesEndpoint(self)

        self._anthropic_client: Any = None
        self._openai_clients: dict[str, Any] = {}

    def resolve_route(
        self,
        model_or_role: str,
        *,
        retry_attempt: int = 0,
    ) -> tuple[str, str, dict[str, Any], dict[str, Any] | None, bool]:
        """Resolve role or provider key into (role, primary_key, primary_cfg, fallback_cfg, escalated)."""
        roles: dict[str, Any] = self.routing_config.get("roles", {})
        providers: dict[str, Any] = self.routing_config.get("providers", {})
        policy: dict[str, Any] = self.routing_config.get("fallback_policy", {})
        escalate_threshold = int(policy.get("max_schema_retries_before_fallback", 2))

        clean_key = model_or_role.removeprefix("role:").strip()
        escalated = False

        if clean_key in roles:
            role = clean_key
            role_cfg = roles[role]
            primary_key = role_cfg["primary"]
            fallback_key = role_cfg.get("fallback")
            primary_cfg = providers[primary_key]
            fallback_cfg = providers.get(fallback_key) if fallback_key else None

            # Escalate immediately if primary tier is disabled or schema retries exceeded threshold
            if (not primary_cfg.get("enabled", True) or retry_attempt >= escalate_threshold) and fallback_cfg:
                return role, fallback_key, fallback_cfg, None, True

            return role, primary_key, primary_cfg, fallback_cfg, escalated

        if clean_key in providers:
            prov_cfg = providers[clean_key]
            if not prov_cfg.get("enabled", True):
                # Default fallback when a disabled provider is requested directly
                fallback_key = "cloud_fast"
                return clean_key, fallback_key, providers[fallback_key], None, True
            return clean_key, clean_key, prov_cfg, None, False

        # Direct concrete model name passed outside routing table
        ad_hoc_cfg = {
            "type": "anthropic",
            "model": clean_key,
            "max_tokens": self.settings.default_max_tokens,
            "enabled": True,
        }
        return "custom", "custom", ad_hoc_cfg, None, False

    def dispatch(
        self,
        *,
        model_or_role: str,
        messages: list[dict[str, Any]],
        system: str = "",
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        retry_attempt: int = 0,
        **kwargs: Any,
    ) -> ModelResponse:
        """Route a completion request to the active provider with automatic fallback."""
        role, provider_key, provider_cfg, fallback_cfg, escalated = self.resolve_route(
            model_or_role,
            retry_attempt=retry_attempt,
        )
        effective_max_tokens = max_tokens or int(
            provider_cfg.get("max_tokens", self.settings.default_max_tokens)
        )

        try:
            response = self._invoke_provider(
                role=role,
                provider_key=provider_key,
                provider_cfg=provider_cfg,
                messages=messages,
                system=system,
                tools=tools,
                max_tokens=effective_max_tokens,
                escalated=escalated,
                **kwargs,
            )
        except Exception:
            self.ledger.record_error(provider_key)
            if fallback_cfg is None or not fallback_cfg.get("enabled", True):
                raise

            # Execute fallback tier upon transient primary provider failure
            fallback_key = self._find_provider_key(fallback_cfg)
            fb_max_tokens = max_tokens or int(
                fallback_cfg.get("max_tokens", self.settings.default_max_tokens)
            )
            response = self._invoke_provider(
                role=role,
                provider_key=fallback_key,
                provider_cfg=fallback_cfg,
                messages=messages,
                system=system,
                tools=tools,
                max_tokens=fb_max_tokens,
                escalated=True,
                **kwargs,
            )

        self.ledger.record(
            provider=response.provider,
            role=response.role,
            usage=response.usage,
            escalated=response.escalated,
        )
        if self.on_route_event:
            self.on_route_event(
                {
                    "type": "router_dispatch",
                    "role": response.role,
                    "provider": response.provider,
                    "model": response.model,
                    "escalated": response.escalated,
                    "ledger": self.ledger.snapshot(),
                }
            )
        return response

    def _invoke_provider(
        self,
        *,
        role: str,
        provider_key: str,
        provider_cfg: dict[str, Any],
        messages: list[dict[str, Any]],
        system: str,
        tools: list[dict[str, Any]] | None,
        max_tokens: int,
        escalated: bool,
        **kwargs: Any,
    ) -> ModelResponse:
        model_name = provider_cfg["model"]

        if self.settings.app_mode == "mock":
            return self.mock_provider.generate(
                role=role,
                provider=provider_key,
                model=model_name,
                system=system,
                messages=messages,
                tools=tools,
                escalated=escalated,
            )

        provider_type = provider_cfg.get("type", "anthropic")
        if provider_type == "anthropic":
            return self._call_anthropic(
                role=role,
                provider_key=provider_key,
                model=model_name,
                messages=messages,
                system=system,
                tools=tools,
                max_tokens=max_tokens,
                escalated=escalated,
            )

        if provider_type in ("openai", "ollama"):
            return self._call_openai_compatible(
                role=role,
                provider_key=provider_key,
                provider_type=provider_type,
                model=model_name,
                messages=messages,
                system=system,
                tools=tools,
                max_tokens=max_tokens,
                escalated=escalated,
            )

        raise ValueError(f"Unsupported provider type: {provider_type}")

    def _call_anthropic(
        self,
        *,
        role: str,
        provider_key: str,
        model: str,
        messages: list[dict[str, Any]],
        system: str,
        tools: list[dict[str, Any]] | None,
        max_tokens: int,
        escalated: bool,
    ) -> ModelResponse:
        if self._anthropic_client is None:
            import anthropic

            client_kwargs: dict[str, Any] = {}
            if self.settings.anthropic_api_key:
                client_kwargs["api_key"] = self.settings.anthropic_api_key
            if self.settings.anthropic_base_url:
                client_kwargs["base_url"] = self.settings.anthropic_base_url
            self._anthropic_client = anthropic.Anthropic(**client_kwargs)

        req: dict[str, Any] = {
            "model": model,
            "messages": self._to_anthropic_messages(messages),
            "max_tokens": max_tokens,
        }
        if system:
            req["system"] = system
        if tools:
            req["tools"] = tools

        raw = self._anthropic_client.messages.create(**req)
        blocks: list[ContentBlock] = []
        for blk in raw.content:
            if blk.type == "text":
                blocks.append(TextBlock(text=blk.text))
            elif blk.type == "tool_use":
                blocks.append(
                    ToolUseBlock(id=blk.id, name=blk.name, input=dict(blk.input))
                )

        usage = UsageStats(
            input_tokens=getattr(raw.usage, "input_tokens", 0),
            output_tokens=getattr(raw.usage, "output_tokens", 0),
        )
        return ModelResponse(
            id=getattr(raw, "id", f"msg_{uuid.uuid4().hex[:12]}"),
            model=getattr(raw, "model", model),
            provider=provider_key,
            role=role,
            content=blocks,
            stop_reason=getattr(raw, "stop_reason", "end_turn") or "end_turn",
            usage=usage,
            escalated=escalated,
        )

    def _call_openai_compatible(
        self,
        *,
        role: str,
        provider_key: str,
        provider_type: str,
        model: str,
        messages: list[dict[str, Any]],
        system: str,
        tools: list[dict[str, Any]] | None,
        max_tokens: int,
        escalated: bool,
    ) -> ModelResponse:
        """Normalize OpenAI / Ollama chat completions into Anthropic-compatible ModelResponse."""
        if provider_key not in self._openai_clients:
            import openai

            if provider_type == "ollama":
                self._openai_clients[provider_key] = openai.OpenAI(
                    base_url=self.settings.ollama_base_url,
                    api_key="ollama",
                )
            else:
                self._openai_clients[provider_key] = openai.OpenAI(
                    base_url=self.settings.openai_base_url or None,
                    api_key=self.settings.openai_api_key or None,
                )

        oai_messages = self._to_openai_messages(system, messages)
        req: dict[str, Any] = {
            "model": model,
            "messages": oai_messages,
            "max_tokens": max_tokens,
        }
        if tools:
            req["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("input_schema", {"type": "object"}),
                    },
                }
                for t in tools
            ]

        raw = self._openai_clients[provider_key].chat.completions.create(**req)
        choice = raw.choices[0].message
        blocks: list[ContentBlock] = []
        if choice.content:
            blocks.append(TextBlock(text=choice.content))
        if getattr(choice, "tool_calls", None):
            for tc in choice.tool_calls:
                blocks.append(
                    ToolUseBlock(
                        id=tc.id,
                        name=tc.function.name,
                        input=json.loads(tc.function.arguments or "{}"),
                    )
                )

        stop_reason = (
            "tool_use"
            if any(isinstance(b, ToolUseBlock) for b in blocks)
            else "end_turn"
        )
        usage = UsageStats(
            input_tokens=getattr(raw.usage, "prompt_tokens", 0) if raw.usage else 0,
            output_tokens=getattr(raw.usage, "completion_tokens", 0) if raw.usage else 0,
        )
        return ModelResponse(
            id=getattr(raw, "id", f"oai_{uuid.uuid4().hex[:12]}"),
            model=getattr(raw, "model", model),
            provider=provider_key,
            role=role,
            content=blocks,
            stop_reason=stop_reason,
            usage=usage,
            escalated=escalated,
        )

    @staticmethod
    def _to_anthropic_messages(
        messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Serialize internal TextBlock/ToolUseBlock dataclasses into plain Anthropic dicts."""
        normalized: list[dict[str, Any]] = []
        for msg in messages:
            content = msg.get("content")
            if isinstance(content, list):
                blocks: list[Any] = []
                for item in content:
                    if isinstance(item, TextBlock):
                        blocks.append({"type": "text", "text": item.text})
                    elif isinstance(item, ToolUseBlock):
                        blocks.append(
                            {
                                "type": "tool_use",
                                "id": item.id,
                                "name": item.name,
                                "input": item.input,
                            }
                        )
                    else:
                        blocks.append(item)
                normalized.append({"role": msg["role"], "content": blocks})
            else:
                normalized.append(msg)
        return normalized

    @staticmethod
    def _to_openai_messages(
        system: str,
        messages: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Convert Anthropic-structured message history into OpenAI chat message format."""
        converted: list[dict[str, Any]] = []
        if system:
            converted.append({"role": "system", "content": system})

        for msg in messages:
            role = msg["role"]
            content = msg["content"]
            if isinstance(content, str):
                converted.append({"role": role, "content": content})
                continue

            if isinstance(content, list):
                text_parts: list[str] = []
                tool_calls: list[dict[str, Any]] = []
                for item in content:
                    if isinstance(item, dict):
                        itype = item.get("type")
                        if itype == "text":
                            text_parts.append(item.get("text", ""))
                        elif itype == "tool_use":
                            tool_calls.append(
                                {
                                    "id": item["id"],
                                    "type": "function",
                                    "function": {
                                        "name": item["name"],
                                        "arguments": json.dumps(item.get("input", {})),
                                    },
                                }
                            )
                        elif itype == "tool_result":
                            converted.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": item["tool_use_id"],
                                    "content": str(item.get("content", "")),
                                }
                            )
                    elif isinstance(item, TextBlock):
                        text_parts.append(item.text)
                    elif isinstance(item, ToolUseBlock):
                        tool_calls.append(
                            {
                                "id": item.id,
                                "type": "function",
                                "function": {
                                    "name": item.name,
                                    "arguments": json.dumps(item.input),
                                },
                            }
                        )

                if text_parts or tool_calls:
                    entry: dict[str, Any] = {
                        "role": role,
                        "content": "\n".join(text_parts) if text_parts else None,
                    }
                    if tool_calls:
                        entry["tool_calls"] = tool_calls
                    converted.append(entry)

        return converted

    def _find_provider_key(self, target_cfg: dict[str, Any]) -> str:
        for key, cfg in self.routing_config.get("providers", {}).items():
            if cfg is target_cfg:
                return key
        return "fallback"