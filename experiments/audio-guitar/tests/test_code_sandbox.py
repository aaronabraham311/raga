import sys

import pytest
from arrangement.code_sandbox import SandboxError, execute_arrangement_code

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin", reason="JavaScriptCore is provided by macOS"
)


def test_arrangement_program():
    code = """
    function play(time, fret) {
        return [time, 3, fret, 0.4, Math.min(1, context.velocity)];
    }
    const events = [];
    for (const start of context.beats) {
        for (let i = 0; i < 2; i++) {
            events.push(play(start + i * 0.5, 2 + i));
        }
    }
    """
    assert execute_arrangement_code(code, {"beats": [0, 1], "velocity": 0.8}) == [
        [0, 3, 2, 0.4, 0.8],
        [0.5, 3, 3, 0.4, 0.8],
        [1, 3, 2, 0.4, 0.8],
        [1.5, 3, 3, 0.4, 0.8],
    ]


def test_analysis_program_and_context_json():
    assert execute_arrangement_code(
        """const result = {name: context.name, sum: context.values.reduce((a,b) => a + b,0)};""",
        {"name": "'; throw Error('injected');//", "values": [1, 2, 3]},
    ) == {"name": "'; throw Error('injected');//", "sum": 6}


def test_no_host_bindings():
    code = """
    return [typeof require, typeof process, typeof readFile, typeof read,
            typeof load, typeof fetch, typeof XMLHttpRequest, typeof WebAssembly,
            typeof $vm];
    """
    assert execute_arrangement_code(code, {}) == ["undefined"] * 9


def test_sandbox_failure_and_timeout():
    with pytest.raises(SandboxError, match="JavaScript execution failed"):
        execute_arrangement_code("throw Error('test error');", {})
    with pytest.raises(SandboxError):
        execute_arrangement_code("return undefined;", {})
    with pytest.raises(SandboxError, match="timed out"):
        execute_arrangement_code("while (true) {}", {}, timeout_seconds=0.15)


def test_sandbox_rejects_oversized_json():
    with pytest.raises(SandboxError, match="output exceeds the size limit"):
        execute_arrangement_code("return 'x'.repeat(9_000_000);", {})
