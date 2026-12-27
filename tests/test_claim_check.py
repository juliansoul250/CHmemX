"""Synthetic contracts for the public CLI, service and MCP boundary."""

import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_service as fixtures
from test_query_plans import plan
from chmemx.mcp_server import dispatch, TOOLS


class PublicClaimCheck(unittest.TestCase):
    setUp = fixtures.ServiceAcceptance.setUp
    tearDown = fixtures.ServiceAcceptance.tearDown
    preference = fixtures.ServiceAcceptance.preference
    approve_upload = fixtures.ServiceAcceptance.approve_upload

    def call(self, name, **args):
        reply, _ = dispatch(
            self.service,
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            },
            True,
        )
        return reply["result"]["isError"], json.loads(reply["result"]["content"][0]["text"])

    def test_plan_gate_precedes_loading_the_model(self):
        props = next(t for t in TOOLS if t["name"] == "recall")["inputSchema"]["properties"]
        self.assertFalse(props["verify_claim"]["default"])
        with patch.object(self.service, "_reader", side_effect=AssertionError("unexpected read")):
            query = "What is the limit?"
            bad, result = self.call("recall", query=query, verify_claim=True)
            self.assertFalse(bad)
            self.assertEqual("NEEDS_UNDERSTANDING", result["status"])
            bad, result = self.call(
                "recall", query=query, verify_claim=True, query_plan=plan(query, decision="clarify")
            )
            self.assertFalse(bad)
            self.assertEqual("NEEDS_CLARIFICATION", result["status"])
            self.assertTrue(self.call("recall", query=query, verify_claim="true")[0])

    def test_fact_roundtrip_keeps_review_and_retry_contracts(self):
        key = "preference.parcel"
        args = dict(
            key=key,
            fact={
                "subject": "Sample",
                "attribute": "Weight",
                "value": "3 kg",
                "conditions": "Sealed",
            },
            source={"quote": "The sealed sample weighs 3 kg."},
            request_id="claim-fixture",
        )
        bad, draft = self.call("upload", **args)
        self.assertFalse(bad, draft)
        self.assertEqual([], self.service.recall(key)["entries"])
        self.assertEqual(draft["upload_id"], self.call("upload", **args)[1]["upload_id"])
        self.assertTrue(self.call("upload", value="conflicting", **args)[0])
        self.approve_upload(draft)
        bad, found = self.call("recall", query=key, query_plan=plan(key))
        self.assertFalse(bad)
        self.assertIn("Sealed", found["entries"][0]["body"])
        self.assertIn("3 kg", found["entries"][0]["body"])
        self.assertNotIn("support_revision", found["retrieval"])

    def test_absent_worker_never_returns_unverified_entries(self):
        self.approve_upload(self.service.upload(**self.preference()))
        with patch.dict(os.environ, {"CHMEMX_CLAIM_HOME": str(self.root / "missing")}):
            q = "preference.editor.theme"
            self.assertTrue(self.call("recall", query=q, query_plan=plan(q), verify_claim=True)[0])
            self.assertEqual(1, len(self.service.recall(q)["entries"]))

    def test_cli_can_abstain_without_optional_dependencies(self):
        q = "No facts available"
        spec = self.root / "query.json"
        spec.write_text(json.dumps(plan(q)), encoding="utf-8")
        p = subprocess.run(
            [
                sys.executable,
                "-IB",
                "-m",
                "chmemx.cli",
                "--store",
                str(self.service.store),
                "--cwd",
                str(self.project),
                "--agent-id",
                "source-alpha",
                "recall",
                q,
                "--query-plan",
                str(spec),
                "--verify-claim",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(0, p.returncode, p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual("insufficient", result["retrieval"]["answer_support"])
        self.assertEqual([], result["entries"])

    def test_warm_reader_rejects_nonobject_and_symlink_index(self):
        from chmemx.runtime import simple_memory as core

        self.service.recall("parcel")
        path = self.service.index_path
        original = path.read_bytes()
        path.write_bytes(b"[]")
        with self.assertRaises(core.MemoryError) as error:
            self.service.recall("parcel")
        self.assertEqual("STATE_INVALID", error.exception.code)
        path.unlink()
        copy = self.root / "copy.json"
        copy.write_bytes(original)
        try:
            path.symlink_to(copy)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable on this filesystem: {exc}")
        with self.assertRaises(core.MemoryError) as error:
            self.service.recall("parcel")
        self.assertEqual("STATE_UNAVAILABLE", error.exception.code)

    def test_claim_mode_retains_record_context_without_replacing_sentence_index(self):
        from chmemx.scripts import retrieval_v3 as v3

        class Encoder:
            lock = {"revision": "local-fixture"}

            def __init__(self, _):
                pass

            def chunks(self, body):
                return body.split(". ")

            def record_chunks(self, body):
                return [body]

            def encode(self, texts):
                return [[1.0, 0.0] for _ in texts]

        self.approve_upload(
            self.service.upload(**self.preference(value="Drafts are blue. Final copies are red."))
        )
        self.service.model_dir = self.root / "fake-encoder"
        with patch.object(v3, "LocalEncoder", Encoder):
            self.service.rebuild()
            original = self.service.index_path.read_bytes()
            index = json.loads(original)
            self.assertEqual(2, len(index["hybrid"]["chunks"]))
            self.service.rebuild(claim=True)
            self.assertEqual(original, self.service.index_path.read_bytes())
            claim = json.loads((self.service.state / "index-claim-r4.json").read_bytes())
            self.assertEqual(1, len(claim["hybrid"]["chunks"]))
            self.assertNotEqual(
                index["hybrid"]["chunking_recipe"], claim["hybrid"]["chunking_recipe"]
            )
            self.assertNotIn("Drafts are blue", json.dumps(claim))
            self.assertNotEqual(
                index["records"][0]["embedding_input_digest"],
                claim["records"][0]["embedding_input_digest"],
            )
