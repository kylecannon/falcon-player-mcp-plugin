"""The tool list in docs/ matches the code, and the README names every setting."""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_the_tool_list_is_up_to_date():
    done = subprocess.run([sys.executable, str(ROOT / "docs" / "make_tools.py"), "--check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_a_tool_without_a_line_stops_the_tool_list(monkeypatch):
    sys.path.insert(0, str(ROOT / "docs"))
    try:
        import make_tools
    finally:
        sys.path.pop(0)
    short = {h: {n: v for n, v in t.items() if n != "fpp_status"} for h, t in make_tools.TOOLS.items()}
    monkeypatch.setattr(make_tools, "TOOLS", short)
    try:
        make_tools.page()
    except SystemExit as err:
        assert "no line for: fpp_status" in str(err)
    else:
        raise AssertionError("a missing tool went unnoticed")


def test_the_readme_names_every_setting():
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src").rglob("*.py"))
    used = set(re.findall(r'"(FPP_[A-Z_]+)"', source))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert used and {name for name in used if f"| `{name}` |" not in readme} == set()


def test_no_file_holds_somebodys_own_address_or_folder():
    """Test data is easily copied from a real show; home folders here are /Users/demo and addresses 192.0.2.x."""
    for top in ("README.md", "api.php", "pluginInfo.json", "settings.json", "settings.php", "docs", "scripts", "src", "tests"):
        path = ROOT / top
        for file in [path] if path.is_file() else [f for f in path.rglob("*") if f.is_file() and "__pycache__" not in f.parts]:
            if file != Path(__file__):
                found = re.search(rb"/Users/(?!demo/)\w+|192\.168\.(?!1\.)\d+\.\d+", file.read_bytes())
                assert not found, (file, found)


def test_it_is_written_for_any_mcp_app():
    """The server and its guides name no one AI product."""
    for file in [ROOT / "README.md", ROOT / "pluginInfo.json", ROOT / "settings.json", ROOT / "settings.php", ROOT / "api.php",
                 *(ROOT / "docs").glob("*"), *(ROOT / "src").rglob("*.py"), *(ROOT / "scripts").glob("*")]:
        if file.is_file():
            assert not re.search(r"claude|anthropic|chatgpt|openai|gemini|copilot", file.read_text(encoding="utf-8"), re.I), file


def test_the_settings_shown_are_valid():
    """Each guide's mcpServers block parses, and names what the server really uses."""
    def block(page):
        [text] = re.findall(r"```json\n(.+?)```", (ROOT / page).read_text(encoding="utf-8"), re.S)
        [(_, server)] = json.loads(text)["mcpServers"].items()
        return server

    assert block("README.md")["command"].endswith("/fpp-mcp") and set(block("README.md")["env"]) == {"FPP_HOST", "FPP_SHOW_DIR"}
    plugin = block("docs/plugin.md")
    assert plugin["url"].endswith("/api/plugin/fpp-mcp/mcp") and set(plugin["headers"]) == {"X-FPP-MCP-Token"}


def test_the_coverage_page_names_every_tool_and_no_other():
    from fpp_mcp.tools import registry

    page = (ROOT / "docs" / "coverage.md").read_text(encoding="utf-8")
    tools = {g: set(registry.tool_names(g)) for g in registry.GROUPS}
    everything = set().union(*tools.values())
    assert set(re.findall(r"`(fpp_[a-z_]+)`", page)) == everything
    assert set(re.findall(r"`(fpp_[a-z_]+)` 💻", page)) == tools["local"]
    reads = sum(opts["annotations"].read_only_hint for g in registry.GROUPS for _, opts in registry._registry[g])
    assert f"The {reads} tools that only read" in page and f"The {len(everything) - reads} tools that can change" in page


def test_links_between_the_guides_work():
    def anchors(file):
        heads = re.findall(r"^#+ (.+)$", file.read_text(encoding="utf-8"), re.M)
        return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}

    for page in [ROOT / "README.md", *(ROOT / "docs").glob("*.md")]:
        for target in re.findall(r"\]\((?!https?:)([^)]+)\)", page.read_text(encoding="utf-8")):
            path, _, anchor = target.partition("#")
            file = (page.parent / path).resolve() if path else page
            assert file.exists(), (page.name, target)
            assert not anchor or anchor in anchors(file), (page.name, target)
