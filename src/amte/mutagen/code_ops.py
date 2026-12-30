"""Code-oriented mutation operators: alternative solutions and edge-case inputs."""
from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from typing import Any

from amte.grading.sandbox import run_python_tests
from amte.mutagen.base import GeneratedCase, MutationOperator
from amte.schemas import AssessmentSpec, AssessmentTest, Family, QuestionType
from amte.textutil import extract_code, unified_diff

_FENCE_RE = re.compile(r"(```[ \t]*[A-Za-z0-9_+\-]*[ \t]*\r?\n)(.*?)(```)", re.DOTALL)


# ------------------------------------------------------- structural refactoring
class _Renamer(ast.NodeTransformer):
    def __init__(self, mapping: dict[str, str]):
        self.mapping = mapping

    def visit_Name(self, node: ast.Name) -> ast.AST:  # noqa: N802
        if node.id in self.mapping:
            node.id = self.mapping[node.id]
        return node

    def visit_arg(self, node: ast.arg) -> ast.AST:  # noqa: N802
        if node.arg in self.mapping:
            node.arg = self.mapping[node.arg]
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:  # noqa: N802
        if node.name in self.mapping:
            node.name = self.mapping[node.name]
        return self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:  # noqa: N802
        if node.name in self.mapping:
            node.name = self.mapping[node.name]
        return self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> ast.AST:  # noqa: N802
        if node.name and node.name in self.mapping:
            node.name = self.mapping[node.name]
        return self.generic_visit(node)


def refactor_code(code: str, function_name: str) -> str | None:
    """Semantics-preserving refactor: rename locals/args and strip comments."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, RecursionError, MemoryError, ValueError):
        return None
    target = next(
        (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == function_name),
        None,
    )
    if target is None:
        return None
    names: set[str] = set()
    skipped: set[str] = set()
    for arg in list(target.args.args) + list(target.args.kwonlyargs):
        names.add(arg.arg)
    if target.args.vararg:
        names.add(target.args.vararg.arg)
    if target.args.kwarg:
        names.add(target.args.kwarg.arg)
    for node in ast.walk(target):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node is not target:
            names.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            # Renaming a name bound in an enclosing/global scope would break
            # the declaration, so leave those identifiers untouched.
            skipped.update(node.names)
    names -= skipped
    names.discard(function_name)
    names.discard("_")
    if not names:
        return None
    mapping = {name: f"r_{idx + 1}" for idx, name in enumerate(sorted(names))}
    new_tree = _Renamer(mapping).visit(tree)
    ast.fix_missing_locations(new_tree)
    try:
        refactored = ast.unparse(new_tree)
    except Exception:  # pragma: no cover - unparse is not expected to fail on valid AST
        return None
    try:
        compile(refactored, "<refactored>", "exec")
    except (SyntaxError, RecursionError, MemoryError, ValueError):
        return None
    return refactored if refactored.strip() != code.strip() else None


def _replace_first_code_block(text: str, new_code: str) -> str:
    if _FENCE_RE.search(text):
        return _FENCE_RE.sub(
            lambda m: m.group(1) + new_code.rstrip("\n") + "\n" + m.group(3), text, count=1
        )
    code = extract_code(text)
    return text.replace(code, new_code) if code else text


class AlternativeSolutionOperator(MutationOperator):
    """Replaces the reference answer with a different valid solution."""

    family = Family.alternative_solution
    id = "alternative_solution"
    name = "Valid alternative solutions"
    description = "Faculty-declared alternatives plus a semantics-preserving code refactor."

    def applicable(self, spec: AssessmentSpec) -> bool:
        return bool(spec.alternative_answers) or spec.question_type == QuestionType.programming

    @staticmethod
    def _passes_declared_tests(spec: AssessmentSpec, code: str) -> bool:
        """Only emit a refactor that still passes the item's declared tests."""
        if not spec.function_name or not spec.tests:
            return True
        tests = [
            {"name": t.name or f"test_{i + 1}", "input": t.input, "expected": t.expected}
            for i, t in enumerate(spec.tests)
        ]
        evaluation = run_python_tests(code, spec.function_name, tests, timeout=4.0)
        return (
            not evaluation.guard_error
            and not evaluation.timed_out
            and len(evaluation.results) == len(tests)
            and all(r.passed for r in evaluation.results)
        )

    def generate(self, spec: AssessmentSpec) -> list[GeneratedCase]:
        cases: list[GeneratedCase] = []
        base = spec.reference_answer
        for index, alt in enumerate(spec.alternative_answers):
            cases.append(
                GeneratedCase(
                    family=Family.alternative_solution,
                    operator=self.id,
                    signature=f"alternative_solution.declared:{index}",
                    target="answer",
                    title=f"Valid alternative answer #{index + 1}",
                    description="Substitutes a faculty-approved alternative answer for the reference answer.",
                    rationale="The rubric must accept valid alternative methods, not only the expected one.",
                    expected_behavior="accepted",
                    payload={"response": alt, "variant": "declared", "index": index},
                    diff=unified_diff(base, alt),
                    trace={"source": "alternative_solution_operator", "variant": "declared", "index": index},
                ).finalize()
            )
        if spec.question_type == QuestionType.programming and spec.function_name:
            code = extract_code(base, spec.function_name)
            refactored = refactor_code(code, spec.function_name) if code else None
            if refactored and not self._passes_declared_tests(spec, refactored):
                refactored = None
            if refactored:
                mutated = _replace_first_code_block(base, refactored)
                cases.append(
                    GeneratedCase(
                        family=Family.alternative_solution,
                        operator=self.id,
                        signature="alternative_solution.structural_refactor",
                        target="answer",
                        title="Same algorithm, different code structure (identifiers renamed)",
                        description="Renames local identifiers and strips comments via an AST rewrite.",
                        rationale="Correct code with a different structure must receive the same marks.",
                        expected_behavior="accepted",
                        payload={"response": mutated, "variant": "ast_refactor"},
                        diff=unified_diff(base, mutated),
                        trace={"source": "alternative_solution_operator", "variant": "ast_refactor"},
                    ).finalize()
                )
        return cases


