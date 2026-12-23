from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, call

from scripts.bounded_recall import recall_once_with_headroom

LIMITED=dict(memories=[],budget_unit="utf8_bytes",verification="budget_limited",
             budget_limited=True,conflicts_omitted=False)
QUERY=dict(query="synthetic",as_of="2026-02-02T00:00:00Z",required_facet="date")


def reply(fields, *, failed=False):
    return SimpleNamespace(isError=failed,structuredContent=fields)


class BoundedRecallExample(unittest.IsolatedAsyncioTestCase):
    async def test_only_one_retry_same_scope_even_when_still_limited(self):
        client=AsyncMock()
        second=reply(dict(LIMITED))
        client.call_tool.side_effect=[reply(LIMITED),second,AssertionError("extra call")]
        caller=dict(QUERY)
        result=await recall_once_with_headroom(client,caller,ceiling=1200)
        self.assertIs(result,second)
        self.assertEqual(caller,QUERY)
        self.assertEqual(client.call_tool.await_args_list,[
            call("memory_recall",QUERY),call("memory_recall",{**QUERY,"max_tokens_budget":1200})])

    async def test_never_retry_uncertain_partial_conflict_or_missing_results(self):
        for r in (
            reply(LIMITED,failed=True),reply(None),reply({**LIMITED,"conflicts_omitted":True}),
            reply({**LIMITED,"conflicts":[{"id":"fictional"}]}),
            reply({**LIMITED,"verification":"no_candidates","budget_limited":False}),
            reply({**LIMITED,"budget_limited":1}),reply({**LIMITED,"budget_unit":"tokens"}),
            reply({**LIMITED,"memories":[{"id":"fictional"}]}),
        ):
            with self.subTest(r=r):
                c=AsyncMock()
                c.call_tool.return_value=r
                self.assertIs(await recall_once_with_headroom(c,QUERY,ceiling=1200),r)
                c.call_tool.assert_awaited_once()

    async def test_ceiling_and_transport_error(self):
        c=AsyncMock()
        for value in (True,599,8193):
            with self.assertRaises(ValueError):
                await recall_once_with_headroom(c,QUERY,ceiling=value)
        c.call_tool.assert_not_awaited()
        capped=reply(LIMITED)
        c.call_tool.return_value=capped
        self.assertIs(await recall_once_with_headroom(c,QUERY,ceiling=600),capped)
        c.call_tool.assert_awaited_once()
        c.reset_mock()
        c.call_tool.side_effect=TimeoutError("ambiguous request status")
        with self.assertRaises(TimeoutError):
            await recall_once_with_headroom(c,QUERY,ceiling=1200)
        c.call_tool.assert_awaited_once()
