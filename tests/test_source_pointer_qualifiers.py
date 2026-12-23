import unittest
from ulm_mcp.evidence import supports_source_lookup


class PointerQualifiers(unittest.TestCase):
    def test_explicit_wording_qualifiers(self):
        for question, quote, allowed in (
            ("What is the exact closing quotation for Ridge Gate?",
             "The closing quotation appears in the original record.", True),
            ("What is the exact opening wording for Flint Arch?",
             "See the original document for the closing wording.", False),
            ("What is the exact rejection wording for Maple Post?",
             "See the original note for the rejection wording.", True),
            ("What is the exact approval quotation?",
             "The original note is available. The approval quotation is listed separately.", False),
            ("Mi a Fenyő Projekt pontos záró idézete?",
             "Az eredeti dokumentumban szerepel a záró idézet.", True),
            ("Mi a Nád Program pontos elutasító szövege?",
             "A jóváhagyó szöveg az eredeti forrásban olvasható.", False),
            ("Mi a Parti Program pontos jóváhagyó szövege?",
             "A jóváhagyás szövege az eredeti forrásban olvasható.", True),
            ("Mi a Parti Program pontos szövege?",
             "A nyitó szöveg az eredeti forrásban olvasható.", True),
        ):
            with self.subTest(question=question, quote=quote):
                self.assertEqual(supports_source_lookup(question, quote), allowed)
