import math
import unittest
from types import SimpleNamespace
from uuid import UUID
from unittest.mock import patch

from app.cross_encoder import CrossEncoderError, LocalCrossEncoder, rank_cross, prepare_cross_candidates, CROSS_THRESHOLD
from app.reranking import candidates
from evaluation.calibrate_cross import dev_corpus, CROSS_GRID
from evaluation.dataset_v3 import dataset, dataset_hash
from evaluation.calibration import calibration_grid

TENANT = UUID("20000000-0000-4000-8000-000000000001")


def spans():
    return candidates([{"tenant_id": str(TENANT),
                        "content": "Unrelated sentence. Correct sentence."}], TENANT)


class CrossTests(unittest.TestCase):
    def test_raw_logits_ranking_and_context_skip(self):
        class Encoder:
            def scores(self, question, texts):
                self.question = question
                self.texts = texts
                return [-6.5, 8.2]
        model = Encoder()
        ranked = rank_cross("What is correct?", spans(), model)
        self.assertEqual([r.evidence.text for r in ranked], ["Correct sentence.", "Unrelated sentence."])
        self.assertEqual([r.score for r in ranked], [8.2, -6.5])
        self.assertEqual(model.question, "What is correct?")
        self.assertEqual(model.texts, ["Unrelated sentence.", "Correct sentence."])
        model.scores = lambda *_: [None, 8.2]
        self.assertEqual(len(rank_cross("Question", spans(), model)), 1)

    def test_server_owned_logit_gate(self):
        matches = [{"tenant_id": str(TENANT), "content": "Unrelated sentence. Correct sentence."}]
        encoder = SimpleNamespace(scores=lambda *_: [CROSS_THRESHOLD - .1, CROSS_THRESHOLD + .1])
        groups = prepare_cross_candidates("Which sentence?", [], matches, TENANT, encoder)
        self.assertEqual([e.text for e in groups[0][1]], ["Correct sentence."])
        encoder.scores = lambda *_: [CROSS_THRESHOLD - .1, CROSS_THRESHOLD - .2]
        self.assertEqual(prepare_cross_candidates("Which sentence?", [], matches, TENANT, encoder), [])

    def test_multi_part_abstains_if_one_part_has_no_support(self):
        matches = [{"tenant_id": str(TENANT), "content": "Unrelated sentence. Correct sentence."}]
        def scores(query, texts):
            return [CROSS_THRESHOLD + 1, CROSS_THRESHOLD - 1] if query.startswith("What") else [-5.0, -8.0]
        encoder = SimpleNamespace(scores=scores)
        self.assertEqual(prepare_cross_candidates("What is first and where is second?", [], matches, TENANT, encoder), [])

    def test_invalid_scores_fail_closed(self):
        for scores in ([], [math.nan, 1.0], [0.0, math.inf], ["9", 1.0]):
            with self.assertRaises(CrossEncoderError):
                rank_cross("Question", spans(), SimpleNamespace(scores=lambda *_: scores))

    def test_empty_does_not_load_weights(self):
        with patch("app.cross_encoder.get_cross_encoder", side_effect=AssertionError):
            self.assertEqual(rank_cross("Question", []), [])

    def test_batch_pairs_padding_and_no_silent_truncation(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("NumPy unavailable in this lightweight local environment")
        model = LocalCrossEncoder.__new__(LocalCrossEncoder)
        model.pad_id = 0
        model.input_names = {"input_ids", "attention_mask", "token_type_ids"}
        def encoding(n):
            return SimpleNamespace(ids=list(range(1,n+1)), attention_mask=[1]*n, type_ids=[0]*n)
        def encode_batch(pairs):
            self.assertEqual(pairs, [("Query","first"), ("Query","too long"), ("Query","third")])
            return [encoding(3), encoding(513), encoding(4)]
        model.tokenizer = SimpleNamespace(encode_batch=encode_batch)
        def run(_, inputs):
            self.assertEqual(inputs["input_ids"].shape, (2,4))
            self.assertEqual(inputs["attention_mask"].tolist(), [[1,1,1,0],[1,1,1,1]])
            return [np.array([[1.2],[-4.0]], dtype=np.float32)]
        model.session = SimpleNamespace(run=run)
        scores = model.scores("Query", ["first","too long","third"])
        self.assertAlmostEqual(scores[0], 1.2)
        self.assertIsNone(scores[1])
        self.assertEqual(scores[2], -4.0)


class DatasetTests(unittest.TestCase):
    def test_calibration_is_dev_only(self):
        docs, questions = dev_corpus()
        self.assertEqual(len(questions), 152)
        self.assertEqual(sum(bool(q.gold) for q in questions), 80)
        self.assertTrue(all(q.split == "dev" for q in questions))
        self.assertEqual(len({q.id for q in questions}), len(questions))
        self.assertFalse({d.tenant for d in docs} & {d.tenant for d in dataset()[0]})

    def test_cross_grid_supports_logits_and_penalizes_false_accepts(self):
        rows = [{"gold":["a"],"top":{"score":8.0,"correct":True}},
                {"gold":[],"top":{"score":2.0,"correct":False}}]
        result, grid = calibration_grid(rows, CROSS_GRID)
        self.assertEqual(result["false_accepted"], 0)
        self.assertEqual(result["positive_correct"], 1)
        self.assertGreater(result["threshold"], 2.0)

    def test_new_holdout_hash_and_scope(self):
        docs, questions = dataset()
        self.assertEqual(len(docs), 100)
        self.assertEqual(len(questions), 272)
        self.assertEqual(sum(bool(q.gold) for q in questions), 196)
        self.assertEqual(sum(q.kind == "partial_multi" for q in questions), 8)
        self.assertEqual(dataset_hash(), "0a20a26ecf67442c72179cc3a3032fb1767f1b368aafff145ca756c8b560b23f")
        self.assertEqual(len({q.id for q in questions}), len(questions))
        index = {d.label:d for d in docs}
        for q in questions:
            self.assertEqual(q.split, "test")
            for label in q.gold:
                d = index[label]
                self.assertEqual(d.tenant, q.tenant)
                self.assertTrue(q.role == "admin" or d.access != "admin")
        self.assertEqual(sum(len(d.text.split()) > 180 for d in docs), 12)
