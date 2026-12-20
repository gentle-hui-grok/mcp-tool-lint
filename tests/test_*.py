import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "src"))
from mcp_tool_lint.cli import lint_server

GOOD = {"name": "search_files",
        "description": "Search file contents by regex and return matching lines with paths.",
        "inputSchema": {"type": "object", "required": ["pattern"],
                        "properties": {"pattern": {"type": "string",
                                                   "description": "Regex"}}},
        "annotations": {"readOnlyHint": True}}

def test_good_tool_scores_high():
    score, issues = lint_server([GOOD])
    assert score >= 90 and not issues

def test_broken_tool_flagged():
    bad = {"name": "do", "description": "",
           "inputSchema": {"type": "object", "properties": {"x": {}},
                           "required": ["y"]}}
    score, issues = lint_server([bad])
    rules = {i.rule for i in issues}
    assert {"desc-missing", "schema-required-ghost", "param-undocumented"} <= rules
    assert score < 60
