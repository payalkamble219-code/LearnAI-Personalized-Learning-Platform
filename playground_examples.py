"""
LearnAI Legacy Interactive Playground - 30 Topic-Specific Python Examples
Each example is designed to pass the LearnAI sandbox screening (utils/code_runner.py)
and execute safely via run_python_code_safely() in a disposable test environment.
These examples do NOT modify the live database, student data, quiz attempts, or course content.
"""

# Module 1: Variables and Data Types
EXAMPLE_1 = '''# Module 1: Variables and Data Types
# Demonstrating basic variable assignment and type printing
x = 42
y = "Hello, AI"
z = True
print(f"x={x}, y={y}, z={z}")
'''

# Module 2: Integer Arithmetic
EXAMPLE_2 = '''# Module 2: Integer Arithmetic
# Demonstrating basic arithmetic operations
a = 10
b = 3
sum_ab = a + b
diff_ab = a - b
prod_ab = a * b
print(f"sum={sum_ab}, diff={diff_ab}, product={prod_ab}")
'''

# Module 3: Lists - Creation and Indexing
EXAMPLE_3 = '''# Module 3: Lists - Creation and Indexing
# Demonstrating list creation and element access
numbers = [1, 2, 3, 4, 5]
first = numbers[0]
last = numbers[-1]
middle = numbers[2:4]
print(f"first={first}, last={last}, middle={middle}")
'''

# Module 4: Looping - For Loop
EXAMPLE_4 = '''# Module 4: Looping - For Loop
# Demonstrating a for loop over a list
scores = [85, 90, 78, 92]
total = 0
for score in scores:
    total += score
avg = total / len(scores)
print(f"total={total}, average={avg:.2f}")
'''

# Module 5: Looping - While Loop
EXAMPLE_5 = '''# Module 5: Looping - While Loop
# Demonstrating a while loop with a counter
count = 0
while count < 5:
    print(f"count = {count}")
    count += 1
'''

# Module 6: Functions - Definition and Call
EXAMPLE_6 = '''# Module 6: Functions - Definition and Call
# Demonstrating a simple function definition and invocation
def greet(name):
    return f"Hello, {name}!"

result = greet("Learner")
print(result)
'''

# Module 7: Conditionals - If/Else
EXAMPLE_7 = '''# Module 7: Conditionals - If/Else
# Demonstrating if/else with a score threshold
score = 75
if score >= 80:
    grade = "A"
else:
    grade = "B"
print(f"score={score}, grade={grade}")
'''

# Module 8: Dictionaries - Creation and Access
EXAMPLE_8 = '''# Module 8: Dictionaries - Creation and Access
# Demonstrating dictionary creation and key access
student = {"name": "Alex", "score": 90, "grade": "A"}
name = student["name"]
score = student["score"]
print(f"name={name}, score={score}")
'''

# Module 9: String Slicing
EXAMPLE_9 = '''# Module 9: String Slicing
# Demonstrating string slicing operations
text = "AI Learning"
first_three = text[:3]
last_three = text[-3:]
print(f"first={first_three}, last={last_three}")
'''

# Module 10: String Methods
EXAMPLE_10 = '''# Module 10: String Methods
# Demonstrating string methods .lower() and .upper()
message = "LearnAI"
lower_msg = message.lower()
upper_msg = message.upper()
print(f"lower={lower_msg}, upper={upper_msg}")
'''

# Module 11: Tuples - Immutable Sequences
EXAMPLE_11 = '''# Module 11: Tuples - Immutable Sequences
# Demonstrating tuple creation and unpacking
coordinates = (10, 20)
x, y = coordinates
print(f"x={x}, y={y}")
'''

# Module 12: Sets - Basic Operations
EXAMPLE_12 = '''# Module 12: Sets - Basic Operations
# Demonstrating set creation and operations
skills1 = {"python", "sql", "excel"}
skills2 = {"python", "tableau", "powerbi"}
common = skills1 & skills2
only_1 = skills1 - skills2
print(f"common={common}, only_1={only_1}")
'''

# Module 13: Boolean Logic
EXAMPLE_13 = '''# Module 13: Boolean Logic
# Demonstrating boolean operators
a = True
b = False
and_result = a and b
or_result = a or b
not_a = not a
print(f"and={and_result}, or={or_result}, not_a={not_a}")
'''

# Module 14: None and Identity
EXAMPLE_14 = '''# Module 14: None and Identity
# Demonstrating None checks and identity
value = None
if value is None:
    print("value is None")
elif value is not None:
    print("value has a value")
'''

# Module 15: List Comprehension
EXAMPLE_15 = '''# Module 15: List Comprehension
# Demonstrating list comprehension with a condition
nums = [1, 2, 3, 4, 5]
even = [n for n in nums if n % 2 == 0]
print(f"nums={nums}, even={even}")
'''

