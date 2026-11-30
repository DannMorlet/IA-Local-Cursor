import json
import re
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


class MatickLMClient:
    def __init__(self, api_base: str, api_key: str = "matick-local"):
        self.api_base = api_base.rstrip("/")
        self.api_key = api_key
        self._opener = build_opener(ProxyHandler({}))

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }

    def list_models(self) -> List[str]:
        req = Request(f"{self.api_base}/models", headers=self._headers(), method="GET")
        try:
            with self._opener.open(req, timeout=10.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Error HTTP {exc.code} desde Matick Studio LM: {body}") from exc
        except URLError as exc:
            raise RuntimeError(f"No se pudo conectar con Matick Studio LM: {exc.reason}") from exc

        items = data.get("data")
        if not isinstance(items, list):
            items = data.get("models", [])
        models: List[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            model_id = item.get("id") or item.get("key") or item.get("name")
            if isinstance(model_id, str) and model_id.strip() and model_id not in models:
                models.append(model_id)
        return models

    def chat_stream(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        on_token: Optional[Callable[[str, bool], None]] = None,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return self._stream_payload(payload, on_token, allow_fallback=bool(tools))

    def _stream_payload(
        self,
        payload: Dict[str, Any],
        on_token: Optional[Callable[[str, bool], None]],
        allow_fallback: bool,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        req = Request(
            f"{self.api_base}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=self._headers(),
            method="POST",
        )
        try:
            response = self._opener.open(req, timeout=300.0)
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            if allow_fallback and exc.code in (400, 404, 422) and _looks_like_unsupported_tools(body):
                fallback = dict(payload)
                fallback.pop("tools", None)
                fallback.pop("tool_choice", None)
                fallback["messages"] = _messages_with_xml_tool_contract(
                    payload.get("messages") or [], payload.get("tools") or []
                )
                return self._stream_payload(fallback, on_token, allow_fallback=False)
            raise RuntimeError(f"Error HTTP {exc.code} desde Matick Studio LM: {body}") from exc
        except URLError as exc:
            raise RuntimeError(f"No se pudo conectar con Matick Studio LM: {exc.reason}") from exc

        content_parts: List[str] = []
        tool_calls_map: Dict[int, Dict[str, Any]] = {}
        with response:
            for raw_line in response:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}

                reasoning = delta.get("reasoning_content")
                if reasoning and on_token:
                    on_token(reasoning, True)

                text = delta.get("content")
                if text:
                    content_parts.append(text)
                    if on_token:
                        on_token(text, False)

                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index", 0))
                    entry = tool_calls_map.setdefault(
                        idx,
                        {
                            "id": tc.get("id") or f"call_{uuid.uuid4().hex[:10]}",
                            "type": "function",
                            "function": {"name": "", "arguments": ""},
                        },
                    )
                    if tc.get("id"):
                        entry["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        entry["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        entry["function"]["arguments"] += fn["arguments"]

        full_text = "".join(content_parts)
        tool_calls = [tool_calls_map[k] for k in sorted(tool_calls_map)]
        if not tool_calls and full_text:
            tool_calls = extract_fallback_tool_calls(full_text)
        return full_text, tool_calls


def _looks_like_unsupported_tools(body: str) -> bool:
    text = body.casefold()
    return any(term in text for term in (
        "tool_choice", "tool_calls", "tools", "function calling",
        "unsupported", "not supported", "unknown parameter",
    ))


def _messages_with_xml_tool_contract(
    messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    contract = [
        {
            "name": tool.get("function", {}).get("name"),
            "description": tool.get("function", {}).get("description", ""),
            "parameters": tool.get("function", {}).get("parameters", {}),
        }
        for tool in tools
        if isinstance(tool, dict) and isinstance(tool.get("function"), dict)
    ]
    instructions = (
        "El backend no acepta el campo tools. Para ejecutar una herramienta, responde con una sola "
        "etiqueta exacta, sin Markdown: <tool_call>{\"name\":\"NOMBRE\",\"arguments\":{...}}</tool_call>. "
        "Usa solo una herramienta por etiqueta, JSON valido y los nombres/esquemas de esta lista: "
        + json.dumps(contract, ensure_ascii=False, separators=(",", ":"))
    )
    result = [dict(message) if isinstance(message, dict) else message for message in messages]
    for message in result:
        if isinstance(message, dict) and message.get("role") == "system":
            message["content"] = str(message.get("content") or "") + "\n\n" + instructions
            break
    else:
        result.insert(0, {"role": "system", "content": instructions})
    return result


def extract_fallback_tool_calls(text: str) -> List[Dict[str, Any]]:
    calls: List[Dict[str, Any]] = []
    pattern = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)
    for match in pattern.finditer(text):
        try:
            obj = json.loads(match.group(1))
            name = obj.get("name")
            args = obj.get("arguments", {})
            if not isinstance(args, str):
                args = json.dumps(args, ensure_ascii=False)
            if name:
                calls.append({
                    "id": f"call_{uuid.uuid4().hex[:10]}",
                    "type": "function",
                    "function": {"name": name, "arguments": args},
                })
        except Exception:
            continue
    return calls
