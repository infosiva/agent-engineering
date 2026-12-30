"""The plan checker as an MCP server, so any agent that speaks MCP can use it. The day comes from the environment."""

import os

from mcp.server.mcpserver import MCPServer

from ladder.market import Plan, feedback, prices

server = MCPServer("battery-desk", log_level="ERROR")


@server.tool()
def check_plan(buy: list[int], sell: list[int]) -> str:
    """Check a plan before you answer. Says if it is allowed, what it earns, and which good half-hours it misses."""
    return feedback(Plan(tuple(sorted(buy)), tuple(sorted(sell))), prices(os.environ["LADDER_DAY"]))


if __name__ == "__main__":
    server.run()
