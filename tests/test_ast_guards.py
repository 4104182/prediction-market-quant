"""Permanent AST guard tests for active non-test Python modules."""
import ast
from pathlib import Path
import sys
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "python"))

from prediction_market_quant import scanner  # noqa: E402


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parts = [node.attr]
        cur = node.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def _has_kw(node: ast.Call, kw: str) -> bool:
    return any(k.arg == kw for k in node.keywords)


def _active_non_test_py_files():
    return sorted(
        p for p in REPO_ROOT.rglob("*.py")
        if ".git" not in p.parts
        and "tests" not in p.parts
        and not p.name.startswith("test_")
    )


class TestAstSecurityAndSafetyGuards(unittest.TestCase):
    def test_no_unprotected_json_subprocess_http_or_dangerous_calls(self):
        violations = []
        for path in _active_non_test_py_files():
            rel = path.relative_to(REPO_ROOT)
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(rel))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = _call_name(node.func)
                short = name.split(".")[-1]

                if name in ("json.loads", "json.load") and not _has_kw(node, "parse_constant"):
                    violations.append(f"{rel}:{node.lineno}: {name} missing parse_constant=")

                if name in ("subprocess.run", "subprocess.check_output", "subprocess.check_call"):
                    if not _has_kw(node, "timeout"):
                        violations.append(f"{rel}:{node.lineno}: {name} missing timeout=")

                if short == "urlopen" or (
                    name.startswith("requests.")
                    and name not in (
                        "requests.Session",
                        "requests.adapters",
                        "requests.utils",
                        "requests.exceptions",
                    )
                ):
                    if not _has_kw(node, "timeout"):
                        violations.append(f"{rel}:{node.lineno}: {name} missing timeout=")

                if name in ("eval", "exec", "pickle.load", "pickle.loads", "os.system"):
                    violations.append(f"{rel}:{node.lineno}: forbidden call {name}")

                if name == "yaml.load":
                    safe = any(
                        kw.arg == "Loader" and _call_name(kw.value).endswith(("SafeLoader", "CSafeLoader"))
                        for kw in node.keywords
                    )
                    if not safe:
                        violations.append(f"{rel}:{node.lineno}: unsafe yaml.load without SafeLoader")

                if any(
                    kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                    for kw in node.keywords
                ):
                    violations.append(f"{rel}:{node.lineno}: {name} uses shell=True")

        self.assertEqual(violations, [], "AST safety guard violations:\n" + "\n".join(violations))

    def test_json_list_rejects_non_finite_constants(self):
        self.assertEqual(scanner._json_list("[NaN]"), [])
        self.assertEqual(scanner._json_list("[Infinity]"), [])
        self.assertEqual(scanner._json_list("[-Infinity]"), [])

    def test_get_json_rejects_non_finite_constants(self):
        class _FakeResp:
            headers = {}

            def __init__(self, body: bytes):
                self._body = body

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        for bad_body in (b"[NaN]", b"[Infinity]", b'{"x": -Infinity}'):
            with self.subTest(body=bad_body):
                with mock.patch("urllib.request.urlopen", return_value=_FakeResp(bad_body)):
                    with self.assertRaises(ValueError):
                        scanner._get_json("https://example.invalid/events")
