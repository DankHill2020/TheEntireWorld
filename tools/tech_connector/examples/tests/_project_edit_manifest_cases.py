from __future__ import annotations

import json
import tempfile
from pathlib import Path

from tech_connector.services.project_edit_agent_service import (
    ProjectEditPlan,
    build_project_edit_artifact_file_stages,
    build_project_edit_artifact_manifest_stage,
    build_project_edit_cross_file_failure_notes,
    build_project_edit_multi_file_candidate,
    build_project_edit_requirement_coverage,
    complete_project_edit_integration_contract_response,
    compose_project_edit_incremental_manifest_response,
    extract_project_edit_artifact_requirements,
    parse_project_edit_artifact_manifest,
    project_edit_artifact_architecture_requires_coder,
    project_edit_file_worker_model_override,
    project_edit_file_worker_profile,
    validate_project_edit_integration_contract_response,
)


class _ArtifactManifestChecks:
    """Define artifacts, assign requirements, and validate ownership and dependencies."""

    def test_generated_artifact_manifest_is_validated_and_dependency_ordered(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            response = json.dumps({
                "files": [
                    {
                        "path": "tech_connector/examples/tests/test_scheduler.py",
                        "purpose": "Prove scheduling and recovery.",
                        "requirements": ["cycle rejection", "journal replay"],
                        "public_symbols": [],
                        "depends_on": ["tech_connector/services/execution/scheduler.py"],
                        "is_test": True,
                    },
                    {
                        "path": "tech_connector/services/execution/scheduler.py",
                        "purpose": "Execute dependency graphs.",
                        "requirements": ["deterministic topological scheduling"],
                        "public_symbols": ["DependencyScheduler"],
                        "depends_on": [],
                        "is_test": False,
                    },
                ]
            })

            manifest, errors = parse_project_edit_artifact_manifest(
                response,
                project_root=root,
            )

        self.assertEqual([], errors)
        self.assertEqual(
            [
                "tech_connector/services/execution/scheduler.py",
                "tech_connector/examples/tests/test_scheduler.py",
            ],
            [item["path"] for item in manifest],
        )

    def test_generated_artifact_manifest_rejects_unsafe_paths_and_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            unsafe, unsafe_errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "files": [
                        {
                            "path": ".cache/runtime.py",
                            "purpose": "Unsafe.",
                            "requirements": ["bad path"],
                            "public_symbols": [],
                            "depends_on": [],
                            "is_test": False,
                        },
                        {
                            "path": "tests/test_runtime.py",
                            "purpose": "Test.",
                            "requirements": ["proof"],
                            "public_symbols": [],
                            "depends_on": [],
                            "is_test": True,
                        },
                    ]
                }),
                project_root=root,
            )
            cyclic, cyclic_errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "files": [
                        {
                            "path": "pkg/a.py",
                            "purpose": "A.",
                            "requirements": ["A"],
                            "public_symbols": ["A"],
                            "depends_on": ["pkg/b.py"],
                            "is_test": False,
                        },
                        {
                            "path": "pkg/b.py",
                            "purpose": "B.",
                            "requirements": ["B"],
                            "public_symbols": ["B"],
                            "depends_on": ["pkg/a.py"],
                            "is_test": False,
                        },
                        {
                            "path": "tests/test_b.py",
                            "purpose": "Proof.",
                            "requirements": ["test B"],
                            "public_symbols": [],
                            "depends_on": ["pkg/b.py"],
                            "is_test": True,
                        },
                    ]
                }),
                project_root=root,
            )

        self.assertEqual([], unsafe)
        self.assertTrue(any("unsafe" in error.lower() for error in unsafe_errors))
        self.assertEqual([], cyclic)
        self.assertTrue(any("cycle" in error.lower() for error in cyclic_errors))

    def test_generated_artifact_manifest_normalizes_declared_test_path(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": [
                        "Runtime.commit() and Runtime.recover() share one atomic journal format."
                    ],
                    "files": [
                        {
                            "path": "pkg/runtime.py",
                            "purpose": "Runtime.",
                            "requirements": ["execute"],
                            "public_symbols": ["Runtime"],
                            "depends_on": [],
                            "is_test": False,
                        },
                        {
                            "path": "runtime_tests.py",
                            "purpose": "Proof.",
                            "requirements": ["test execution"],
                            "public_symbols": [],
                            "depends_on": ["pkg/runtime.py"],
                            "is_test": True,
                        },
                    ]
                }),
                project_root=root,
            )

        self.assertEqual([], errors)
        self.assertEqual(
            "tech_connector/examples/tests/test_runtime_tests.py",
            manifest[1]["path"],
        )

    def test_generated_artifact_manifest_matches_existing_src_and_test_layout(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "tech_connector").mkdir()
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "files": [
                        {
                            "path": "src/tech_connector/runtime.py",
                            "purpose": "Runtime.",
                            "requirements": ["execute"],
                            "public_symbols": ["Runtime"],
                            "depends_on": ["hashlib", "pathlib"],
                            "is_test": False,
                        },
                        {
                            "path": "tests/test_runtime.py",
                            "purpose": "Unittest proof.",
                            "requirements": ["prove execution"],
                            "public_symbols": [],
                            "depends_on": ["src/tech_connector/runtime.py"],
                            "is_test": True,
                        },
                    ]
                }),
                project_root=root,
            )

        self.assertEqual([], errors)
        self.assertEqual("tech_connector/runtime.py", manifest[0]["path"])
        self.assertEqual([], manifest[0]["depends_on"])
        self.assertEqual(
            "tech_connector/examples/tests/test_runtime.py",
            manifest[1]["path"],
        )

    def test_generated_artifact_requirement_ledger_preserves_compound_request(self) -> None:
        ledger = extract_project_edit_artifact_requirements(
            "Build a scheduler. It must provide cycle detection, bounded concurrency, "
            "and crash recovery. Return tests. Do not touch live files."
        )

        self.assertEqual(["R1", "R2", "R3", "R4", "R5", "R6"], [item["id"] for item in ledger])
        self.assertTrue(any("bounded concurrency" in item["text"] for item in ledger))
        safety = next(item for item in ledger if "Do not touch live files" in item["text"])
        self.assertEqual("workflow", safety["scope"])
        tests = next(item for item in ledger if item["text"] == "Return tests")
        self.assertEqual("artifact", tests["scope"])

    def test_delivery_requirements_are_not_assigned_to_generated_files(self) -> None:
        ledger = extract_project_edit_artifact_requirements(
            "Build an incremental decoder. Include cancellation. "
            "Do not modify live project files; execute in a disposable workspace. "
            "Return all generated code, repair logs, per-stage timings, and a requirement coverage matrix."
        )
        artifact_ids = [
            item["id"] for item in ledger if item["scope"] == "artifact"
        ]
        workflow_ids = [
            item["id"] for item in ledger if item["scope"] == "workflow"
        ]
        files = [
            {
                "path": "pkg/decoder.py",
                "purpose": "Own incremental decoding and cancellation.",
                "requirements": [],
                "requirement_ids": artifact_ids,
                "public_symbols": ["Decoder.feed", "Decoder.cancel"],
                "contracts": ["feed is incremental and cancel is idempotent"],
                "algorithm_steps": ["buffer bounded chunks", "observe cancellation"],
                "validation_steps": ["assert chunks decode", "assert cancellation stops work"],
                "depends_on": [],
                "is_test": False,
            },
            {
                "path": "tech_connector/examples/tests/test_decoder.py",
                "purpose": "Prove decoding and cancellation.",
                "requirements": [],
                "requirement_ids": artifact_ids,
                "public_symbols": [],
                "contracts": ["call Decoder public methods"],
                "algorithm_steps": ["feed chunks", "cancel between chunks"],
                "validation_steps": ["assert decoded events", "assert bounded stop"],
                "depends_on": ["pkg/decoder.py"],
                "is_test": True,
            },
        ]
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": [
                        "Decoder owns feed(bytes) and cancel(); cancellation is idempotent "
                        "and tests call those exact methods."
                    ],
                    "files": files,
                }),
                project_root=root,
                requirement_ledger=ledger,
                strict_architecture=True,
            )

        self.assertEqual([], errors)
        assigned_ids = {
            requirement_id
            for item in manifest
            for requirement_id in item["requirement_ids"]
        }
        self.assertTrue(set(artifact_ids).issubset(assigned_ids))
        self.assertTrue(set(workflow_ids).isdisjoint(assigned_ids))
        coverage = build_project_edit_requirement_coverage(manifest, ledger)
        workflow_rows = [item for item in coverage if item["scope"] == "workflow"]
        self.assertTrue(all(item["system_owners"] == ["project_edit_flow"] for item in workflow_rows))
        self.assertTrue(all(not item["production_owners"] for item in workflow_rows))

    def test_complex_artifact_architecture_starts_with_coder_capacity(self) -> None:
        small = [
            {"id": "R1", "text": "Add one typed helper.", "scope": "artifact"},
            {"id": "R2", "text": "Return per-stage timings.", "scope": "workflow"},
        ]
        complex_ledger = [
            {
                "id": f"R{index}",
                "text": f"Implement independent behavior {index} with failure recovery.",
                "scope": "artifact",
            }
            for index in range(1, 9)
        ]

        self.assertFalse(project_edit_artifact_architecture_requires_coder(small))
        self.assertTrue(project_edit_artifact_architecture_requires_coder(complex_ledger))
        self.assertEqual("standard", project_edit_file_worker_profile(1))
        self.assertEqual("standard", project_edit_file_worker_profile(2))
        self.assertEqual("standard", project_edit_file_worker_profile(3))
        self.assertEqual("", project_edit_file_worker_model_override(2, {}))
        self.assertEqual(
            "",
            project_edit_file_worker_model_override(
                3,
                {"code_model": "ollama:qwen2.5-coder:7b"},
            ),
        )
        self.assertEqual(
            "",
            project_edit_file_worker_model_override(
                3,
                {"semantic_alignment_model": "ollama:custom:8b"},
            ),
        )

    def test_shared_undefined_contract_is_returned_to_architecture(self) -> None:
        generated = [
            (
                "C:/tmp/pkg/reader.py",
                "",
                "class Record:\n    pass\n",
            ),
            (
                "C:/tmp/pkg/writer.py",
                "",
                "class Record:\n    pass\n",
            ),
            (
                "C:/tmp/tests/test_contract.py",
                "",
                "def test_one():\n    Record()\n\ndef test_two():\n    Record()\n",
            ),
        ]
        notes = build_project_edit_cross_file_failure_notes(
            generated,
            [
                "Generated callables reference undefined names in "
                "test_one, test_two: Record"
            ],
        )

        self.assertEqual(1, len(notes))
        self.assertIn("multiple modules", notes[0])
        self.assertIn("canonical production owner", notes[0])

    def test_generated_artifact_manifest_assigns_missing_ledger_ids(self) -> None:
        ledger = [
            {"id": "R1", "text": "Build runtime."},
            {"id": "R2", "text": "Prove recovery."},
        ]
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": [
                        "Runtime.commit() and Runtime.recover() share one atomic journal format."
                    ],
                    "files": [
                        {
                            "path": "runtime.py",
                            "purpose": "Runtime.",
                            "requirements": ["Build runtime."],
                            "requirement_ids": ["1"],
                            "public_symbols": ["Runtime"],
                            "depends_on": [],
                            "is_test": False,
                        },
                        {
                            "path": "runtime_tests.py",
                            "purpose": "Proof.",
                            "requirements": ["Test runtime."],
                            "requirement_ids": ["1"],
                            "public_symbols": [],
                            "depends_on": ["runtime.py"],
                            "is_test": True,
                        },
                    ]
                }),
                project_root=root,
                requirement_ledger=ledger,
            )

        self.assertEqual([], errors)
        self.assertEqual({"R1", "R2"}, {
            requirement_id
            for item in manifest
            for requirement_id in item["requirement_ids"]
        })
        test_file = next(item for item in manifest if item["is_test"])
        self.assertIn("R2", test_file["requirement_ids"])

    def test_strict_artifact_architecture_requires_implementation_and_test_ownership(self) -> None:
        ledger = [
            {"id": "R1", "text": "Persist state atomically."},
            {"id": "R2", "text": "Recover an interrupted operation."},
        ]
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": [
                        "Runtime.commit() and Runtime.recover() share one atomic journal format."
                    ],
                    "files": [
                        {
                            "path": "pkg/runtime.py",
                            "purpose": "Own atomic persistence and recovery.",
                            "requirements": [item["text"] for item in ledger],
                            "requirement_ids": ["R1", "R2"],
                            "public_symbols": ["Runtime.commit", "Runtime.recover"],
                            "contracts": ["commit is atomic", "recover is idempotent"],
                            "algorithm_steps": ["write journal", "replace snapshot", "replay tail"],
                            "validation_steps": ["round-trip state"],
                            "depends_on": [],
                            "is_test": False,
                        },
                        {
                            "path": "tech_connector/examples/tests/test_runtime.py",
                            "purpose": "Prove normal and interrupted behavior.",
                            "requirements": [item["text"] for item in ledger],
                            "requirement_ids": ["R1", "R2"],
                            "public_symbols": [],
                            "contracts": ["call Runtime public API"],
                            "algorithm_steps": ["arrange temporary state", "interrupt", "recover"],
                            "validation_steps": ["assert committed state", "assert replay is idempotent"],
                            "depends_on": ["pkg/runtime.py"],
                            "is_test": True,
                        },
                    ]
                }),
                project_root=root,
                requirement_ledger=ledger,
                strict_architecture=True,
            )

        self.assertEqual([], errors)
        self.assertEqual(2, len(manifest))
        coverage = build_project_edit_requirement_coverage(manifest, ledger)
        self.assertTrue(all(item["status"] == "verified" for item in coverage))
        self.assertTrue(all(item["production_owners"] for item in coverage))
        self.assertTrue(all(item["test_owners"] for item in coverage))

    def test_strict_artifact_architecture_rejects_silent_ownership_and_duplicate_tests(self) -> None:
        ledger = [{"id": "R1", "text": "Decode bounded frames."}]
        files = [
            {
                "path": "pkg/decoder.py",
                "purpose": "Decode frames.",
                "requirements": ["Decode bounded frames."],
                "requirement_ids": ["R1"],
                "public_symbols": ["Decoder.feed"],
                "contracts": ["feed accepts chunks and returns immutable events"],
                "algorithm_steps": ["scan once"],
                "validation_steps": ["bounded-buffer assertion"],
                "depends_on": [],
                "is_test": False,
            },
            *[
                {
                    "path": f"tech_connector/examples/tests/test_decoder_{suffix}.py",
                    "purpose": "Prove decoding.",
                    "requirements": ["Decode bounded frames."],
                    "requirement_ids": ["R1"],
                    "public_symbols": [],
                    "contracts": ["call Decoder.feed"],
                    "algorithm_steps": ["feed hostile chunks"],
                    "validation_steps": ["assert bounded memory"],
                    "depends_on": ["pkg/decoder.py"],
                    "is_test": True,
                }
                for suffix in ("a", "b")
            ],
        ]
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": [
                        "Decoder.feed(data: bytes) is the sole boundary and consumes the shared frame field order."
                    ],
                    "files": files,
                }),
                project_root=root,
                requirement_ledger=ledger,
                strict_architecture=True,
            )

        self.assertEqual([], manifest)
        self.assertTrue(any("duplicates test responsibility" in error for error in errors))

    def test_strict_artifact_architecture_merges_partial_rows_for_one_file(self) -> None:
        ledger = [
            {"id": "R1", "text": "Decode bounded frames."},
            {"id": "R2", "text": "Recover after malformed input."},
        ]
        production_row = {
            "path": "pkg/decoder.py",
            "purpose": "Own bounded decoding.",
            "requirements": ["Decode bounded frames."],
            "requirement_ids": ["R1"],
            "public_symbols": ["Decoder.feed"],
            "contracts": ["feed returns immutable events"],
            "algorithm_steps": ["scan each byte once"],
            "validation_steps": ["assert bounded buffering"],
            "depends_on": [],
            "is_test": False,
        }
        recovery_row = {
            **production_row,
            "purpose": "Own malformed-input recovery.",
            "requirements": ["Recover after malformed input."],
            "requirement_ids": ["R2"],
            "public_symbols": ["Decoder.reset"],
            "contracts": ["reset discards only the invalid frame"],
            "algorithm_steps": ["resume at the next sync marker"],
            "validation_steps": ["assert later frames still decode"],
        }
        test_row = {
            "path": "tech_connector/examples/tests/test_decoder.py",
            "purpose": "Prove decoding and recovery.",
            "requirements": [item["text"] for item in ledger],
            "requirement_ids": ["R1", "R2"],
            "public_symbols": [],
            "contracts": ["call only Decoder public methods"],
            "algorithm_steps": ["feed valid and malformed chunks"],
            "validation_steps": ["assert events and recovery"],
            "depends_on": ["pkg/decoder.py"],
            "is_test": True,
        }

        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": [
                        "Decoder.feed(data: bytes) and Decoder.reset() use the shared frame field order; tests reuse the same instance."
                    ],
                    "files": [production_row, recovery_row, test_row],
                }),
                project_root=root,
                requirement_ledger=ledger,
                strict_architecture=True,
            )

        self.assertEqual([], errors)
        self.assertEqual(2, len(manifest))
        production = next(item for item in manifest if not item["is_test"])
        self.assertEqual(["R1", "R2"], production["requirement_ids"])
        self.assertEqual(["Decoder.feed", "Decoder.reset"], production["public_symbols"])
        self.assertIn("malformed-input recovery", production["purpose"])

    def test_artifact_dependency_reconciles_an_unambiguous_file_name(self) -> None:
        ledger = [{"id": "R1", "text": "Resolve configuration before decoding."}]
        files = [
            {
                "path": "pkg/config.py",
                "purpose": "Own decoder configuration.",
                "requirements": ["Resolve configuration before decoding."],
                "requirement_ids": ["R1"],
                "public_symbols": ["DecoderConfig"],
                "contracts": ["configuration is immutable"],
                "algorithm_steps": ["validate bounds once"],
                "validation_steps": ["assert invalid bounds fail"],
                "depends_on": [],
                "is_test": False,
            },
            {
                "path": "pkg/decoder.py",
                "purpose": "Consume validated configuration.",
                "requirements": ["Resolve configuration before decoding."],
                "requirement_ids": ["R1"],
                "public_symbols": ["Decoder"],
                "contracts": ["Decoder requires DecoderConfig"],
                "algorithm_steps": ["store validated configuration"],
                "validation_steps": ["assert configuration is retained"],
                "depends_on": ["config.py"],
                "is_test": False,
            },
            {
                "path": "tech_connector/examples/tests/test_decoder.py",
                "purpose": "Prove configuration integration.",
                "requirements": ["Resolve configuration before decoding."],
                "requirement_ids": ["R1"],
                "public_symbols": [],
                "contracts": ["construct Decoder from DecoderConfig"],
                "algorithm_steps": ["construct and inspect decoder"],
                "validation_steps": ["assert public behavior"],
                "depends_on": ["decoder.py"],
                "is_test": True,
            },
        ]

        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": [
                        "DecoderConfig is immutable, owned by pkg/config.py, and required by Decoder(config)."
                    ],
                    "files": files,
                }),
                project_root=root,
                requirement_ledger=ledger,
                strict_architecture=True,
            )

        self.assertEqual([], errors)
        decoder = next(item for item in manifest if item["path"] == "pkg/decoder.py")
        proof = next(item for item in manifest if item["is_test"])
        self.assertEqual(["pkg/config.py"], decoder["depends_on"])
        self.assertIn("pkg/decoder.py", proof["depends_on"])

    def test_strict_architecture_rejects_paths_as_integration_contracts(self) -> None:
        ledger = [{"id": "R1", "text": "Share one immutable record."}]
        files = [
            {
                "path": "pkg/model.py",
                "purpose": "Own the record.",
                "requirements": ["Share one immutable record."],
                "requirement_ids": ["R1"],
                "public_symbols": ["Record"],
                "contracts": ["Record is immutable"],
                "algorithm_steps": ["store validated fields"],
                "validation_steps": ["assert mutation fails"],
                "depends_on": [],
                "is_test": False,
            },
            {
                "path": "tech_connector/examples/tests/test_model.py",
                "purpose": "Prove the record contract.",
                "requirements": ["Share one immutable record."],
                "requirement_ids": ["R1"],
                "public_symbols": [],
                "contracts": ["construct Record"],
                "algorithm_steps": ["construct and attempt mutation"],
                "validation_steps": ["assert mutation fails"],
                "depends_on": ["pkg/model.py"],
                "is_test": True,
            },
        ]
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": ["C:/tmp/contracts.py"],
                    "files": files,
                }),
                project_root=root,
                requirement_ledger=ledger,
                strict_architecture=True,
            )

        self.assertEqual([], manifest)
        self.assertTrue(any("file paths" in error for error in errors))
        self.assertTrue(any("callable signature" in error for error in errors))

    def test_incremental_architecture_composes_local_file_work_packets(self) -> None:
        ledger = [
            {"id": "R1", "text": "Decode records.", "scope": "artifact"},
            {"id": "R2", "text": "Return timing details.", "scope": "workflow"},
        ]
        contract_response = json.dumps({
            "integration_contracts": {
                "canonical_owners": ["Record is owned by pkg/model.py"],
                "signatures": ["decode(data: bytes, limit: int = 8) -> Record"],
                "shared_invariants": ["retained bytes never exceed limit"],
                "data_layout": ["field order is marker then payload length then payload"],
                "errors": ["invalid input raises ValueError"],
            },
        })
        file_map_response = json.dumps({
            "files": [
                {
                    "path": "pkg/decoder.py",
                    "purpose": "Decode records.",
                    "requirement_ids": ["R1"],
                    "public_symbols": ["decode"],
                    "depends_on": [],
                    "is_test": False,
                },
                {
                    "path": "tech_connector/examples/tests/test_decoder.py",
                    "purpose": "Prove decoding.",
                    "requirement_ids": ["R1"],
                    "public_symbols": [],
                    "depends_on": ["pkg/decoder.py"],
                    "is_test": True,
                },
            ],
        })

        response, errors = compose_project_edit_incremental_manifest_response(
            contract_response,
            file_map_response,
            ledger,
        )
        payload = json.loads(response)

        self.assertEqual([], errors)
        self.assertEqual(2, len(payload["files"]))
        self.assertIn("Implement Decode records.", payload["files"][0]["algorithm_steps"])
        self.assertIn("Prove Decode records.", payload["files"][1]["algorithm_steps"])
        self.assertNotIn("R2", payload["files"][0]["requirement_ids"])

    def test_disposable_artifact_contract_builds_one_worker_per_manifest_file(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            plan = ProjectEditPlan(
                prompt=(
                    "Create complete multi-file implementation code and tests. "
                    "Do not modify live project files; materialize only in a disposable workspace."
                ),
                discovery={"project_roots": [root]},
                discovery_context="",
                model_prompt="",
            )
            manifest = [
                {
                    "path": "pkg/runtime.py",
                    "absolute_path": str(Path(root) / "pkg" / "runtime.py"),
                    "purpose": "Runtime.",
                    "requirements": ["execute work"],
                    "public_symbols": ["Runtime"],
                    "depends_on": [],
                    "is_test": False,
                },
                {
                    "path": "tests/test_runtime.py",
                    "absolute_path": str(Path(root) / "tests" / "test_runtime.py"),
                    "purpose": "Proof.",
                    "requirements": ["prove execution"],
                    "public_symbols": [],
                    "depends_on": ["pkg/runtime.py"],
                    "is_test": True,
                },
            ]

            manifest_stage = build_project_edit_artifact_manifest_stage(plan)
            file_stages = build_project_edit_artifact_file_stages(plan, manifest)

        self.assertIsNotNone(manifest_stage)
        self.assertEqual(2, len(file_stages))
        self.assertIn("Return raw Python only", file_stages[0][2].user_prompt)
        self.assertIn("substantive unittest coverage", file_stages[1][2].user_prompt)
        self.assertTrue(all(stage.num_predict == -1 for _path, _source, stage in file_stages))

    def test_multi_file_candidate_creates_new_files_and_modifies_existing_files(self) -> None:
        payload = json.loads(build_project_edit_multi_file_candidate([
            ("C:/project/pkg/new_file.py", "", "VALUE = 1\n"),
            ("C:/project/pkg/existing.py", "VALUE = 1\n", "VALUE = 2\n"),
        ]))

        self.assertEqual("create", payload["changes"][0]["action"])
        self.assertEqual("modify", payload["changes"][1]["action"])

    def test_incremental_file_map_repairs_missing_behavioral_test_owner(self) -> None:
        contract = json.dumps(
            {
                "integration_contracts": {
                    "canonical_owners": ["Scheduler"],
                    "signatures": ["schedule(task_id: str) -> None"],
                    "shared_invariants": ["Task IDs are unique."],
                    "data_layout": ["checkpoint JSON contains version and tasks"],
                    "errors": ["Duplicate task IDs raise ValueError."],
                }
            }
        )
        file_map = json.dumps(
            {
                "files": [
                    {
                        "path": "tech_connector/examples/scheduler.py",
                        "purpose": "Scheduler runtime.",
                        "requirement_ids": ["R1"],
                        "public_symbols": ["Scheduler"],
                        "depends_on": [],
                        "is_test": False,
                    }
                ]
            }
        )
        ledger = [{"id": "R1", "text": "Build the scheduler", "scope": "artifact"}]

        combined, errors = compose_project_edit_incremental_manifest_response(
            contract,
            file_map,
            ledger,
        )
        payload = json.loads(combined)

        self.assertEqual([], errors)
        self.assertTrue(payload["deterministic_repairs"])
        self.assertEqual(2, len(payload["files"]))
        self.assertTrue(payload["files"][-1]["is_test"])
        self.assertEqual(
            ["tech_connector/examples/scheduler.py"],
            payload["files"][-1]["depends_on"],
        )

    def test_strict_manifest_does_not_extract_sync_from_async(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            payload = {
                "integration_contracts": [
                    "signatures: reload_async(name: str) -> bool",
                    "data_layout: generation record field order is name then version",
                    "errors: reload failures return False",
                ],
                "files": [
                    {
                        "path": "tech_connector/examples/reloader.py",
                        "purpose": "Async reloader.",
                        "requirements": ["Create an async plugin reloader"],
                        "requirement_ids": ["R1"],
                        "public_symbols": ["reload_async"],
                        "contracts": ["reload_async(name: str) -> bool"],
                        "algorithm_steps": ["Drain calls and swap generations."],
                        "validation_steps": ["Import and inspect reload_async."],
                        "depends_on": [],
                        "is_test": False,
                    },
                    {
                        "path": "tech_connector/examples/tests/test_reloader.py",
                        "purpose": "Reloader proof.",
                        "requirements": ["Create an async plugin reloader"],
                        "requirement_ids": ["R1"],
                        "public_symbols": [],
                        "contracts": ["Call reload_async."],
                        "algorithm_steps": ["Prove generation swaps."],
                        "validation_steps": ["Run unittest."],
                        "depends_on": ["tech_connector/examples/reloader.py"],
                        "is_test": True,
                    },
                ],
            }
            _manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps(payload),
                project_root=root,
                requirement_ledger=[
                    {
                        "id": "R1",
                        "text": "Create an async plugin reloader",
                        "scope": "artifact",
                    }
                ],
                strict_architecture=True,
            )

        self.assertFalse(any("protocol terms: sync" in error for error in errors))

    def test_integration_contract_gate_requires_explicit_crc(self) -> None:
        response = json.dumps(
            {
                "integration_contracts": {
                    "canonical_owners": ["EventLog"],
                    "signatures": ["append(data: bytes) -> int"],
                    "shared_invariants": ["Sequence IDs increase."],
                    "data_layout": ["frame field order is length then payload"],
                    "errors": ["Corruption raises ValueError."],
                }
            }
        )
        errors = validate_project_edit_integration_contract_response(
            response,
            [
                {
                    "id": "R1",
                    "text": "Build CRC-framed binary event records",
                    "scope": "artifact",
                }
            ],
        )

        self.assertTrue(any("protocol terms: crc" in error for error in errors))

    def test_integration_contract_gate_requires_async_observer_and_drain_mechanism(self) -> None:
        response = json.dumps({
            "integration_contracts": {
                "canonical_owners": ["CallDrainer"],
                "signatures": ["drain_in_flight_calls(module_path)"],
                "shared_invariants": ["in_flight_calls reaches zero before swap"],
                "data_layout": ["ModuleState stores in_flight_calls as int"],
                "errors": ["Drain failures raise RuntimeError"],
            }
        })

        errors = validate_project_edit_integration_contract_response(
            response,
            [{
                "id": "R1",
                "text": (
                    "Build an async reloader that drains in-flight calls and emits "
                    "observer events."
                ),
                "scope": "artifact",
            }],
        )

        self.assertTrue(any("async, observer" in error for error in errors))
        self.assertTrue(any("wait/wake" in error for error in errors))
        self.assertTrue(any("observer registration" in error for error in errors))

        completed, fixes = complete_project_edit_integration_contract_response(
            response,
            [{
                "id": "R1",
                "text": (
                    "Build an async reloader that drains in-flight calls and emits "
                    "observer events."
                ),
                "scope": "artifact",
            }],
        )
        self.assertEqual(
            [],
            validate_project_edit_integration_contract_response(
                completed,
                [{
                    "id": "R1",
                    "text": (
                        "Build an async reloader that drains in-flight calls and emits "
                        "observer events."
                    ),
                    "scope": "artifact",
                }],
            ),
        )
        self.assertEqual(2, len(fixes))

    def test_production_manifest_drops_misdeclared_test_dependency(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            payload = {
                "integration_contracts": [
                    "signatures: append_record(data: bytes) -> int",
                    "data_layout: frame field order is length then payload",
                    "errors: invalid frames raise ValueError",
                ],
                "files": [
                    {
                        "path": "tech_connector/examples/event_log.py",
                        "purpose": "Event log.",
                        "requirements": ["Build an event log"],
                        "requirement_ids": ["R1"],
                        "public_symbols": ["append_record"],
                        "contracts": ["append_record(data: bytes) -> int"],
                        "algorithm_steps": ["Append one framed record."],
                        "validation_steps": ["Import and inspect append_record."],
                        "depends_on": ["temp_directory_tests.py"],
                        "is_test": False,
                    },
                    {
                        "path": "tech_connector/examples/tests/test_event_log.py",
                        "purpose": "Event log proof.",
                        "requirements": ["Build an event log"],
                        "requirement_ids": ["R1"],
                        "public_symbols": [],
                        "contracts": ["Call append_record."],
                        "algorithm_steps": ["Prove append and recovery."],
                        "validation_steps": ["Run unittest."],
                        "depends_on": ["tech_connector/examples/event_log.py"],
                        "is_test": True,
                    },
                ],
            }
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps(payload),
                project_root=root,
                requirement_ledger=[
                    {"id": "R1", "text": "Build an event log", "scope": "artifact"}
                ],
                strict_architecture=True,
            )

        self.assertEqual([], errors)
        production = next(item for item in manifest if not item["is_test"])
        self.assertEqual([], production["depends_on"])

    def test_strict_manifest_collapses_absent_dependency_into_owner(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            payload = {
                "integration_contracts": [
                    "signatures: reload(name: str) -> bool",
                    "data_layout: generation record field order is name then version",
                    "errors: reload failure triggers rollback and returns False",
                ],
                "files": [
                    {
                        "path": "tech_connector/hot_reloader.py",
                        "purpose": "Hot reload runtime.",
                        "requirements": ["Build hot reload with rollback"],
                        "requirement_ids": ["R1"],
                        "public_symbols": ["reload"],
                        "contracts": ["reload(name: str) -> bool"],
                        "algorithm_steps": ["Drain, swap, and roll back."],
                        "validation_steps": ["Import and inspect reload."],
                        "depends_on": ["src/tech_connector/rollback_handler.py"],
                        "is_test": False,
                    },
                    {
                        "path": "tech_connector/examples/tests/test_hot_reloader.py",
                        "purpose": "Hot reload proof.",
                        "requirements": ["Build hot reload with rollback"],
                        "requirement_ids": ["R1"],
                        "public_symbols": [],
                        "contracts": ["Call reload."],
                        "algorithm_steps": ["Prove rollback."],
                        "validation_steps": ["Run unittest."],
                        "depends_on": ["tech_connector/hot_reloader.py"],
                        "is_test": True,
                    },
                ],
            }
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps(payload),
                project_root=root,
                requirement_ledger=[
                    {
                        "id": "R1",
                        "text": "Build hot reload with rollback",
                        "scope": "artifact",
                    }
                ],
                strict_architecture=True,
            )

        self.assertEqual([], errors)
        production = next(item for item in manifest if not item["is_test"])
        self.assertEqual([], production["depends_on"])
        self.assertIn(
            "rollback_handler.py",
            production["dependency_repairs"][0],
        )

    def test_artifact_manifest_rejects_test_redeclaration_of_production_api(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "files": [
                        {
                            "path": "tech_connector/services/generated/worker.py",
                            "purpose": "Own production behavior.",
                            "requirements": ["reload plugins"],
                            "public_symbols": ["HotReloader(module_path)"],
                            "depends_on": [],
                            "is_test": False,
                        },
                        {
                            "path": "tech_connector/examples/tests/test_worker.py",
                            "purpose": "Prove production behavior.",
                            "requirements": ["reload plugins"],
                            "public_symbols": [
                                "HotReloader(module_path)",
                                "TestHotReloader.test_reload()",
                            ],
                            "depends_on": [
                                "tech_connector/services/generated/worker.py"
                            ],
                            "is_test": True,
                        },
                    ]
                }),
                project_root=root,
            )

        self.assertEqual([], manifest)
        self.assertTrue(any("import production APIs" in error for error in errors))

    def test_strict_artifact_manifest_compacts_six_files_without_losing_contracts(self) -> None:
        files = []
        for index in range(5):
            files.append({
                "path": f"tech_connector/services/generated/part_{index}.py",
                "purpose": f"Own behavior {index}.",
                "requirements": [f"behavior {index}"],
                "public_symbols": [f"run_{index}(value)"],
                "contracts": [f"run_{index}(value) returns value"],
                "algorithm_steps": [f"process behavior {index}"],
                "validation_steps": [f"verify behavior {index}"],
                "depends_on": [],
                "is_test": False,
            })
        files.append({
            "path": "tech_connector/examples/tests/test_parts.py",
            "purpose": "Prove all behavior.",
            "requirements": ["all behavior"],
            "public_symbols": ["TestParts.test_all()"],
            "contracts": ["TestParts.test_all() returns None"],
            "algorithm_steps": ["exercise all public APIs"],
            "validation_steps": ["run focused unittest"],
            "depends_on": [item["path"] for item in files],
            "is_test": True,
        })
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": [
                        "run_0(value) returns value using stable ownership"
                    ],
                    "files": files,
                }),
                project_root=root,
                strict_architecture=True,
            )

        self.assertEqual([], errors)
        self.assertEqual(5, len(manifest))
        self.assertEqual(5, len({
            symbol.split("(", 1)[0]
            for item in manifest
            if not item["is_test"]
            for symbol in item["public_symbols"]
        }))
        self.assertTrue(any(item["dependency_repairs"] for item in manifest))

    def test_manifest_splits_accidentally_joined_quoted_public_symbols(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "files": [
                        {
                            "path": "tech_connector/services/generated/worker.py",
                            "purpose": "Own worker behavior.",
                            "requirements": ["worker behavior"],
                            "public_symbols": [
                                "register_observer', 'emit_observer_event"
                            ],
                            "depends_on": [],
                            "is_test": False,
                        },
                        {
                            "path": "tech_connector/examples/tests/test_worker.py",
                            "purpose": "Prove worker behavior.",
                            "requirements": ["worker behavior"],
                            "public_symbols": [],
                            "depends_on": [
                                "tech_connector/services/generated/worker.py"
                            ],
                            "is_test": True,
                        },
                    ]
                }),
                project_root=root,
            )

        self.assertEqual([], errors)
        self.assertEqual(
            ["register_observer", "emit_observer_event"],
            manifest[0]["public_symbols"],
        )

    def test_strict_manifest_rejects_duplicate_production_api_owners(self) -> None:
        files = []
        for name in ("first", "second"):
            files.append({
                "path": f"tech_connector/services/generated/{name}.py",
                "purpose": f"Own {name} behavior.",
                "requirements": ["observer behavior"],
                "public_symbols": ["ObserverDispatchError"],
                "contracts": ["ObserverDispatchError reports callback failures"],
                "algorithm_steps": ["notify observer snapshot"],
                "validation_steps": ["inspect emitted event"],
                "depends_on": [],
                "is_test": False,
            })
        files.append({
            "path": "tech_connector/examples/tests/test_observer.py",
            "purpose": "Prove observer behavior.",
            "requirements": ["observer behavior"],
            "public_symbols": ["TestObserver.test_emit()"],
            "contracts": ["TestObserver.test_emit() returns None"],
            "algorithm_steps": ["register and assert callback"],
            "validation_steps": ["run unittest"],
            "depends_on": [item["path"] for item in files],
            "is_test": True,
        })
        with tempfile.TemporaryDirectory() as root:
            manifest, errors = parse_project_edit_artifact_manifest(
                json.dumps({
                    "integration_contracts": [
                        "signatures: emit_observer_event(event) returns None",
                        "errors: ObserverDispatchError reports callback failures",
                    ],
                    "files": files,
                }),
                project_root=root,
                strict_architecture=True,
            )

        self.assertEqual([], manifest)
        self.assertTrue(any("multiple owners" in error for error in errors))
