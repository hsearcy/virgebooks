"""Tests for phonics chunking and forgiving phonics matching."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import phonics  # noqa: E402
import phonics_matcher  # noqa: E402


class PhonicsChunkingTests(unittest.TestCase):
    def test_cvc_word_splits_into_three_sound_chunks(self):
        plan = phonics.plan_word("cat")
        self.assertEqual([c.text for c in plan.chunks], ["c", "a", "t"])
        self.assertEqual(plan.sound_indices, [0, 1, 2])
        self.assertIn(["k", "æ", "t"], plan.whole_word_ipa)

    def test_digraph_sh_is_single_chunk(self):
        plan = phonics.plan_word("ship")
        self.assertEqual([c.text for c in plan.chunks], ["sh", "i", "p"])
        self.assertEqual(plan.chunks[0].ipa_options[0], ["ʃ"])
        self.assertEqual(plan.sound_indices, [0, 1, 2])

    def test_other_digraphs_ch_th_wh_ck_ng(self):
        self.assertEqual([c.text for c in phonics.plan_word("chin").chunks], ["ch", "i", "n"])
        self.assertEqual([c.text for c in phonics.plan_word("bath").chunks], ["b", "a", "th"])
        self.assertEqual([c.text for c in phonics.plan_word("when").chunks], ["wh", "e", "n"])
        self.assertEqual([c.text for c in phonics.plan_word("duck").chunks], ["d", "u", "ck"])
        self.assertEqual([c.text for c in phonics.plan_word("ring").chunks], ["r", "i", "ng"])
        self.assertEqual([c.text for c in phonics.plan_word("fish").chunks], ["f", "i", "sh"])

    def test_vowel_teams_are_single_chunks(self):
        self.assertEqual([c.text for c in phonics.plan_word("rain").chunks], ["r", "ai", "n"])
        self.assertEqual([c.text for c in phonics.plan_word("feet").chunks], ["f", "ee", "t"])
        self.assertEqual([c.text for c in phonics.plan_word("boat").chunks], ["b", "oa", "t"])
        self.assertEqual([c.text for c in phonics.plan_word("play").chunks], ["p", "l", "ay"])
        self.assertEqual([c.text for c in phonics.plan_word("leaf").chunks], ["l", "ea", "f"])

    def test_silent_e_links_to_long_vowel_chunk(self):
        plan = phonics.plan_word("cake")
        self.assertEqual([c.text for c in plan.chunks], ["c", "a", "k", "e"])
        self.assertEqual(plan.chunks[1].ipa_options[0], ["eɪ"])
        self.assertTrue(plan.chunks[3].is_silent)
        self.assertEqual(plan.chunks[3].partner_index, 1)
        self.assertEqual(plan.sound_indices, [0, 1, 2])
        self.assertIn(["k", "eɪ", "k"], plan.whole_word_ipa)

    def test_consonant_blends_stay_separate_chunks(self):
        plan = phonics.plan_word("frog")
        self.assertEqual([c.text for c in plan.chunks], ["f", "r", "o", "g"])
        self.assertEqual(plan.sound_indices, [0, 1, 2, 3])

    def test_preserves_capitalization_and_punctuation(self):
        plans = phonics.plan_sentence("The ship can sail.")
        self.assertEqual([p.word for p in plans], ["The", "ship", "can", "sail"])
        self.assertEqual(plans[0].chunks[0].text, "Th")
        self.assertEqual(plans[-1].trailing_punct, ".")

    def test_all_word_bank_entries_produce_nonempty_plans(self):
        import app

        all_words = set(
            app.CVC_WORDS
            + app.FOUR_LETTER_WORDS
            + app.DIGRAPH_WORDS
            + app.LONG_VOWEL_WORDS
        )
        for word in sorted(all_words):
            plan = phonics.plan_word(word)
            self.assertGreater(len(plan.sound_indices), 0, f"No sound chunks for {word}")
            self.assertGreater(len(plan.whole_word_ipa), 0, f"No IPA for {word}")
            reconstructed = "".join(c.text for c in plan.chunks)
            self.assertEqual(reconstructed, word, f"Roundtrip failed for {word}")


class PhonicsMatcherTests(unittest.TestCase):
    def test_whole_word_cvc_lights_entire_word(self):
        plan = phonics.plan_word("cat")
        res = phonics_matcher.match_word_attempt(plan, "kæt")
        self.assertTrue(res.word_complete)
        self.assertEqual(res.match_type, "whole_word")
        self.assertEqual(res.lit_chunk_indices, [0, 1, 2])

    def test_whole_word_digraph_ship(self):
        plan = phonics.plan_word("ship")
        res = phonics_matcher.match_word_attempt(plan, "ʃɪp")
        self.assertTrue(res.word_complete)
        self.assertEqual(res.lit_chunk_indices, [0, 1, 2])

    def test_sounding_out_frog_requires_blending_whole_word_to_complete(self):
        plan = phonics.plan_word("frog")
        r1 = phonics_matcher.match_word_attempt(plan, "fɑ", lit_chunk_indices=[])
        self.assertFalse(r1.word_complete)
        self.assertEqual(r1.lit_chunk_indices, [0])
        r2 = phonics_matcher.match_word_attempt(plan, "ɹə", lit_chunk_indices=r1.lit_chunk_indices)
        self.assertFalse(r2.word_complete)
        self.assertEqual(r2.lit_chunk_indices, [0, 1])
        r3 = phonics_matcher.match_word_attempt(plan, "ɑ", lit_chunk_indices=r2.lit_chunk_indices)
        self.assertFalse(r3.word_complete)
        self.assertEqual(r3.lit_chunk_indices, [0, 1, 2])
        # Final sound 'g' lights all chunks, but does NOT mark complete yet!
        r4 = phonics_matcher.match_word_attempt(plan, "gə", lit_chunk_indices=r3.lit_chunk_indices)
        self.assertFalse(r4.word_complete)
        self.assertEqual(r4.status, "ready_to_blend")
        self.assertEqual(r4.lit_chunk_indices, [0, 1, 2, 3])
        # Unrelated sound while waiting to blend keeps all chunks lit and invites blend
        r_wait = phonics_matcher.match_word_attempt(plan, "mʌ", lit_chunk_indices=r4.lit_chunk_indices, uncertain_count=1)
        self.assertFalse(r_wait.word_complete)
        self.assertEqual(r_wait.status, "ready_to_blend")
        self.assertEqual(r_wait.lit_chunk_indices, [0, 1, 2, 3])
        self.assertIsNotNone(r_wait.hint)
        # Now she blends and says "frog" -> word completes!
        r5 = phonics_matcher.match_word_attempt(plan, "fɹɔg", lit_chunk_indices=r_wait.lit_chunk_indices)
        self.assertTrue(r5.word_complete)
        self.assertEqual(r5.match_type, "whole_word")
        self.assertEqual(r5.lit_chunk_indices, [0, 1, 2, 3])

    def test_single_clip_paused_sounding_out_waits_for_blend(self):
        plan = phonics.plan_word("frog")
        # Paused separate sounds in one clip ("fuh ... ruh ... ah ... guh")
        r = phonics_matcher.match_word_attempt(plan, "fɑ ɹɑ ɔ gɛ", lit_chunk_indices=[])
        self.assertFalse(r.word_complete)
        self.assertEqual(r.status, "ready_to_blend")
        self.assertEqual(r.lit_chunk_indices, [0, 1, 2, 3])

    def test_sounding_out_cat_with_pauses_and_blend(self):
        plan = phonics.plan_word("cat")
        r1 = phonics_matcher.match_word_attempt(plan, "kə", lit_chunk_indices=[])
        self.assertFalse(r1.word_complete)
        self.assertEqual(r1.status, "chunk_progress")
        self.assertEqual(r1.lit_chunk_indices, [0])
        r2 = phonics_matcher.match_word_attempt(plan, "æ", lit_chunk_indices=r1.lit_chunk_indices)
        self.assertFalse(r2.word_complete)
        self.assertEqual(r2.lit_chunk_indices, [0, 1])
        r3 = phonics_matcher.match_word_attempt(plan, "tʌ", lit_chunk_indices=r2.lit_chunk_indices)
        self.assertFalse(r3.word_complete)
        self.assertEqual(r3.status, "ready_to_blend")
        self.assertEqual(r3.lit_chunk_indices, [0, 1, 2])
        r4 = phonics_matcher.match_word_attempt(plan, "kæt", lit_chunk_indices=r3.lit_chunk_indices)
        self.assertTrue(r4.word_complete)
        self.assertEqual(r4.match_type, "whole_word")

    def test_sounding_out_ship_keeps_sh_as_one_chunk(self):
        plan = phonics.plan_word("ship")
        r1 = phonics_matcher.match_word_attempt(plan, "ʃ", lit_chunk_indices=[])
        self.assertEqual(r1.lit_chunk_indices, [0])
        self.assertEqual(r1.next_chunk_index, 1)
        r2 = phonics_matcher.match_word_attempt(plan, "ɪ", lit_chunk_indices=r1.lit_chunk_indices)
        self.assertEqual(r2.lit_chunk_indices, [0, 1])
        r3 = phonics_matcher.match_word_attempt(plan, "pə", lit_chunk_indices=r2.lit_chunk_indices)
        self.assertFalse(r3.word_complete)
        self.assertEqual(r3.status, "ready_to_blend")
        self.assertEqual(r3.lit_chunk_indices, [0, 1, 2])
        r4 = phonics_matcher.match_word_attempt(plan, "ʃɪp", lit_chunk_indices=r3.lit_chunk_indices)
        self.assertTrue(r4.word_complete)
        self.assertEqual(r4.lit_chunk_indices, [0, 1, 2])

    def test_self_correction_repeat_and_restart(self):
        plan = phonics.plan_word("cat")
        r1 = phonics_matcher.match_word_attempt(plan, "k", lit_chunk_indices=[])
        self.assertEqual(r1.lit_chunk_indices, [0])
        # Repeats "k" while thinking
        r_rep = phonics_matcher.match_word_attempt(plan, "kə", lit_chunk_indices=r1.lit_chunk_indices)
        self.assertEqual(r_rep.status, "repeated_chunk")
        self.assertEqual(r_rep.lit_chunk_indices, [0])
        # Restarts from beginning and says "c - a"
        r_restart = phonics_matcher.match_word_attempt(plan, "kæ", lit_chunk_indices=r_rep.lit_chunk_indices)
        self.assertEqual(r_restart.lit_chunk_indices, [0, 1])
        # Then reads whole word "cat"
        r_whole = phonics_matcher.match_word_attempt(plan, "kæt", lit_chunk_indices=r_restart.lit_chunk_indices)
        self.assertTrue(r_whole.word_complete)
        self.assertEqual(r_whole.match_type, "whole_word")

    def test_silent_e_lights_with_its_vowel_chunk(self):
        plan = phonics.plan_word("cake")
        r1 = phonics_matcher.match_word_attempt(plan, "k", lit_chunk_indices=[])
        self.assertEqual(r1.lit_chunk_indices, [0])
        # Saying long "a" (/e͡ɪ/ in pasketti-phonetic) lights both 'a' (1) and silent 'e' (3)
        r2 = phonics_matcher.match_word_attempt(plan, "e͡ɪ", lit_chunk_indices=r1.lit_chunk_indices)
        self.assertEqual(r2.lit_chunk_indices, [0, 1, 3])
        self.assertEqual(r2.next_chunk_index, 2)
        r3 = phonics_matcher.match_word_attempt(plan, "k", lit_chunk_indices=r2.lit_chunk_indices)
        self.assertFalse(r3.word_complete)
        self.assertEqual(r3.status, "ready_to_blend")
        self.assertEqual(r3.lit_chunk_indices, [0, 1, 2, 3])
        r4 = phonics_matcher.match_word_attempt(plan, "ke͡ɪk", lit_chunk_indices=r3.lit_chunk_indices)
        self.assertTrue(r4.word_complete)

    def test_child_speech_variations_are_forgiving(self):
        # Glottalized final /t/ in "cat"
        r_cat = phonics_matcher.match_word_attempt(phonics.plan_word("cat"), "kæʔ")
        self.assertTrue(r_cat.word_complete)
        # r->w gliding ("fwog" for "frog")
        r_frog = phonics_matcher.match_word_attempt(phonics.plan_word("frog"), "fwɑg")
        self.assertTrue(r_frog.word_complete)
        # th->f fronting ("baf" for "bath")
        r_bath = phonics_matcher.match_word_attempt(phonics.plan_word("bath"), "bæf")
        self.assertTrue(r_bath.word_complete)

    def test_the_accepts_natural_child_pronunciations_and_rejects_other_words(self):
        plan = phonics.plan_word("the")
        for ipa in ["ðə", "ðʌ", "ðɑ", "ði", "ðɪ", "θə", "də", "dʌ", "di", "və"]:
            res = phonics_matcher.match_word_attempt(plan, ipa)
            self.assertTrue(res.word_complete, f"Expected 'the' to match {ipa!r}")
        for wrong_ipa in ["kæt", "ɪn", "dɑg", "bɪg", "pɪg"]:
            res = phonics_matcher.match_word_attempt(plan, wrong_ipa)
            self.assertFalse(res.word_complete, f"Expected 'the' NOT to match {wrong_ipa!r}")

    def test_wrong_word_or_sound_never_marks_wrong_and_does_not_falsely_light(self):
        plan = phonics.plan_word("cat")
        r_bat = phonics_matcher.match_word_attempt(plan, "bæt", uncertain_count=0)
        self.assertFalse(r_bat.word_complete)
        self.assertEqual(r_bat.lit_chunk_indices, [])
        self.assertEqual(r_bat.status, "listening")
        # Regression: "fish" (ending in /ʃ/) must NOT light onset "sh" of "ship"
        r_fish_on_ship = phonics_matcher.match_word_attempt(
            phonics.plan_word("ship"),
            "fɪʃ",
            frame_probs={"f": 0.95, "ɪ": 0.95, "ʃ": 0.98},
        )
        self.assertFalse(r_fish_on_ship.word_complete)
        self.assertEqual(r_fish_on_ship.lit_chunk_indices, [])
        self.assertEqual(r_fish_on_ship.status, "listening")
        # Regression: truly spoken "cup" (strong coda /p/) must NOT light "c" of "cat"
        r_cup_on_cat = phonics_matcher.match_word_attempt(
            plan,
            "kʌp",
            frame_probs={"k": 0.98, "ʌ": 0.92, "p": 0.95},
        )
        self.assertEqual(r_cup_on_cat.lit_chunk_indices, [])
        # Isolated "kuh" with low-confidence ghost coda /p/ SHOULD light "c" of "cat"
        r_kuh_on_cat = phonics_matcher.match_word_attempt(
            plan,
            "kʌp",
            frame_probs={"k": 0.99, "ʌ": 0.84, "p": 0.44},
        )
        self.assertEqual(r_kuh_on_cat.lit_chunk_indices, [0])
        # Isolated "kuh" decoded as "kɑ" should light ONLY 'c' [0], not jump ahead onto 'a'
        r_ka_on_cat = phonics_matcher.match_word_attempt(plan, "kɑ")
        self.assertEqual(r_ka_on_cat.lit_chunk_indices, [0])
        # Second uncertain attempt triggers a gentle hint (still never "wrong")
        r_hint = phonics_matcher.match_word_attempt(plan, "m ʌ m", uncertain_count=1)
        self.assertFalse(r_hint.word_complete)
        self.assertEqual(r_hint.lit_chunk_indices, [])
        self.assertIsNotNone(r_hint.hint)
        self.assertIn("cat", r_hint.hint)

    def test_acoustic_support_rescues_soft_final_stop(self):
        plan = phonics.plan_word("cat")
        # Greedy argmax missed final /t/, but CTC logits saw /t/ at 0.22
        res = phonics_matcher.match_word_attempt(
            plan, "k æ", frame_probs={"k": 0.9, "æ": 0.9, "t": 0.22}
        )
        self.assertTrue(res.word_complete)
        self.assertEqual(res.match_type, "whole_word")

    def test_acoustic_support_rescues_soft_isolated_p_t_s_on_blank_decode(self):
        for word, phone in [("pig", "p"), ("top", "t"), ("sun", "s")]:
            plan = phonics.plan_word(word)
            res = phonics_matcher.match_word_attempt(
                plan, "", lit_chunk_indices=[], frame_probs={phone: 0.30}
            )
            self.assertEqual(res.lit_chunk_indices, [0], f"Expected soft {phone} to light {word}")
            # Unrelated phone should NOT light the chunk
            res_wrong = phonics_matcher.match_word_attempt(
                plan, "", lit_chunk_indices=[], frame_probs={"m": 0.45}
            )
            self.assertEqual(res_wrong.lit_chunk_indices, [])


if __name__ == "__main__":
    unittest.main()