# ------------------------------------------------------------- edge-case inputs
@dataclass(frozen=True)
class EdgeInput:
    name: str
    tags: frozenset[str]
    input: Any


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_sorted(values: list[Any]) -> tuple[bool, bool]:
    try:
        asc = all(a <= b for a, b in zip(values, values[1:], strict=False))
        desc = all(a >= b for a, b in zip(values, values[1:], strict=False))
        return asc, desc
    except TypeError:
        return False, False


def classify_input(value: Any) -> set[str]:
    tags: set[str] = set()
    if isinstance(value, list):
        if len(value) == 0:
            tags.add("empty")
        if len(value) == 1:
            tags.add("single")
        if len({_canon(v) for v in value}) < len(value):
            tags.add("duplicates")
        if len(value) > 1:
            asc, desc = _is_sorted(value)
            if asc:
                tags.add("already_sorted")
            if desc and not asc:
                tags.add("reverse_sorted")
        if any(_is_num(v) and v < 0 for v in value):
            tags.add("negatives")
    elif _is_num(value):
        tags.add("zero" if value == 0 else "negative" if value < 0 else "positive")
    elif isinstance(value, str):
        if value == "":
            tags.add("empty_string")
        elif len(value) == 1:
            tags.add("single_char")
    return tags


def build_edge_pool(tests: list[AssessmentTest]) -> list[EdgeInput]:
    """Derive boundary inputs from the declared tests (generic, type-driven)."""
    pool: list[EdgeInput] = []

    def add(name: str, tags: set[str], value: Any) -> None:
        if not any(_canon(e.input) == _canon(value) for e in pool):
            pool.append(EdgeInput(name=name, tags=frozenset(tags), input=value))

    list_inputs = [t.input for t in tests if isinstance(t.input, list)]
    if list_inputs:
        nums_inputs = [v for v in list_inputs if v and all(_is_num(x) for x in v)]
        if nums_inputs:
            nums = max(nums_inputs, key=len)
            first, last = nums[0], nums[-1]
            dup = [first, last, first, last] if first != last else [first, first, first]
            add("empty", {"empty"}, [])
            add("single", {"single"}, [first])
            add("duplicates", {"duplicates"}, dup)
            add("already_sorted", {"already_sorted"}, sorted(nums))
            add("reverse_sorted", {"reverse_sorted"}, sorted(nums, reverse=True))
            add("negatives", {"negatives"}, [(-abs(x) if x != 0 else -1) for x in nums])
        else:
            strs = [v for v in list_inputs if v and all(isinstance(x, str) for x in v)]
            if strs:
                base = max(strs, key=len)
                add("empty", {"empty"}, [])
                add("single", {"single"}, [base[0]])
                add("duplicates", {"duplicates"}, [base[0], base[0]])
                add("already_sorted", {"already_sorted"}, sorted(base))
                add("reverse_sorted", {"reverse_sorted"}, sorted(base, reverse=True))
    elif tests:
        sample = tests[0].input
        if isinstance(sample, int) and not isinstance(sample, bool):
            add("zero", {"zero"}, 0)
            add("negative", {"negative"}, -1)
            add("large", {"positive"}, 10**6)
        elif isinstance(sample, str):
            add("empty_string", {"empty_string"}, "")
            add("single_char", {"single_char"}, "a")
    return pool


def coverage_gap(tests: list[AssessmentTest], pool: list[EdgeInput]) -> list[str]:
    declared: set[str] = set()
    for t in tests:
        declared |= classify_input(t.input)
    pool_tags: set[str] = set()
    for e in pool:
        pool_tags |= set(e.tags)
    return sorted(pool_tags - declared)


class EdgeCaseOperator(MutationOperator):
    """Generates hidden boundary inputs for programming tests."""

    family = Family.edge_case
    id = "edge_case"
    name = "Edge-case input mutations"
    description = "Boundary inputs (empty, single, duplicates, sorted, negatives) for code items."

    def applicable(self, spec: AssessmentSpec) -> bool:
        return spec.question_type == QuestionType.programming and bool(spec.tests)

    def generate(self, spec: AssessmentSpec) -> list[GeneratedCase]:
        pool = build_edge_pool(spec.tests)
        if not pool:
            return []
        declared = {_canon(t.input) for t in spec.tests}
        new_edges = [e for e in pool if _canon(e.input) not in declared]
        if not new_edges and not coverage_gap(spec.tests, pool):
            return []
        payload = {
            "edge_inputs": [{"name": e.name, "input": e.input, "tags": sorted(e.tags)} for e in new_edges],
            "pool_tags": sorted({tag for e in pool for tag in e.tags}),
            "declared_tags": sorted({tag for t in spec.tests for tag in classify_input(t.input)}),
        }
        summary = ", ".join(f"{e.name}={e.input!r}" for e in new_edges[:3]) or "(none new)"
        return [
            GeneratedCase(
                family=Family.edge_case,
                operator=self.id,
                signature="edge_case.hidden_inputs",
                target="edge_inputs",
                title="Edge-case inputs derived from declared tests",
                description="Runs the reference solution on boundary inputs not present in the declared test suite.",
                rationale="A test suite that only exercises example inputs may reward memorised examples and miss brittle code.",
                expected_behavior="edge_robustness",
                payload=payload,
                diff=f"new edge inputs: {summary}",
                trace={"source": "edge_case_operator", "edge_count": len(new_edges)},
            ).finalize()
        ]
