# LearnAI Course Quiz and Remedial Coverage Report

## Report scope

- Read-only production catalog: `neondb`
- Disposable conversion verification: `learnai_conv_test`
- No production database migration or write was performed.
- No live SQLite file was modified.

## Production published/active inventory

| Course ID | Course | Type | Topics | Complete four-resource topics | Standardized 10-question quizzes | Status |
|---|---|---|---:|---:|---:|---|
| 1 | Foundations of Python for AI | legacy | 0 | 0 | 0 | BLOCKED - no topic conversion |
| 2 | Machine Learning Algorithms & Optimization | legacy | 0 | 0 | 0 | BLOCKED - no topic conversion |
| 3 | Deep Learning & Neural Network Architectures | legacy | 0 | 0 | 0 | BLOCKED - no topic conversion |
| 4 | Generative AI & Large Language Models (LLMs) | legacy | 0 | 0 | 0 | BLOCKED - no topic conversion |
| 9 | Computer Vision & Deep Visual Recognition | legacy | 0 | 0 | 0 | BLOCKED - no topic conversion |
| 10 | Production MLOps & Model Deployment | legacy | 0 | 0 | 0 | BLOCKED - no topic conversion |
| 17639 | Python Programming Fundamentals | skill | 1 | 1 | 1 | PASS |
| 39192 | Advanced Java | academic | 72 | 72 | 72 | PASS |
| 39193 | Python for Data Science | academic | 72 | 72 | 72 | PASS |
| 39194 | Data Structures and Algorithms | academic | 72 | 72 | 72 | PASS |
| 39195 | DBMS | academic | 18 | 18 | 18 | PASS |
| 39199 | Machine Learning | academic | 18 | 18 | 18 | PASS |
| 47113 | Introduction to Artificial Intelligence | skill | 1 | 1 | 1 | PASS |

## Totals

- Total published/active courses: 13
- Complete resource coverage: 7 courses
- Standardized quiz coverage: 7 courses
- Working remedial/retest coverage verified: 7 courses
- Blocked courses: 6 legacy courses

## Disposable verification

The existing `scripts/convert_legacy_courses.py` tool converted six legacy
courses in the disposable branch using the existing centralized lesson
notes, objectives, verified videos and guided practice.

Disposable conversion totals:

- Courses converted: 6
- Topics created: 30
- Four-category topic resources created: 120
- 10-question quizzes created: 30
- Quiz questions created: 300

Disposable end-to-end verification passed for:

- Foundations of Python for AI
- Machine Learning Algorithms & Optimization
- Deep Learning & Neural Network Architectures
- Generative AI & Large Language Models (LLMs)
- Computer Vision & Deep Visual Recognition
- Production MLOps & Model Deployment

Each course passed the following:

- Required resources completed
- 5/10 failed topic quiz
- Next topic remained locked
- Basic -> Intermediate -> Advanced checks
- Duplicate remedial plan prevented
- Duplicate retest prevented
- 8/10 retest passed
- Remedial deactivated
- Next topic unlocked

## Test results

- Full suite: 610 tests
- Passed: 609
- Failed: 0
- Errors: 0
- Skipped: 1

## Remaining production blocker
The conversion is complete for all 13 published/active production courses.
One separately identified login-attempt table migration remains optional for
the role lockout implementation, but it is outside this legacy-course
conversion and was not requested in this migration.
