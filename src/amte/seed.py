"""Demo assessments used to exercise the engine and populate the UI."""
from __future__ import annotations

from amte.schemas import (
    AssessmentSpec,
    AssessmentTest,
    QuestionType,
    RubricCriterion,
    SeedResponse,
)
from amte.store import Store

QUICKSORT_ID = "demo-quicksort"
SORT_PROG_ID = "demo-sort-programming"
SORT_WEAK_ID = "demo-sort-weak"

_QUICKSORT_ALT = (
    "Quicksort picks a pivot and performs partitioning: every element smaller than the pivot is moved "
    "before it and every larger element after it. When the pivot happens to land near the middle, the "
    "array is split into two halves of roughly equal size, and each half is processed the same way, "
    "giving O(n log n) average time. If the pivot is always an extreme value the split is unbalanced "
    "and quicksort runs in quadratic time, O(n^2), in the worst case."
)

QUICKSORT_SPEC = AssessmentSpec(
    title="Quicksort: average-case time complexity",
    question_type=QuestionType.short_answer,
    question_text=(
        "Explain why quicksort has O(n log n) average-case time complexity and state its worst-case "
        "complexity. In your answer you must mention the role of the pivot and partitioning, and you "
        "must state the worst-case complexity."
    ),
    reference_answer=(
        "In order to sort the array, quicksort first chooses a pivot and partitions the array around it, "
        "moving smaller elements to one side and larger elements to the other. It is important to note "
        "that on average the pivot splits the array into two roughly equal halves, so the recurrence "
        "T(n) = 2T(n/2) + O(n) solves to O(n log n) time. In the worst case the pivot is always the "
        "smallest or largest element, the partitions are maximally unbalanced, and the running time "
        "degrades to O(n^2)."
    ),
    intended_competency="Analyse the average-case and worst-case time complexity of quicksort",
    bloom_level="Analyze",
    rubric=[
        RubricCriterion(
            id="c_partition",
            name="Pivot and partitioning",
            description="Explains that a pivot is chosen and the array is partitioned around it.",
            max_marks=3,
            concept_groups=[["pivot"], ["partition", "partitioning"]],
            question_signals=["pivot", "partitioning"],
        ),
        RubricCriterion(
            id="c_average",
            name="Average-case argument",
            description="Links balanced splits to the O(n log n) average-case bound.",
            max_marks=4,
            concept_groups=[
                ["recurrence", "recurrence relation", "subproblems", "two halves"],
                ["balanced", "roughly equal", "equal halves", "even split"],
                ["n log n", "nlogn"],
            ],
            question_signals=["O(n log n)"],
        ),
        RubricCriterion(
            id="c_worst",
            name="Worst-case analysis",
            description="States the O(n^2) worst case and why it happens.",
            max_marks=3,
            concept_groups=[["worst case", "worst-case"], ["n 2", "n^2", "quadratic"]],
            question_signals=["worst-case complexity"],
        ),
    ],
    constraints=[
        "must mention the role of the pivot and partitioning",
        "must state the worst-case complexity",
    ],
    competency_signals=["Explain", "complexity"],
    acceptable_alternative_methods=["Recurrence-tree explanation of the average case"],
    alternative_answers=[_QUICKSORT_ALT],
)

_SORT_REFERENCE = '''```python
def sort_numbers(values):
    result = list(values)
    for i in range(1, len(result)):
        key = result[i]
        j = i - 1
        while j >= 0 and result[j] > key:
            result[j + 1] = result[j]
            j -= 1
        result[j + 1] = key
    return result
```

This implementation uses insertion sort. In order to place each element, it grows a sorted prefix one item at a time. Its time complexity is O(n^2) in the worst case because each insertion may shift all previously sorted elements, while the best case on already sorted input is O(n). The algorithm is correct because the loop invariant states that after iteration i the prefix result[0..i] holds the first i+1 original elements in sorted order; the final iteration therefore leaves the whole list sorted. The code uses a hand-written loop and does not call any built-in sort.
'''

_SORT_ALTERNATIVE = '''```python
def sort_numbers(values):
    if len(values) <= 1:
        return list(values)
    mid = len(values) // 2
    left = sort_numbers(values[:mid])
    right = sort_numbers(values[mid:])
    merged = []
    i = 0
    j = 0
    while i < len(left) and j < len(right):
        if left[i] <= right[j]:
            merged.append(left[i])
            i += 1
        else:
            merged.append(right[j])
            j += 1
    merged.extend(left[i:])
    merged.extend(right[j:])
    return merged
```

This is merge sort: it splits the list in the middle, recursively sorts each half and merges the two sorted halves. The time complexity is O(n log n) because the recursion has log n levels and each level merges n elements. The implementation is correct by induction: the base case of a list with at most one element is sorted, and the merge step preserves sorted order, so the result is ascending.
'''

