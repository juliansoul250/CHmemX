"""Public retrieval contracts on disposable, independently approved fixtures."""

from pathlib import Path
from types import SimpleNamespace
import subprocess
import unittest
from unittest.mock import patch

import test_recall_scope as fixtures
from chmemx.scripts import retrieval_v3 as v3


class Matrix(list):
    def __matmul__(self, vec):
        return [x * vec[0] + y * vec[1] for x, y in self]


class SearchBudget(unittest.TestCase):
    setUp = fixtures.RecallScopeAcceptance.setUp
    tearDown = fixtures.RecallScopeAcceptance.tearDown
    remember = fixtures.RecallScopeAcceptance.remember

    def index(self):
        self.remember("workflow.lock", "The custodian holds the key.", "global", ["keyholder"])
        self.service.rebuild()
        return v3.lexical.load_json(self.service.index_path)

    def test_bound_reads_refuse_symlinks_escape_and_changed_content(self):
        base = self.project
        nested = base / "directory"
        nested.mkdir()
        leaf = nested / "content"
        leaf.write_bytes(b"before")
        self.assertEqual(b"before", v3._bound_bytes(base, "directory/content"))
        leaf.write_bytes(b"after")
        self.assertEqual(b"after", v3._bound_bytes(base, "directory/content"))
        try:
            (base / "link").symlink_to(nested, target_is_directory=True)
            (base / "filelink").symlink_to(leaf)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable on this filesystem: {exc}")
        for path in ("link/content", "filelink", "../content", str(leaf)):
            with self.assertRaisesRegex(ValueError, "SYMLINK_REJECTED|PATH_ESCAPE"):
                v3._bound_bytes(base, path)

    def test_source_gate_and_retrieval_evidence_for_each_policy(self):
        index = self.index()
        for mode in ("baseline", *v3.hybrid_fusion.POLICIES):
            reader = v3.Retriever(index, fusion=mode)
            result = reader.recall("workflow.lock", self.project, 2, 0)
            self.assertEqual(["workflow.lock"], [r["key"] for r in result["entries"]])
            meta = result["retrieval"]
            self.assertEqual("current", meta["leading_match"])
            self.assertEqual(0, meta["primary_withheld"])
            self.assertEqual(1, meta["ranked_candidates"])
            self.assertTrue(result["source_checks"])
            self.assertFalse(result["candidate_entries_included"])
            self.assertEqual(
                "none", reader.recall("!!!", self.project, 1, 0)["retrieval"]["leading_match"]
            )

    def test_experimental_policy_never_rescues_implicit_foreign_match(self):
        self.remember(
            "workflow.mural",
            "Nickel vapor recovery uses a condenser.",
            "project",
            ["nickel vapor recovery"],
        )
        self.service.rebuild()
        index = v3.lexical.load_json(self.service.index_path)
        for mode in v3.hybrid_fusion.POLICIES:
            reader = v3.Retriever(index, fusion=mode)
            with patch.object(reader, "read", side_effect=AssertionError("foreign read")):
                reply = reader.recall("nickel vapor recovery condenser", self.outside, 3, 0)
            self.assertEqual([], reply["entries"])

    def test_literal_does_not_embed_only_a_prefix(self):
        reader = v3.Retriever(self.index())
        reader.encoder = SimpleNamespace(
            tokenizer=SimpleNamespace(encode=lambda text: SimpleNamespace(overflowing=[object()])),
            encode=lambda texts: self.fail("a prefix cannot represent the full question"),
            np=SimpleNamespace(asarray=list),
        )
        reply = reader.recall("background " * 150 + " workflow.lock", self.project, 1, 0)
        self.assertTrue(reply["retrieval"]["dense_window_exceeded"])
        self.assertEqual(["workflow.lock"], [r["key"] for r in reply["entries"]])
        self.assertEqual(0.0, reply["entries"][0]["vector_pointer"]["dense"])

    def test_compiled_pointers_preserve_complete_scores_and_scope(self):
        # Verify that a new query or a different project never inherits scores.
        self.remember("atlas.colour", "蓝色信封", "project", ["蓝色信封", "envelope"])
        index = self.index()
        lexical = v3.lexical
        prepared = lexical.PreparedPointers(index)
        for query in (
            "ATLAS.colour",
            "keyholder",
            "蓝色信封",
            "？",
            "workflow lock",
            "blue envelope",
        ):
            for cwd in (self.project, self.outside):
                with self.subTest(query=query, cwd=cwd):
                    expected = lexical.score_pointers(index, query, 2, cwd)
                    got = lexical.score_pointers(index, query, 2, cwd, prepared=prepared)
                    self.assertEqual(expected, got)

    def test_warm_search_does_not_walk_stored_vectors_again(self):
        class CountedVector(list):
            visits = 0

            def __iter__(self):
                type(self).visits += 1
                return super().__iter__()

        index = self.index()
        for kind in ("cells", "nodes", "records"):
            for row in index[kind]:
                row["vector"] = CountedVector(row["vector"])
        reader = v3.Retriever(index)
        reader.recall("workflow.lock", self.project)
        CountedVector.visits = 0
        result = reader.recall("keyholder", self.project)
        self.assertEqual(["workflow.lock"], [r["key"] for r in result["entries"]])
        self.assertEqual(0, CountedVector.visits)

    def test_missing_source_never_spawns_git_and_a_restored_source_is_rechecked(self):
        self.remember("atlas.tracker", "Track shipments in Atlas.", "project", ["tracker"])
        self.service.rebuild()
        reader = v3.Retriever(v3.lexical.load_json(self.service.index_path))
        hidden = self.root / "temporarily-removed"
        self.project.rename(hidden)
        called = []
        real = subprocess.run

        def record(args, *pos, **kw):
            if str(self.project) in args:
                called.append(args[:3])
            return real(args, *pos, **kw)

        try:
            with patch.object(subprocess, "run", side_effect=record):
                result = reader.recall("atlas.tracker", self.project, 1, 0)
            self.assertEqual([], result["entries"])
            self.assertEqual("UNVERIFIED", result["needs_review"][0]["source_freshness"]["status"])
            self.assertEqual([], called)
        finally:
            hidden.rename(self.project)
        (entry,) = reader.recall("atlas.tracker", self.project, 1, 0)["entries"]
        self.assertEqual("CURRENT", entry["source_freshness"]["status"])

    def test_one_membership_check_per_scope_plus_both_verifications(self):
        self.remember(
            "workflow.lockbox", "The keyholder secures the safe.", "global", ["keyholder"]
        )
        reader = v3.Retriever(self.index())
        path = self.service.store / "global/active-index.json"
        opens = []
        real = Path.open

        def counted(file, *args, **kwargs):
            if file == path:
                opens.append(file)
            return real(file, *args, **kwargs)

        with patch.object(Path, "open", counted):
            result = reader.recall("keyholder", self.project, 2, 0)
        self.assertEqual(2, len(result["entries"]))
        self.assertLessEqual(len(opens), 3)
        with path.open("a") as changed:
            changed.write(" ")
        with self.assertRaisesRegex(ValueError, "STORE_DIRTY|ACTIVE_INDEX_CHANGED"):
            reader.recall("keyholder", self.project, 2, 0)

    def test_no_association_work_for_zero_budget(self):
        class Members(list):
            visits = 0

            def __iter__(self):
                type(self).visits += 1
                return super().__iter__()

        index = self.index()
        for node in index["nodes"]:
            node["record_ids"] = Members(node["record_ids"])
        reader = v3.Retriever(index)
        Members.visits = 0
        result = reader.recall("workflow.lock", self.project, 1, 0)
        self.assertEqual(["workflow.lock"], [r["key"] for r in result["entries"]])
        self.assertEqual([], result["associations"])
        self.assertEqual(0, Members.visits)

    def test_incremental_rebuild_keeps_chunk_order_in_linear_passes(self):
        class Chunks(list):
            passes = 0

            def __iter__(self):
                type(self).passes += 1
                return super().__iter__()

        class Encoder:
            lock = {"revision": "test"}

            def __init__(self, _):
                pass

            def chunks(self, text):
                return [text, "tail"]

            def encode(self, texts):
                return [[0.0, 1.0] if t == "tail" else [1.0, 0.0] for t in texts]

        for i in range(4):
            self.remember(f"workflow.ship{i}", f"Send via dock {i}.", "global", ["dispatch"])
        self.service.rebuild()
        args = self.service.store, self.service.state / "taxonomy.json", self.root / "encoder"
        with patch.object(v3, "LocalEncoder", Encoder):
            first = v3.build(*args)
            chunks = first["hybrid"]["chunks"] = Chunks(first["hybrid"]["chunks"])
            again = v3.build(*args, previous=first)
        self.assertEqual(chunks, again["hybrid"]["chunks"])
        self.assertEqual(8, again["build_statistics"]["embedding_chunks_reused"])
        self.assertLessEqual(Chunks.passes, 2)  # digest verification plus one grouping pass

    def test_large_batch_never_depends_on_two_live_pipes(self):
        self.remember("workflow.crate", "Blue cartons. " * 1000, "global", ["cartons"])
        self.index()
        git_calls = []
        real = subprocess.run

        def guarded(args, *pos, **kwargs):
            if args[0] == "git" and "cat-file" in args:
                self.assertNotIn(
                    "input", kwargs, "A full stdout pipe can stall a pending stdin write"
                )
                self.assertIsNotNone(kwargs.get("timeout"))
                git_calls.append(1)
            return real(args, *pos, **kwargs)

        with patch.object(subprocess, "run", guarded):
            index = v3.build(self.service.store, self.service.state / "taxonomy.json")
        self.assertTrue(git_calls)
        result = v3.Retriever(index).recall("workflow.crate", self.project, 1, 0)
        self.assertEqual(("Blue cartons. " * 1000).strip(), result["entries"][0]["body"])

    def test_build_reads_committed_objects_in_bounded_batches(self):
        self.remember("workflow.packing", "Use two labels.", "global", ["labels"])
        self.index()
        commands = []
        real = subprocess.run

        def count(args, *pos, **kw):
            if args[0] == "git" and ("show" in args or "cat-file" in args):
                commands.append(args[3])
            return real(args, *pos, **kw)

        with patch.object(subprocess, "run", count):
            built = v3.build(self.service.store, self.service.state / "taxonomy.json")
        self.assertLessEqual(len(commands), 2)
        reader = v3.Retriever(built)
        (item,) = reader.recall("workflow.packing", self.project, 1, 0)["entries"]
        self.assertEqual("Use two labels.", item["body"])

    def test_invalid_service_request_cannot_create_an_index(self):
        self.assertFalse(self.service.index_path.exists())
        with self.assertRaisesRegex(ValueError, "LIMIT_INVALID"):
            self.service.recall("ignored", True)
        self.assertFalse(self.service.index_path.exists())

    def test_unrequested_projects_do_not_enter_the_dense_search(self):
        # Synthetic encoder whose 2-D query is always the unit vector [1, 0].
        compared = []

        class MeteredMatrix(Matrix):
            def __matmul__(self, vec):
                compared.extend(self)
                return super().__matmul__(vec)

        class Encoder:
            lock = {"revision": "synthetic"}
            np = SimpleNamespace(asarray=MeteredMatrix)

            def __init__(self, _):
                pass

            def encode(self, texts):
                return [[1.0, 0.0] for _ in texts]

        self.remember("atlas.dispatch", "The carrier is north.", "project", ["dispatch"])
        index = self.index()
        chunks = [
            {"record_id": meta["id"], "vector": [0.6, 0.8] if meta["project_id"] else [1.0, 0.0]}
            for meta in index["records"]
        ]
        index["hybrid"].update(model_lock=Encoder.lock, model_directory="fixture", chunks=chunks)
        index.pop("index_digest")
        index["index_digest"] = v3.digest(index)
        with patch.object(v3, "LocalEncoder", Encoder):
            reader = v3.Retriever(index)
        public = reader.recall("workflow.lock", self.outside, 1, 0)
        self.assertEqual("workflow.lock", public["entries"][0]["key"])
        self.assertEqual([[1.0, 0.0]], compared)
        scoped = reader.recall("atlas.dispatch", self.project, 1, 0)
        self.assertEqual("atlas.dispatch", scoped["entries"][0]["key"])
        self.assertIn([0.6, 0.8], compared)

    def test_duplicate_original_facet_reuses_search_only_within_request(self):
        class Encoder:
            lock = {"revision": "synthetic"}
            calls = 0

            def __init__(self, _):
                self.np = SimpleNamespace(asarray=Matrix)

            def encode(self, texts):
                self.calls += len(texts)
                return [[1.0, 0.0] for _ in texts]

        ix = self.index()
        ix["hybrid"].update(
            model_lock=Encoder.lock,
            model_directory="dummy",
            chunks=[{"record_id": ix["records"][0]["id"], "vector": [1.0, 0.0]}],
        )
        ix.pop("index_digest")
        ix["index_digest"] = v3.digest(ix)
        with patch.object(v3, "LocalEncoder", Encoder):
            reader = v3.Retriever(ix)
        key = "workflow.lock"
        plan = dict(
            version=1,
            query=key,
            decision="search",
            goal=key,
            entities=[],
            constraints=[],
            facets=[dict(id="focus", query=key)],
        )
        for count in (1, 2):
            got = reader.recall(key, self.project, 1, 0, query_plan=plan)
            self.assertEqual(
                ["original", "focus"], got["entries"][0]["vector_pointer"]["query_ids"]
            )
            self.assertEqual(count, reader.encoder.calls)

    def test_build_reuses_verified_scope_for_generated_coverage(self):
        self.remember("workflow.queue", "The queue uses tickets.", "global", ["tickets"])
        self.index()
        real = subprocess.run
        calls = []

        def traced(args, *pos, **kw):
            if args[0] == "git" and "rev-parse" in args:
                calls.append(args)
            return real(args, *pos, **kw)

        lex = v3.lexical
        with patch.object(subprocess, "run", traced):
            index = lex.build_index(self.service.store, self.service.state / "taxonomy.json")
        self.assertLessEqual(len(calls), 3)
        report = lex.evaluate_index(index, lex.generated_evaluation_suite(index))
        self.assertEqual(lex.evaluation_summary(report), index["quality"]["generated_coverage"])

    def test_prepared_scores_reject_a_different_index_object(self):
        idx = self.index()
        lex = v3.lexical
        with self.assertRaisesRegex(lex.VectorError, "PREPARED_INDEX_MISMATCH"):
            lex.score_pointers(
                dict(idx), "keyholder", 1, self.project, prepared=lex.PreparedPointers(idx)
            )

    def test_build_rejects_head_moving_during_last_coverage_read(self):
        self.index()
        lex = v3.lexical
        evaluate = lex.evaluate_index

        def change_after_scoring(*args, **kwargs):
            report = evaluate(*args, **kwargs)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.service.store),
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "--allow-empty",
                    "-qm",
                    "synthetic change",
                ],
                check=True,
            )
            return report

        with patch.object(lex, "evaluate_index", change_after_scoring):
            with self.assertRaisesRegex(lex.VectorError, "INDEX_STALE"):
                lex.build_index(self.service.store, self.service.state / "taxonomy.json")
