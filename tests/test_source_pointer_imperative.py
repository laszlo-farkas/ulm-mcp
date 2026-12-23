import unittest

from ulm_mcp.evidence import validate


class SourcePointerImperativeTests(unittest.TestCase):
    def test_exact_imperative_routes(self):
        for question, quote, allowed in (
            ("What was the exact spelling?",
             "For exact spelling, check the original meeting transcript.", True),
            ("What was the exact closing wording?",
             "For closing wording, check the original chat transcript.", True),
            ("What was the exact codename?",
             "To find the reception date, check the original chat transcript.", False),
            ("What was the exact codename?",
             "For the codename, check the meeting transcript.", False),
            ("Mi volt az eredeti kódnév?",
             "A pontos kódnévhez az eredeti feljegyzést kell megnyitni.", True),
            ("Mi volt a pontos nyitó szöveg?",
             "A záró szöveg miatt az eredeti feljegyzést kell megnyitni.", False),
            ("Mi volt az eredeti kódnév?",
             "A kódnév miatt nem az eredeti feljegyzést kell megnyitni.", False),
            ("What was the exact codename?",
             "Check the original chat transcript. The codename was never entered.", False),
        ):
            with self.subTest(question=question, quote=quote):
                decision={"route":"open_original","id":"n0","quote":quote}
                self.assertEqual(validate(decision, question, {"n0":quote})["route"] ==
                                 "open_original", allowed)
