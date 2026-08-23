import unittest

from enrich_identities import IdentityRow, x_handles_in_text
from identify_rewards import (
    SourceAddress,
    build_candidates,
    matching_addresses,
    parse_official_hyperliquid,
)


class MatchingTests(unittest.TestCase):
    def test_unique_match(self):
        rewards = [{"rank": 1, "masked_wallet": "0x4…58a5"}]
        sources = [
            SourceAddress(
                "0x469e9a7f624b04c24f0e64edf8d8a277e6bf58a5", "source", "https://example.test"
            )
        ]
        result = build_candidates(rewards, sources)[0]
        self.assertEqual(
            result.full_wallet, "0x469e9a7f624b04c24f0e64edf8d8a277e6bf58a5"
        )
        self.assertEqual(result.confidence, "medium")

    def test_ambiguous_match_is_withheld(self):
        rewards = [{"rank": 7, "masked_wallet": "0x3…04a7"}]
        sources = [
            SourceAddress("0x3" + "0" * 35 + "04a7", "one", "https://one.test"),
            SourceAddress("0x3" + "1" * 35 + "04a7", "two", "https://two.test"),
        ]
        result = build_candidates(rewards, sources)[0]
        self.assertEqual(result.full_wallet, "")
        self.assertEqual(result.confidence, "ambiguous")

    def test_mask_requires_both_ends(self):
        sources = [
            SourceAddress("0xa" + "0" * 35 + "0482", "one", "https://one.test"),
            SourceAddress("0xb" + "0" * 35 + "0482", "two", "https://two.test"),
        ]
        result = matching_addresses("0xa…0482", sources)
        self.assertEqual(result, {"one": ["0xa" + "0" * 35 + "0482"]})

    def test_official_hyperliquid_parser(self):
        address = "0x" + "1" * 40
        rows = parse_official_hyperliquid(
            {"leaderboardRows": [{"ethAddress": address}]}
        )
        self.assertEqual(rows[0].address, address)
        self.assertEqual(rows[0].source, "Official Hyperliquid leaderboard")

    def test_extracts_only_explicit_x_urls(self):
        self.assertEqual(
            x_handles_in_text("profile: https://x.com/example_user"),
            ["@example_user"],
        )
        self.assertEqual(x_handles_in_text("example_user"), [])

    def test_conflicting_identity_is_withheld(self):
        row = IdentityRow(1, "0x1…1111", "0x" + "1" * 40)
        row.add_identity(
            handle="@first", grade="HIGH", source="self claim", evidence="one"
        )
        row.add_identity(
            handle="@second", grade="CONFIRMED", source="ENS", evidence="two"
        )
        self.assertEqual(row.x_handle, "@first")
        self.assertEqual(row.confidence, "HIGH")
        self.assertIn("withheld", row.evidence[-1])


if __name__ == "__main__":
    unittest.main()
