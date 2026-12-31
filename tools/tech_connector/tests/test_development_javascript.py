"""Controller-owned JavaScript tests on generated offline fixtures only."""

import hashlib
import json
from pathlib import Path

import pytest

from tech_connector.services import development_javascript as js

_TEST = Path("tests/add.test.cjs")
_CODE = Path("lib/add.cjs")
_SAMPLE = b"""
const {test} = require('node:test');
const assert = require('node:assert/strict');
const add = require('../lib/add.cjs');
test('addition', () => {
  assert.equal(add(2, 3), 5);
  assert.equal(process.permission.has('child'), false);
  assert.equal(process.permission.has('fs.write'), false);
  assert.equal(process.permission.has('fs.read', require('node:path').resolve('..')), false);
  assert.throws(() => require('node:fs').writeFileSync('forbidden.txt', 'closed'));
  assert.equal(process.env.NODE_OPTIONS, undefined);
  assert.equal(process.env.PATH, undefined);
});
"""


@pytest.fixture
def node():
    installed = js._system_node()
    if installed is None:
        pytest.skip("No trusted Node installation.")
    return installed


def test_approved_case_uses_exact_staged_files(node, monkeypatch):
    monkeypatch.setenv("NODE_OPTIONS", "--require=./never.cjs")
    module = b"module.exports = (a,b) => a+b;"
    snapshot = {_TEST: _SAMPLE, _CODE: module}
    proposals = []

    def approve(row):
        proposals.append(row)
        snapshot[_CODE] = b"throw Error('changed');"
        return True

    check = js.approved_javascript_tests([_TEST], approve)
    result = check(snapshot)
    assert result["ok"] and not result["verified_behavior"], result
    assert result["passed_cases"] == ["tests/add.test.cjs:5 addition"]
    assert proposals[0]["files"][_CODE.as_posix()] == module.decode()
    assert proposals[0]["sha256"] == result["sha256"]
    assert result["sha256"][_CODE.as_posix()] == hashlib.sha256(module).hexdigest()
    assert not check(snapshot)["ok"]
    assert len(proposals) == 2


@pytest.mark.parametrize("decision", [False, None, 1, "yes"])
def test_only_literal_true_authorizes_execution(monkeypatch, decision):
    monkeypatch.setattr(js, "_run", lambda *args: pytest.fail("unapproved execution"))
    check = js.approved_javascript_tests([_TEST], lambda proposal: decision)
    with pytest.raises(js.DevelopmentBlocked, match="not approved"):
        check({_TEST: b""})


@pytest.mark.parametrize("files", [[], ["foo.cjs"], ["../x.test.js"], ["/test_a.js"],
                                   ["test_a.py"], ["test_a.js", "test_a.js"]])
def test_rejects_non_test_or_ambiguous_paths(files):
    with pytest.raises(ValueError):
        js.approved_javascript_tests(files, lambda proposal: True)


@pytest.mark.parametrize("body", [
    "console.log('TAP version 13\\nok 1 - all good\\n1..1');",
    "console.log(JSON.stringify({ok:true, passed_cases:['fake']})); process.exit(0);",
    "test('skip', {skip:true}, () => {});",
    "test('todo', {todo:true}, () => {});",
    "test('bad', () => {throw Error('failure');});",
    "test('ok', () => {}); test.skip('other', () => {});",
    "test('ok', () => {}); process.exitCode = 1;",
    "test(() => {});",
    "require('node:test').describe('empty suite', () => {});",
    "test('ok', () => {}); test.todo('todo');",
    "test('ok', () => {}); setTimeout(() => {throw Error('late')}, 10);",
])
def test_absent_failed_skipped_or_spoofed_output_cannot_pass(node, body):
    check = js.approved_javascript_tests([_TEST], lambda proposal: True)
    result = check({_TEST: b"const {test} = require('node:test');" + body.encode()})
    assert not result["ok"] and not result["verified_behavior"], result


def test_explicit_files_each_need_evidence(node):
    first = Path("tests/math.spec.mjs")
    second = Path("test_shape.js")
    check = js.approved_javascript_tests([first, second], lambda proposal: True)
    files = {first: b"import {test} from 'node:test';test('math', () => {});",
             second: b"console.log('all passed');"}
    assert not check(files)["ok"]
    files[second] = b"require('node:test')('shape', () => {});"
    result = check(files)
    assert result["ok"] and len(result["passed_cases"]) == 2, result


def test_wrong_receipt_rejected():
    report = {"events": [], "receipt": "wrong"}
    assert not js._evaluate(Path.cwd(), [_TEST], 0, json.dumps(report), "required")["ok"]


def test_missing_test_and_unavailable_runtime_never_run(monkeypatch):
    check = js.approved_javascript_tests([_TEST], lambda proposal: True)
    with pytest.raises(js.DevelopmentBlocked, match="missing"):
        check({_CODE: b""})
    monkeypatch.setattr(js, "_system_node", lambda: None)
    with pytest.raises(js.DevelopmentBlocked, match="trusted"):
        check({_TEST: b""})


def test_oversized_stderr_and_timeout_are_bounded(node, monkeypatch):
    check = js.approved_javascript_tests([_TEST], lambda proposal: True)
    with pytest.raises(js.DevelopmentBlocked, match="evidence limit"):
        check({_TEST: b"process.stderr.write('x'.repeat(100000));"})
    monkeypatch.setattr(js, "_TIMEOUT", 0.35)
    result = check({_TEST: b"for (;;) {}"})
    assert not result["ok"]


def test_inconsistent_summary_is_not_independent_evidence(tmp_path):
    row = {"file": str(tmp_path / _TEST), "line": 1, "name": "normal",
           "type": "test:pass", "skipped": False, "suite": False}
    counts = {"passed": 1, "tests": 2, "failed": 0, "skipped": 1, "todo": 0, "cancelled": 0, "suites": 0}
    report = {"receipt": "trusted", "events": [row], "summary": {"success": True, "counts": counts}}
    assert not js._evaluate(tmp_path, [_TEST], 0, json.dumps(report), "trusted")["ok"]
