import json
import re
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_release_versions_match() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    package_version = project["project"]["version"]
    init_text = (ROOT / "src" / "vmloom" / "__init__.py").read_text(encoding="utf-8")
    init_version = re.search(r'^__version__ = "([^"]+)"$', init_text, re.MULTILINE)
    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))

    assert init_version is not None
    assert package_version == init_version.group(1) == server["version"]


def test_mcp_name_matches_server_and_readmes() -> None:
    server_name = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))["name"]
    marker = re.compile(r"^<!-- mcp-name: ([^ ]+) -->$", re.MULTILINE)

    for readme in ("README.md", "README.fr.md"):
        contents = (ROOT / readme).read_text(encoding="utf-8")
        matches = marker.findall(contents)
        assert matches == [server_name]
