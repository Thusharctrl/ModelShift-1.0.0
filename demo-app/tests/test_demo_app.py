import unittest

from app.chatbot import CustomerSupportBot
from app.embeddings import embed_text
from app.summarizer import summarize_ticket
from app.support_classifier import classify_ticket


class DemoApplicationTests(unittest.TestCase):
    def test_chatbot_returns_stub_response(self) -> None:
        self.assertIn("We received your message", CustomerSupportBot().reply("Need help"))

    def test_summarizer_returns_first_sentence(self) -> None:
        self.assertEqual(
            summarize_ticket("The order is late. The customer needs an update."),
            "The order is late.",
        )

    def test_embeddings_are_stable_and_sized(self) -> None:
        self.assertEqual(embed_text("support"), embed_text("support"))
        self.assertEqual(len(embed_text("support", dimensions=4)), 4)

    def test_classifier_categorizes_billing_ticket(self) -> None:
        self.assertEqual(
            classify_ticket("I was charged twice")["category"],
            "billing",
        )


if __name__ == "__main__":
    unittest.main()