# Module 16: Default Function Arguments
EXAMPLE_16 = '''# Module 16: Default Function Arguments
# Demonstrating functions with default parameters
def power(base, exp=2):
    return base ** exp

result1 = power(3)
result2 = power(3, 3)
print(f"power(3)={result1}, power(3,3)={result2}")
'''

# Module 17: Variable Scoping
EXAMPLE_17 = '''# Module 17: Variable Scoping
# Demonstrating local vs global variable scope
counter = 0

def increment():
    global counter
    counter += 1
    return counter

print(f"after increment: {increment()}")
'''

# Module 18: Lambda Functions
EXAMPLE_18 = '''# Module 18: Lambda Functions
# Demonstrating a simple lambda function
double = lambda x: x * 2
print(f"double(5)={double(5)}")
'''

# Module 19: Arbitrary Arguments (*args)
EXAMPLE_19 = '''# Module 19: Arbitrary Arguments (*args)
# Demonstrating *args in function definition
def sum_all(*numbers):
    total = 0
    for n in numbers:
        total += n
    return total

result = sum_all(1, 2, 3, 4, 5)
print(f"sum_all(1,2,3,4,5)={result}")
'''

# Module 20: Keyword Arguments (**kwargs)
EXAMPLE_20 = '''# Module 20: Keyword Arguments (**kwargs)
# Demonstrating **kwargs in function definition
def profile(**attributes):
    for key, value in attributes.items():
        print(f"{key} = {value}")

profile(name="Alex", score=95, grade="A")
'''

# Module 21: Recursion
EXAMPLE_21 = '''# Module 21: Recursion
# Demonstrating a recursive function for factorial
def factorial(n):
    if n <= 1:
        return 1
    return n * factorial(n - 1)

print(f"factorial(5)={factorial(5)}")
'''

# Module 22: File Path Operations (screened - no actual file I/O)
EXAMPLE_22 = '''# Module 22: Path Operations (Conceptual)
# Demonstrating path component handling without file I/O
# Using string-based path simulation (sandbox-safe)
base = "__file__"
filename = "playground_examples.py"
print(f"base={base}, filename={filename}")
'''

# Module 23: Random Choice (using built-in without import blocking)
EXAMPLE_23 = '''# Module 23: Random Selection
# Demonstrating random choice from a list (note: may be blocked by sandbox)
# Using deterministic selection instead
options = ["option_a", "option_b", "option_c"]
selected = options[0]  # Index-based selection (sandbox-safe)
print(f"selected={selected}")
'''

# Module 24: Simple Assertions
EXAMPLE_24 = '''# Module 24: Assertions
# Demonstrating assert statements for validation
def divide(a, b):
    assert b != 0, "Cannot divide by zero!"
    return a / b

result = divide(10, 2)
print(f"10/2={result}")
'''

# Module 25: Map Function
EXAMPLE_25 = '''# Module 25: Map Function
# Demonstrating the map() function with a lambda
nums = [1, 2, 3, 4, 5]
squared = list(map(lambda x: x ** 2, nums))
print(f"nums={nums}, squared={squared}")
'''

# Module 26: Filter Function
EXAMPLE_26 = '''# Module 26: Filter Function
# Demonstrating the filter() function
nums = [1, 2, 3, 4, 5, 6]
even = list(filter(lambda x: x % 2 == 0, nums))
print(f"nums={nums}, even={even}")
'''

# Module 27: Sorted Function
EXAMPLE_27 = '''# Module 27: Sorted Function
# Demonstrating the sorted() function
nums = [5, 2, 8, 1, 9]
sorted_nums = sorted(nums)
print(f"nums={nums}, sorted={sorted_nums}")
'''

# Module 28: Zip Function
EXAMPLE_28 = '''# Module 28: Zip Function
# Demonstrating the zip() function
names = ["Alice", "Bob", "Charlie"]
scores = [85, 90, 95]
for name, score in zip(names, scores):
    print(f"{name}: {score}")
'''

# Module 29: Enumerate Function
EXAMPLE_29 = '''# Module 29: Enumerate Function
# Demonstrating the enumerate() function
colors = ["red", "green", "blue"]
for idx, color in enumerate(colors):
    print(f"index {idx}: {color}")
'''

# Module 30: Time Measurement
EXAMPLE_30 = '''# Module 30: Simple Timing
# Demonstrating basic timing measurement
# Using simulated timing (sandbox-safe)
start = 0
# Simulate a brief operation
result = list(range(100))
elapsed = 0.1
print(f"elapsed_ms={elapsed * 1000:.1f}, count={len(result)}")
'''
