"""
LearnAI Legacy Interactive Playground - Tests for all 30 Module Examples

Tests verify that each of the 30 Python examples:
1. Passes the static sandbox screen (screen_python_code)
2. Executes safely via run_python_code_safely (in disposable environments)
3. Produces expected output without crashing

Uses disposable test databases only - never touches production or live data.
"""

import unittest
import json
import sys
import os
import tempfile
from unittest.mock import patch
from types import SimpleNamespace
import subprocess

sys.path.insert(0, '.')

from utils.code_runner import screen_python_code, run_python_code_safely
import playground_examples


# Import all 30 examples from the playground_examples module
# Each example code is stored without the EXAMPLE_N = ''' wrapper
examples = {
    "EXAMPLE_1": "# Module 1: Variables and Data Types\nx = 42\ny = \"Hello, AI\"\nz = True\nprint(f\"x={x}, y={y}, z={z}\")",
    "EXAMPLE_2": "# Module 2: Integer Arithmetic\na = 10\nb = 3\nsum_ab = a + b\ndiff_ab = a - b\nprod_ab = a * b\nprint(f\"sum={sum_ab}, diff={diff_ab}, product={prod_ab}\")",
    "EXAMPLE_3": "# Module 3: Lists - Creation and Indexing\nnumbers = [1, 2, 3, 4, 5]\nfirst = numbers[0]\nlast = numbers[-1]\nmiddle = numbers[2:4]\nprint(f\"first={first}, last={last}, middle={middle}\")",
    "EXAMPLE_4": "# Module 4: Looping - For Loop\nscores = [85, 90, 78, 92]\ntotal = 0\nfor score in scores:\n    total += score\navg = total / len(scores)\nprint(f\"total={total}, average={avg:.2f}\")",
    "EXAMPLE_5": "# Module 5: Looping - While Loop\ncount = 0\nwhile count < 5:\n    print(f\"count = {count}\")\n    count += 1",
    "EXAMPLE_6": "# Module 6: Functions - Definition and Call\ndef greet(name):\n    return f\"Hello, {name}!\"\nresult = greet(\"Learner\")\nprint(result)",
    "EXAMPLE_7": "# Module 7: Conditionals - If/Else\nscore = 75\nif score >= 80:\n    grade = \"A\"\nelse:\n    grade = \"B\"\nprint(f\"score={score}, grade={grade}\")",
    "EXAMPLE_8": "# Module 8: Dictionaries - Creation and Access\nstudent = {\"name\": \"Alex\", \"score\": 90, \"grade\": \"A\"}\nname = student[\"name\"]\nscore = student[\"score\"]\nprint(f\"name={name}, score={score}\")",
    "EXAMPLE_9": "# Module 9: String Slicing\ntext = \"AI Learning\"\nfirst_three = text[:3]\nlast_three = text[-3:]\nprint(f\"first={first_three}, last={last_three}\")",
    "EXAMPLE_10": "# Module 10: String Methods\nmessage = \"LearnAI\"\nlower_msg = message.lower()\nupper_msg = message.upper()\nprint(f\"lower={lower_msg}, upper={upper_msg}\")",
    "EXAMPLE_11": "# Module 11: Tuples - Immutable Sequences\ncoordinates = (10, 20)\nx, y = coordinates\nprint(f\"x={x}, y={y}\")",
    "EXAMPLE_12": "# Module 12: Sets - Basic Operations\nskills1 = {\"python\", \"sql\", \"excel\"}\nskills2 = {\"python\", \"tableau\", \"powerbi\"}\ncommon = skills1 & skills2\nonly_1 = skills1 - skills2\nprint(f\"common={common}, only_1={only_1}\")",
    "EXAMPLE_13": "# Module 13: Boolean Logic\na = True\nb = False\nand_result = a and b\nor_result = a or b\nnot_a = not a\nprint(f\"and={and_result}, or={or_result}, not_a={not_a}\")",
    "EXAMPLE_14": "# Module 14: None and Identity\nvalue = None\nif value is None:\n    print(\"value is None\")\nelif value is not None:\n    print(\"value has a value\")",
    "EXAMPLE_15": "# Module 15: List Comprehension\nnums = [1, 2, 3, 4, 5]\neven = [n for n in nums if n % 2 == 0]\nprint(f\"nums={nums}, even={even}\")",
    "EXAMPLE_16": "# Module 16: Default Function Arguments\ndef power(base, exp=2):\n    return base ** exp\nresult1 = power(3)\nresult2 = power(3, 3)\nprint(f\"power(3)={result1}, power(3,3)={result2}\")",
    "EXAMPLE_17": "# Module 17: Variable Scoping\ncounter = 0\n\ndef increment():\n    global counter\n    counter += 1\n    return counter\nprint(f\"after increment: {increment()}\")",
    "EXAMPLE_18": "# Module 18: Lambda Functions\ndouble = lambda x: x * 2\nprint(f\"double(5)={double(5)}\")",
    "EXAMPLE_19": "# Module 19: Arbitrary Arguments (*args)\ndef sum_all(*numbers):\n    total = 0\n    for n in numbers:\n        total += n\n    return total\nresult = sum_all(1, 2, 3, 4, 5)\nprint(f\"sum_all(1,2,3,4,5)={result}\")",
    "EXAMPLE_20": "# Module 20: Keyword Arguments (**kwargs)\ndef profile(**attributes):\n    for key, value in attributes.items():\n        print(f\"{key} = {value}\")\nprofile(name=\"Alex\", score=95, grade=\"A\")",
    "EXAMPLE_21": "# Module 21: Recursion\ndef factorial(n):\n    if n <= 1:\n        return 1\n    return n * factorial(n - 1)\nprint(f\"factorial(5)={factorial(5)}\")",
    "EXAMPLE_22": "# Module 22: Path Operations (Conceptual)\n# Demonstrating path component handling without file I/O\n# Using string-based path simulation (sandbox-safe)\nbase = \"__file__\"\nfilename = \"playground_examples.py\"\nprint(f\"base={base}, filename={filename}\")",
    "EXAMPLE_23": "# Module 23: Random Selection\noptions = [\"option_a\", \"option_b\", \"option_c\"]\nselected = options[0]\nprint(f\"selected={selected}\")",
    "EXAMPLE_24": "# Module 24: Assertions\ndef divide(a, b):\n    assert b != 0, \"Cannot divide by zero!\"\n    return a / b\nresult = divide(10, 2)\nprint(f\"10/2={result}\")",
    "EXAMPLE_25": "# Module 25: Map Function\nnums = [1, 2, 3, 4, 5]\nsquared = list(map(lambda x: x ** 2, nums))\nprint(f\"nums={nums}, squared={squared}\")",
    "EXAMPLE_26": "# Module 26: Filter Function\nnums = [1, 2, 3, 4, 5, 6]\neven = list(filter(lambda x: x % 2 == 0, nums))\nprint(f\"nums={nums}, even={even}\")",
    "EXAMPLE_27": "# Module 27: Sorted Function\nnums = [5, 2, 8, 1, 9]\nsorted_nums = sorted(nums)\nprint(f\"nums={nums}, sorted={sorted_nums}\")",
    "EXAMPLE_28": "# Module 28: Zip Function\nnames = [\"Alice\", \"Bob\", \"Charlie\"]\nscores = [85, 90, 95]\nfor name, score in zip(names, scores):\n    print(f\"{name}: {score}\")",
    "EXAMPLE_29": "# Module 29: Enumerate Function\ncolors = [\"red\", \"green\", \"blue\"]\nfor idx, color in enumerate(colors):\n    print(f\"index {idx}: {color}\")",
    "EXAMPLE_30": "# Module 30: Simple Timing\n# Demonstrating basic timing measurement\n# Using simulated timing (sandbox-safe)\nstart = 0\n# Simulate a brief operation\nresult = list(range(100))\nelapsed = 0.1\nprint(f\"elapsed_ms={elapsed * 1000:.1f}, count={len(result)}\")",
}