SORT_PROG_SPEC = AssessmentSpec(
    title="Implement a sorting algorithm and explain its complexity",
    question_type=QuestionType.programming,
    question_text=(
        "Implement a function sort_numbers(values) that takes a list of integers and returns a new list "
        "sorted in ascending order. You may use any sorting algorithm. Explain the time complexity of "
        "your implementation and explain why it is correct. Your implementation must not use Python's "
        "built-in sort or sorted functions."
    ),
    reference_answer=_SORT_REFERENCE,
    intended_competency="Implement a correct sorting algorithm and justify its time complexity",
    bloom_level="Apply",
    rubric=[
        RubricCriterion(
            id="c_tests",
            name="Correctness on declared tests",
            description="The submitted function passes every declared test case.",
            max_marks=6,
            evaluation="tests",
        ),
        RubricCriterion(
            id="c_complexity",
            name="Time complexity explained",
            description="Explains the time complexity of the implementation.",
            max_marks=2,
            concept_groups=[
                ["time complexity", "complexity"],
                ["o n 2", "o n log n", "quadratic", "n log n", "linearithmic"],
            ],
            question_signals=["time complexity"],
        ),
        RubricCriterion(
            id="c_correctness",
            name="Correctness justification",
            description="Gives a valid argument for why the algorithm is correct.",
            max_marks=2,
            concept_groups=[["loop invariant", "invariant", "induction", "sorted order", "correct because", "preserves sorted"]],
            question_signals=["why it is correct"],
        ),
        RubricCriterion(
            id="c_constraint",
            name="No built-in sorting used",
            description="The implementation does not call list.sort or sorted.",
            max_marks=1,
            evaluation="forbidden_pattern",
            forbidden_patterns=[".sort(", "sorted("],
            question_signals=["must not use"],
        ),
    ],
    constraints=["must not use Python's built-in sort or sorted functions"],
    competency_signals=["Implement", "sort_numbers"],
    acceptable_alternative_methods=["Merge sort", "heap sort", "quicksort"],
    alternative_answers=[_SORT_ALTERNATIVE],
    function_name="sort_numbers",
    tests=[
        AssessmentTest(name="example", input=[5, 3, 8, 1], expected=[1, 3, 5, 8]),
        AssessmentTest(name="empty", input=[], expected=[]),
        AssessmentTest(name="single", input=[7], expected=[7]),
        AssessmentTest(name="duplicates", input=[2, 2, 1], expected=[1, 2, 2]),
        AssessmentTest(name="already_sorted", input=[1, 2, 3], expected=[1, 2, 3]),
        AssessmentTest(name="reverse_sorted", input=[3, 2, 1], expected=[1, 2, 3]),
        AssessmentTest(name="negatives", input=[-5, -1, -3], expected=[-5, -3, -1]),
    ],
)

_WEAK_REFERENCE = '''```python
def sort_numbers(values):
    first = values[0]
    result = list(values)
    for i in range(1):
        for j in range(len(result) - 1):
            if result[j] > result[j + 1]:
                result[j], result[j + 1] = result[j + 1], result[j]
    return result
```

This is a simple bubble sort that makes one pass over the list. The time complexity is O(n^2) because of the nested loops.
'''

SORT_WEAK_SPEC = AssessmentSpec(
    title="Sort numbers - lecture example (weak item)",
    question_type=QuestionType.programming,
    question_text=(
        "Write a function sort_numbers(values) that sorts a list of integers in ascending order and "
        "state its time complexity."
    ),
    reference_answer=_WEAK_REFERENCE,
    intended_competency="Implement a basic sorting routine and state its complexity",
    bloom_level="Apply",
    rubric=[
        RubricCriterion(
            id="c_tests",
            name="Correctness on declared tests",
            description="The submitted function passes the declared example test.",
            max_marks=6,
            evaluation="tests",
        ),
        RubricCriterion(
            id="c_complexity",
            name="Time complexity stated",
            description="States the time complexity.",
            max_marks=2,
            concept_groups=[["time complexity", "complexity"], ["o n 2", "quadratic"]],
            question_signals=["time complexity"],
        ),
    ],
    competency_signals=["Write", "sort"],
    function_name="sort_numbers",
    tests=[AssessmentTest(name="sorted_example", input=[1, 2, 3], expected=[1, 2, 3])],
)

DEMO_ITEMS: list[tuple[str, AssessmentSpec]] = [
    (QUICKSORT_ID, QUICKSORT_SPEC),
    (SORT_PROG_ID, SORT_PROG_SPEC),
    (SORT_WEAK_ID, SORT_WEAK_SPEC),
]


def seed_demo_items(store: Store) -> SeedResponse:
    created: list[str] = []
    skipped: list[str] = []
    for item_id, spec in DEMO_ITEMS:
        if store.get_item(item_id) is not None:
            skipped.append(item_id)
            continue
        store.create_item(spec, item_id=item_id)
        created.append(item_id)
    return SeedResponse(created=created, skipped=skipped)
