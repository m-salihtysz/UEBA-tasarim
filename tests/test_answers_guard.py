"""Only ueba.evaluation may read the answer key. ueba/cli.py is the single allowed caller of ueba.evaluation."""
import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "ueba"
ALLOWED_IMPORTERS = {SRC / "cli.py"}
KEY_WORD = re.compile(r"data/answers|['\"]answers['\"]|insiders\.csv|answers_dir", re.IGNORECASE)


def _outside_evaluation():
    return [p for p in SRC.rglob("*.py") if "evaluation" not in p.relative_to(SRC).parts]


def test_no_module_outside_evaluation_mentions_answer_key():
    offenders = []
    for p in _outside_evaluation():
        if KEY_WORD.search(p.read_text()):
            offenders.append(str(p.relative_to(SRC)))
    assert not offenders, f"answer-key reference outside ueba.evaluation: {offenders}"


def test_only_cli_imports_evaluation():
    offenders = []
    for p in _outside_evaluation():
        if p in ALLOWED_IMPORTERS:
            continue
        for node in ast.walk(ast.parse(p.read_text())):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            if any(n == "ueba.evaluation" or n.startswith("ueba.evaluation.") for n in names):
                offenders.append(str(p.relative_to(SRC)))
    assert not offenders, f"imports ueba.evaluation outside the allowed entry point: {offenders}"


def test_guard_detects_violation(tmp_path):
    assert KEY_WORD.search("open('data/answers/insiders.csv')")
    assert KEY_WORD.search("path_of(cfg, 'answers')")
    assert not KEY_WORD.search("log('answer key analysis')") and not KEY_WORD.search('"answers.com"')
