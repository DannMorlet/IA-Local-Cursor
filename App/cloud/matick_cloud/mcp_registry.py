"""Inventario local de servidores MCP."""
import json
import re
from .mcp_runtime import McpRuntimeError


class McpRegistry:
    def __init__(self, root, cursor):
        self.root = root
        self.cursor = cursor
        self.config = root / "MCP/config/mcp.json"

    def version(self):
        stamps = []
        for p in (self.config, self.cursor.security_config_path,
                  self.root / "MCP/servers/cursor-mcp/cursor-mcp/config.json"):
            try:
                s = p.stat()
                stamps.append((s.st_mtime_ns, s.st_size))
            except FileNotFoundError:
                stamps.append(None)
        return tuple(stamps)

    def inventory(self):
        config = json.loads(self.config.read_text(encoding="utf-8-sig"))
        return [{"name": name, "enabled": not row.get("disabled", False),
                 "transport": "stdio" if row.get("command") else "http",
                 "running": name == self.cursor.name and self.cursor.is_running()}
                for name, row in config.get("mcpServers", {}).items()]

    def candidate_servers(self, text):
        return [self.cursor.name] if re.search(r"\bcursor[- ]mcp\b", text) else []

    def list_tools(self, server):
        if server != self.cursor.name:
            raise McpRuntimeError("Servidor sin transporte de Trabajo.")
        return self.cursor.list_tools()

    def call_tool(self, name, args):
        return self.cursor.call_tool(name, args)

    def is_running(self):
        return self.cursor.is_running()

    def close(self):
        self.cursor.close()
