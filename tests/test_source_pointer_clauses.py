import unittest
from ulm_mcp.evidence import supports_source_lookup


class SourcePointerClauseTests(unittest.TestCase):
    def test_adjacent_phrases_do_not_supply_each_other_with_evidence(self):
        for question, quote, allowed in (
            ("What was the exact opening phrase?",
             "The opening phrase is in the preview, and the quorum is recorded in the original document.", False),
            ("What was the exact opening phrase?",
             "The quorum is in the preview, and the opening phrase is recorded in the original document.", True),
            ("Mi a Párta Kör pontos kódneve?",
             "Az összeg az eredeti üzenetben szerepel, a kódnév a jegyzékben olvasható.", False),
            ("Mi a Párta Kör pontos kódneve?",
             "Az összeg a táblázatban van, a kódnév az eredeti üzenetben olvasható.", True),
            ("What was the exact approval quotation?",
             "For the approval quotation, check the original chat transcript.", True),
            ("What was the exact closing wording?",
             "See the worksheet for the closing wording, and see the original note for the schedule.", False),
        ):
            with self.subTest(question=question, quote=quote):
                self.assertEqual(supports_source_lookup(question, quote), allowed)
