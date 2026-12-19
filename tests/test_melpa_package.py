"""The MELPA packaging of talktype.el (#223): workflow, README, script."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / "docs" / "melpa-workflow.yml"
README = (ROOT / "README.md").read_text(encoding="utf-8")
SCRIPT = (ROOT / "tests" / "melpa-checks.sh").read_text(encoding="utf-8")
ELISP = (ROOT / "talktype.el").read_text(encoding="utf-8")


def test_workflow_actions_are_pinned_to_full_shas():
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    uses = [s["uses"] for s in data["jobs"]["checks"]["steps"] if "uses" in s]
    assert uses
    for use in uses:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", use), use


def test_workflow_token_is_read_only():
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert data["permissions"] == {"contents": "read"}


def test_readme_adds_melpa_before_installing():
    block = README.split("From MELPA", 1)[1].split("```elisp", 1)[1]
    block = block.split("```", 1)[0]
    assert "https://melpa.org/packages/" in block
    assert block.index("package-archives") < block.index("use-package")


def test_recipe_ships_the_license():
    recipes = re.findall(r"\(talktype :fetcher[^\n]*\)", README)
    assert recipes
    for recipe in recipes:
        assert '"LICENSE"' in recipe
    assert (ROOT / "LICENSE").is_file()


def test_script_uses_a_package_directory_of_its_own():
    assert "mktemp -d" in SCRIPT
    assert SCRIPT.count("package-user-dir") >= 2
    assert "rm -rf" in SCRIPT


def test_optional_packages_do_not_trip_package_lint():
    assert "with-eval-after-load" not in ELISP
    assert "(eval-after-load 'evil" in ELISP
    assert "(transient-define-prefix" not in ELISP
