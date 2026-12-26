"""Optional read-only MCP tools. Off by default. Public evidence unless explicitly authorized."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from cedh_brain.pulse.query import QueryContext, answer_question
from cedh_brain.pulse.router import reject_unsafe

TOOLS = ("search_evidence", "commander_profile")
FORBIDDEN_ARGS = frozenset({"path", "file", "export", "sql", "tools", "scope_ids", "scopes", "audience"})


class McpDisabled(RuntimeError):
    """MCP is off until the owner opts in."""


class McpDenied(RuntimeError):
    """The MCP caller asked for something this surface does not serve."""


@dataclass
class PulseMCP:
    context: QueryContext
    enabled: bool = False
    client_authorized: bool = False
    outbound_authorized: bool = False

    def list_tools(self) -> tuple[str, ...]:
        if not self.enabled:
            return ()
        return TOOLS

    def call(self, tool: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled:
            raise McpDisabled("MCP is off by default")
        if tool not in TOOLS:
            raise McpDenied(f"unknown MCP tool {tool}")
        args = dict(arguments or {})
        reject_unsafe(args)
        for key in FORBIDDEN_ARGS:
            if key in args:
                raise McpDenied("MCP tools wrap the read service; they do not take files, exports or caller scopes")
        restricted = bool(args.pop("restricted", False))
        if restricted and not (self.client_authorized and self.outbound_authorized):
            raise McpDenied("restricted results need explicit client and outbound authorization")
        public_context = QueryContext(
            snapshot=self.context.snapshot,
            audience="owner" if restricted else "public",
            as_of=self.context.as_of,
            corpus=self.context.corpus,
            encoder=self.context.encoder,
            decks=self.context.decks,
            spellbook=self.context.spellbook,
            graph=self.context.graph,
            min_players=self.context.min_players,
            public_only=not restricted,
        )
        if tool == "search_evidence":
            question = args.get("question") or args.get("query") or ""
            body = {
                "question": question,
                "watch": args.get("watch"),
                "as_of": args.get("as_of", self.context.as_of),
                "filters": args.get("filters") or {},
                "mode": args.get("mode") or "text",
                "limit": args.get("limit") or 5,
            }
            return answer_question(body, public_context)
        watch = args.get("watch") or args.get("commander") or "Kinnan, Bonder Prodigy"
        body = {
            "question": f"Compare {watch} with the field",
            "watch": watch,
            "as_of": args.get("as_of", self.context.as_of),
            "mode": "compare",
            "deck": args.get("deck"),
        }
        return answer_question(body, public_context)