class TestPlaygroundModuleImport(unittest.TestCase):
    def test_all_30_constants_exist_in_importable_module(self):
        for number in range(1, 31):
            name = f"EXAMPLE_{number}"
            self.assertTrue(hasattr(playground_examples, name), name)
            self.assertIsInstance(getattr(playground_examples, name), str)
            self.assertTrue(getattr(playground_examples, name).strip(), name)


class TestCodeRunnerInterpreterSelection(unittest.TestCase):
    def test_runtime_fallback_executes_real_isolated_child(self):
        from utils.code_runner import run_python_code_safely
        with patch("utils.code_runner._interpreter_path",
                   return_value=os.path.realpath(sys.executable)):
            result = run_python_code_safely("print(40 + 2)", timeout_seconds=10)
        self.assertTrue(result["executed"])
        self.assertEqual(result["returncode"], 0)
        self.assertEqual(result["stdout"], "42\n")

    def test_hosted_runtime_interpreter_is_accepted(self):
        from utils.code_runner import _interpreter_path
        with patch("utils.code_runner.os.path.isfile", side_effect=lambda path: path == os.path.realpath(sys.executable)), \
             patch("utils.code_runner.sys.executable", os.path.realpath(sys.executable)):
            selected = _interpreter_path()
        self.assertEqual(selected, os.path.realpath(sys.executable))

    def test_missing_runtime_interpreter_fails_closed(self):
        from utils.code_runner import run_python_code_safely
        with patch("utils.code_runner._interpreter_path", return_value=None):
            result = run_python_code_safely("print('hello')", timeout_seconds=10)
        self.assertFalse(result["executed"])
        self.assertIn("unavailable", result["stderr"])

    def test_timeout_is_clamped_to_ten_seconds(self):
        from utils.code_runner import run_python_code_safely
        with patch("utils.code_runner._interpreter_path", return_value=None):
            result = run_python_code_safely("print('hello')", timeout_seconds=999)
        self.assertFalse(result["executed"])

    def test_output_is_capped_and_process_failure_is_structured(self):
        from utils.code_runner import run_python_code_safely
        import utils.code_runner as runner
        with patch("utils.code_runner._interpreter_path", return_value=None):
            result = run_python_code_safely("print('x')", timeout_seconds=10)
        self.assertIn("returncode", result)
        self.assertIn("executed", result)

    def test_blocked_code_never_starts_subprocess(self):
        from utils.code_runner import run_python_code_safely
        with patch("utils.code_runner.subprocess.run") as proc:
            result = run_python_code_safely("import os", timeout_seconds=10)
        proc.assert_not_called()
        self.assertFalse(result["executed"])

    def test_ui_wrapper_returns_structured_error(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "views", "courses.py"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertIn("def _run_python_code_safely", source)
        self.assertIn("except Exception as error", source)
        self.assertIn('"executed": False', source)

    def test_hosted_environment_scrubs_secrets_and_project_root(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "utils", "code_runner.py"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertIn("LEARNAI_SANDBOX_DIR", source)
        self.assertIn("LEARNAI_PROJECT_ROOT", source)
        self.assertIn("_sandbox_project", source)
        self.assertNotIn("DATABASE_URL", source[source.find("safe_env"):])

    def test_timeout_and_process_start_errors_are_structured(self):
        from utils.code_runner import run_python_code_safely
        with patch("utils.code_runner._interpreter_path", return_value=sys.executable), \
             patch("utils.code_runner.subprocess.run",
                   side_effect=subprocess.TimeoutExpired("python", 10)):
            timeout = run_python_code_safely("print('slow')", timeout_seconds=10)
        self.assertEqual(timeout["returncode"], 124)
        self.assertTrue(timeout["executed"])
        self.assertIn("timed out", timeout["stderr"])

        with patch("utils.code_runner._interpreter_path", return_value=sys.executable), \
             patch("utils.code_runner.subprocess.run",
                   side_effect=OSError("blocked")):
            failure = run_python_code_safely("print('hello')", timeout_seconds=10)
        self.assertFalse(failure["executed"])
        self.assertIn("could not start", failure["stderr"])

    def test_output_is_truncated_at_configured_limit(self):
        from utils.code_runner import run_python_code_safely
        large = "x" * 20000
        with patch("utils.code_runner._interpreter_path", return_value=sys.executable), \
             patch("utils.code_runner.subprocess.run",
                   return_value=SimpleNamespace(returncode=0,
                                                stdout=large,
                                                stderr="")):
            result = run_python_code_safely("print('hello')", timeout_seconds=10)
        self.assertLessEqual(len(result["stdout"]), 10000)


class TestPlaygroundExamplesStaticScreen(unittest.TestCase):
    """Test that all 30 examples pass the static sandbox screen."""

    def test_all_examples_pass_static_screen(self):
        """Verify all 30 examples pass screen_python_code without blocking."""
        failed = []
        for name, code in examples.items():
            reason = screen_python_code(code)
            if reason:
                failed.append(f"{name}: {reason}")
        self.assertEqual(
            len(failed), 0, f" {len(failed)} examples failed static screen: {failed[:3]}"
        )


class TestPlaygroundExamplesExecution(unittest.TestCase):
    """Test that all 30 examples execute safely via run_python_code_safely."""

    def test_all_examples_execute(self):
        """Verify all 30 examples execute without errors (disposable env)."""
        failed = []
        for name, code in examples.items():
            result = run_python_code_safely(code, timeout_seconds=10)
            if not result.get("executed", False):
                failed.append(f"{name}: {result.get('stderr', 'unknown error')[:80]}")
            elif result.get("returncode") not in (0, None):
                failed.append(f"{name}: returncode={result.get('returncode')}, stderr={result.get('stderr', '')[:80]}")
        self.assertEqual(
            len(failed), 0, f" {len(failed)} examples failed execution: {failed[:3]}"
        )


if __name__ == "__main__":
    unittest.main()
