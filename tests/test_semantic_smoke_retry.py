import asyncio
import unittest
from unittest.mock import AsyncMock

from mcp.types import CallToolResult, TextContent
from scripts.semantic_smoke import call_after_startup

TOOL="memory_ingest"
ARGS={"content":"synthetic note", "source_model":"fixture"}
LOADING=("Error executing tool memory_ingest: Local embedding model is still loading. "
         "No memory operation ran; retry this tool shortly.")


def result(text, *, error=True):
    return CallToolResult(isError=error, content=[TextContent(type="text",text=text)])


class SmokeRetry(unittest.IsolatedAsyncioTestCase):
    async def test_only_exact_loading_retries_then_returns_success(self):
        client=AsyncMock()
        success=result("done",error=False)
        client.call_tool.side_effect=[result(LOADING),result(LOADING),success]
        self.assertIs(await call_after_startup(client,TOOL,ARGS,pause=0),success)
        self.assertEqual(len(client.call_tool.await_args_list),3)
        self.assertTrue(all(call.args==(TOOL,ARGS) for call in client.call_tool.await_args_list))

    async def test_other_errors_never_replay_a_write(self):
        for failure in ("unknown commit status",LOADING+" extra",LOADING.replace(TOOL,"memory_recall")):
            with self.subTest(failure=failure):
                client=AsyncMock()
                reply=result(failure)
                client.call_tool.return_value=reply
                self.assertIs(await call_after_startup(client,TOOL,ARGS,pause=0),reply)
                client.call_tool.assert_awaited_once()

    async def test_loading_has_attempt_and_time_caps(self):
        client=AsyncMock()
        client.call_tool.return_value=result(LOADING)
        self.assertTrue((await call_after_startup(client,TOOL,ARGS,pause=0,attempts=2)).isError)
        self.assertEqual(client.call_tool.await_count,2)
        client.reset_mock()
        with self.assertRaises(TimeoutError):
            await call_after_startup(client,TOOL,ARGS,pause=20,deadline=.01)
        client.call_tool.assert_awaited_once()

    async def test_transport_timeout_never_replays_a_write(self):
        client=AsyncMock()
        client.call_tool.side_effect=TimeoutError("connection")
        with self.assertRaises(TimeoutError):
            await call_after_startup(client,TOOL,ARGS,pause=0)
        client.call_tool.assert_awaited_once()
