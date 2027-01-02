"""Phase 4.5 — full workflow verification on isolated learnai_p3_test.

Requires LEARNAI_PG_TEST_URL. Creates disposable PGTEST_-prefixed fixtures,
exercises real data.py functions through the postgres backend, then removes
only the rows it created. Never touches neondb or SQLite.
"""
import json
import os
import unittest
import uuid

try:
    from tests.postgres_test_config import disposable_pg_url
except ModuleNotFoundError:
    from postgres_test_config import disposable_pg_url

PG_URL = disposable_pg_url(os.environ, "LEARNAI_PG_TEST_URL")


def _pk_columns(cur, table):
    rows = cur.execute(
        """
        SELECT kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
         AND tc.table_name = kcu.table_name
        WHERE tc.constraint_type = 'PRIMARY KEY'
          AND tc.table_schema = 'public' AND tc.table_name = %s
        ORDER BY kcu.ordinal_position
        """,
        (table,),
    ).fetchall()
    return [r[0] for r in rows]


def _purge_fixture_rows(conn, seeds):
    """Delete every row reachable from seed (table, id) roots through FK
    edges, children before parents. Generic: discovers dependents from
    information_schema so new tables/FKs cannot silently leak fixtures.

    seeds: iterable of (table_name, pk_value) for single-column-PK roots.
    Returns total rows deleted.
    """
    cur = conn.cursor()
    # FK edges via pg_catalog (information_schema constraint_name joins are
    # ambiguous — PG only requires constraint names unique per table).
    # Verified for this schema: all FKs single-column -> parent PK column.
    edges = cur.execute(
        """
        SELECT cl.relname, ca.attname, pl.relname, pa.attname
        FROM pg_constraint c
        JOIN pg_class cl ON cl.oid = c.conrelid
        JOIN pg_class pl ON pl.oid = c.confrelid
        JOIN pg_namespace n ON n.oid = cl.relnamespace
        JOIN pg_attribute ca ON ca.attrelid = c.conrelid
                           AND ca.attnum = ANY(c.conkey)
        JOIN pg_attribute pa ON pa.attrelid = c.confrelid
                           AND pa.attnum = ANY(c.confkey)
        WHERE c.contype = 'f' AND n.nspname = 'public'
          AND array_length(c.conkey, 1) = 1
        """
    ).fetchall()
    children_of = {}
    for ct, cc, pt, pc in edges:
        children_of.setdefault((pt, pc), []).append((ct, cc))

    pk_cols_cache = {}

    def pk_cols(t):
        if t not in pk_cols_cache:
            pk_cols_cache[t] = _pk_columns(cur, t)
        return pk_cols_cache[t]

    # frontier: table -> set of pk tuples to delete; order = discovery order
    frontier = {}
    order = []
    for table, pk_val in seeds:
        cols = pk_cols(table)
        if len(cols) != 1:
            raise RuntimeError(f"seed table {table} has composite PK")
        if table not in frontier:
            frontier[table] = set()
            order.append(table)
        frontier[table].add((pk_val,))

    # BFS: child rows whose FK value matches a frontier parent's PK value.
    queue = list(order)
    head = 0
    while head < len(queue):
        parent = queue[head]
        head += 1
        pks = frontier[parent]
        # FK parents in this schema all have single-col PKs; composite-PK
        # tables can appear in the frontier as children but have no FK
        # dependents, so skip them when no child edges exist.
        parent_edges = [(pc, kids) for (pt, pc), kids in children_of.items()
                        if pt == parent]
        if not parent_edges:
            continue
        pcol = pk_cols(parent)
        assert len(pcol) == 1, f"FK parent {parent} has composite PK"
        parent_vals = [t[0] for t in pks]
        for pc, kids in parent_edges:
            for child, fk_col in kids:
                cols = pk_cols(child)
                col_list = ", ".join(f'"{c}"' for c in cols)
                rows = cur.execute(
                    f'SELECT {col_list} FROM "{child}" WHERE "{fk_col}" = ANY(%s)',
                    (parent_vals,),
                ).fetchall()
                new = {tuple(r) for r in rows} - frontier.get(child, set())
                if new:
                    if child not in frontier:
                        frontier[child] = set()
                        order.append(child)
                        queue.append(child)
                    frontier[child] |= new

    # Delete in reverse TOPOLOGICAL order (parents first -> delete reversed).
    # Discovery order is NOT sufficient: a table reachable via two parents
    # (e.g. topic_quiz_attempts via students AND topic_quizzes) may be
    # discovered before one of its parents.
    involved = set(frontier)
    deps = {t: set() for t in involved}  # t -> parents that must delete after t
    for ct, cc, pt, pc in edges:
        if ct in involved and pt in involved and ct != pt:
            deps[ct].add(pt)
    # Kahn: emit parents before children
    remaining = {t: set(d) for t, d in deps.items()}
    ready = sorted(t for t, d in remaining.items() if not d)
    topo = []
    while ready:
        t = ready.pop(0)
        topo.append(t)
        for other in list(remaining):
            if t in remaining[other]:
                remaining[other].discard(t)
                if not remaining[other] and other not in topo:
                    ready.append(other)
        ready.sort()
    leftover = involved - set(topo)
    if leftover:
        raise RuntimeError(f"FK cycle among fixture tables: {leftover}")

    deleted = 0
    for table in reversed(topo):
        cols = pk_cols(table)
        tuples = frontier[table]
        for pk in tuples:
            where = " AND ".join(f'"{c}" = %s' for c in cols)
            cur.execute(
                f'DELETE FROM "{table}" WHERE {where}', tuple(pk)
            )
            deleted += cur.rowcount
    conn.commit()
    return deleted


@unittest.skipUnless(PG_URL, "LEARNAI_PG_TEST_URL not set")
class TestPgWorkflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._original_backend = os.environ.get("LEARNAI_DB_BACKEND")
        os.environ["LEARNAI_DB_BACKEND"] = "postgres"
        os.environ["DATABASE_URL"] = PG_URL
        from database import data

        cls.db = data
        cls.tag = "PGTEST_" + uuid.uuid4().hex[:6]
        cls.cleanup = {"students": [], "teachers": [], "courses": [],
                       "chapters": [], "topics": [], "resources": [],
                       "quizzes": [], "quiz_questions": [], "papers": [],
                       "questions": [], "enrollments": []}
        conn = data.get_connection()
        try:
            cls._fixtures(conn)
        finally:
            conn.close()

    # ------------------------------------------------------------------
    @classmethod
    def _fixtures(cls, conn):
        cur = conn.cursor()
        t = cls.tag
        # teacher
        cur.execute(
            "INSERT INTO teachers (name, email, password, department) "
            "VALUES (?, ?, ?, ?)",
            (f"{t} Teacher", f"{t.lower()}_teacher@example.test", "x" * 30,
             "Testing"),
        )
        cls.teacher_id = cur.lastrowid
        cls.cleanup["teachers"].append(cls.teacher_id)
        # course (published, active, legacy)
        cur.execute(
            "INSERT INTO courses (title, slug, category, level, duration, "
            "description, modules_json, icon, course_type, is_active, "
            "publication_status, completion_pct_required) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'legacy', 1, 'published', 100)",
            (f"{t} Course", f"{t.lower()}-course", "Testing", "Beginner",
             "1h", "Disposable PG test course", "[]", "🧪"),
        )
        cls.course_id = cur.lastrowid
        cls.cleanup["courses"].append(cls.course_id)
        # chapter + topic + resource + quiz + question
        cur.execute(
            "INSERT INTO course_chapters (course_id, title, is_active) "
            "VALUES (?, ?, 1)", (cls.course_id, f"{t} Chapter"),
        )
        cls.chapter_id = cur.lastrowid
        cls.cleanup["chapters"].append(cls.chapter_id)
        cur.execute(
            "INSERT INTO course_topics (chapter_id, title, is_active) "
            "VALUES (?, ?, 1)", (cls.chapter_id, f"{t} Topic"),
        )
        cls.topic_id = cur.lastrowid
        cls.cleanup["topics"].append(cls.topic_id)
        # one resource per required category (notes/videos/examples/exercises)
        cls.resource_ids = []
        for cat in ("notes", "videos", "examples", "exercises"):
            cur.execute(
                "INSERT INTO topic_resources (topic_id, resource_type, title, "
                "category) VALUES (?, 'reading', ?, ?)",
                (cls.topic_id, f"{t} Resource {cat}", cat),
            )
            rid = cur.lastrowid
            cls.resource_ids.append(rid)
            cls.cleanup["resources"].append(rid)
        cls.resource_id = cls.resource_ids[0]
        cur.execute(
            "INSERT INTO topic_quizzes (topic_id, title, passing_pct, "
            "is_active) VALUES (?, ?, 50, 1)",
            (cls.topic_id, f"{t} Quiz"),
        )
        cls.quiz_id = cur.lastrowid
        cls.cleanup["quizzes"].append(cls.quiz_id)
        options = json.dumps([{"id": "A", "text": "Wrong"},
                              {"id": "B", "text": "Right"}])
        cur.execute(
            "INSERT INTO topic_quiz_questions (quiz_id, prompt, options_json,"
            " correct_answer, marks, position) VALUES (?, ?, ?, 'B', 10, 0)",
            (cls.quiz_id, f"{t} Q1?", options),
        )
        cls.qid = cur.lastrowid
        cls.cleanup["quiz_questions"].append(cls.qid)
        # second question (remedial weakness needs >=2 misses)
        cur.execute(
            "INSERT INTO topic_quiz_questions (quiz_id, prompt, options_json,"
            " correct_answer, marks, position) VALUES (?, ?, ?, 'B', 10, 1)",
            (cls.quiz_id, f"{t} Q2?", options),
        )
        cls.qid2 = cur.lastrowid
        cls.cleanup["quiz_questions"].append(cls.qid2)
        # teacher course permission so teacher can manage course
        cur.execute(
            "INSERT INTO teacher_course_permissions (teacher_id, course_id) "
            "VALUES (?, ?)", (cls.teacher_id, cls.course_id),
        )
        # exam paper (published) + 1 mcq question
        cur.execute(
            "INSERT INTO exam_papers (teacher_id, course_id, title, status, "
            "total_marks, duration_minutes) VALUES (?, ?, ?, 'published', "
            "10, 60)",
            (cls.teacher_id, cls.course_id, f"{t} Final Exam"),
        )
        cls.paper_id = cur.lastrowid
        cls.cleanup["papers"].append(cls.paper_id)
        cur.execute(
            "INSERT INTO exam_questions (paper_id, qtype, prompt, options_json,"
            " answer_key, marks, position) VALUES (?, 'mcq', ?, ?, 'B', 10, 0)",
            (cls.paper_id, f"{t} Exam Q?",
             json.dumps(["Wrong", "Right"])),
        )
        cls.eqid = cur.lastrowid
        cls.cleanup["questions"].append(cls.eqid)
        conn.commit()

    # ------------------------------------------------------------------
    @classmethod
    def tearDownClass(cls):
        conn = cls.db.get_connection()
        try:
            cur = conn.cursor()
            # Seed purge with every disposable root: all PGTEST_-marked
            # students/teachers/courses (this run AND any residue from
            # earlier interrupted runs). FK traversal removes all
            # descendants automatically.
            seeds = []
            for sid, in cur.execute(
                "SELECT id FROM students WHERE email ~ '^pgtest_'"
            ).fetchall():
                seeds.append(("students", sid))
            for tid, in cur.execute(
                "SELECT id FROM teachers WHERE name ~ '^PGTEST_' "
                "OR email ~ '^pgtest_'"
            ).fetchall():
                seeds.append(("teachers", tid))
            for cid, in cur.execute(
                "SELECT id FROM courses WHERE title ~ '^PGTEST_'"
            ).fetchall():
                seeds.append(("courses", cid))
            # explicit ids for fixtures lacking markers (defensive)
            for pid in cls.cleanup.get("papers", []):
                seeds.append(("exam_papers", pid))
            deleted = _purge_fixture_rows(conn, seeds)
            # Non-FK tables that receive fixture-generated rows (notification
            # fan-out, email queue/log) — purge by content marker.
            for sql in (
                "DELETE FROM admin_notifications WHERE title ~* 'pgtest' "
                "OR message ~* 'pgtest'",
                "DELETE FROM email_queue WHERE recipient ~* 'pgtest' "
                "OR subject ~* 'pgtest' OR body_text ~* 'pgtest'",
                "DELETE FROM email_delivery_log WHERE recipient ~* 'pgtest' "
                "OR subject ~* 'pgtest' OR detail ~* 'pgtest'",
            ):
                cur.execute(sql)
                deleted += cur.rowcount
            # verify nothing fixture-related remains
            left = cur.execute(
                "SELECT (SELECT count(*) FROM students WHERE email ~ '^pgtest_')"
                "+ (SELECT count(*) FROM teachers WHERE name ~ '^PGTEST_')"
                "+ (SELECT count(*) FROM courses WHERE title ~ '^PGTEST_')"
            ).fetchone()[0]
            if left:
                raise RuntimeError(f"fixture cleanup incomplete: {left} roots remain")
            print(f"tearDownClass: purged {deleted} fixture rows")
            conn.commit()
        finally:
            conn.close()
        if cls._original_backend is None:
            os.environ.pop("LEARNAI_DB_BACKEND", None)
        else:
            os.environ["LEARNAI_DB_BACKEND"] = cls._original_backend

    def _student(self):
        email = f"{self.tag.lower()}_{uuid.uuid4().hex[:6]}@example.test"
        sid = self.db.register_student(
            name=f"{self.tag} Student", email=email, password="TestPass123!"
        )
        self.cleanup["students"].append(sid)
        return sid, email

    # ================= WORKFLOWS =================

    def test_01_register_login(self):
        sid, email = self._student()
        row = self.db.login_student(email, "TestPass123!")
        self.assertIsNotNone(row)
        self.assertEqual(row[0] if isinstance(row, tuple) else row["id"], sid)

    def test_02_course_catalog_and_enroll(self):
        sid, _ = self._student()
        # find course in catalog listing functions
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT id FROM courses WHERE is_active=1 AND "
                "publication_status='published' AND id=?", (self.course_id,))
            self.assertIsNotNone(cur.fetchone())
        finally:
            conn.close()
        self.db.enroll_student_in_course(sid, self.course_id)
        enr = self.db.get_enrollment_id(sid, self.course_id)
        self.assertIsNotNone(enr)
        self.cleanup["enrollments"].append(enr)

    def test_03_topic_resources_and_progress(self):
        sid, _ = self._student()
        self.db.enroll_student_in_course(sid, self.course_id)
        enr = self.db.get_enrollment_id(sid, self.course_id)
        # complete all required resources
        for rid in self.resource_ids:
            self.db.mark_topic_resource_completed(sid, enr, rid)
        prog = self.db.get_topic_resource_progress(sid, enr, self.topic_id)
        self.assertTrue(any(p.get("completed") for p in prog))
        status = self.db.get_topic_resource_category_status(sid, enr, self.topic_id)
        self.assertTrue(status["all_required_completed"], status)

    def _enrolled_ready(self):
        """Student enrolled with all required resources completed."""
        sid, _ = self._student()
        self.db.enroll_student_in_course(sid, self.course_id)
        enr = self.db.get_enrollment_id(sid, self.course_id)
        for rid in self.resource_ids:
            self.db.mark_topic_resource_completed(sid, enr, rid)
        return sid, enr

    def test_04_topic_quiz_submit(self):
        sid, _ = self._enrolled_ready()
        result = self.db.submit_topic_quiz_attempt(
            sid, self.quiz_id, {str(self.qid): "B", str(self.qid2): "B"})
        self.assertTrue(result["passed"])
        self.assertEqual(result["percentage"], 100.0)
        self.assertTrue(result["topic_completed"])

    def test_05_duplicate_quiz_guard_or_retake(self):
        sid, _ = self._enrolled_ready()
        self.db.submit_topic_quiz_attempt(sid, self.quiz_id, {str(self.qid): "B", str(self.qid2): "B"})
        # second attempt should either succeed as retake or raise cleanly
        try:
            r2 = self.db.submit_topic_quiz_attempt(
                sid, self.quiz_id, {str(self.qid): "A", str(self.qid2): "A"})
            self.assertIn("percentage", r2)
        except (PermissionError, ValueError) as e:
            self.assertTrue(str(e))

    def test_06_remedial_plan_create_and_check(self):
        sid, _ = self._enrolled_ready()
        # create confirmed weakness via a failing quiz attempt
        self.db.submit_topic_quiz_attempt(sid, self.quiz_id, {str(self.qid): "A", str(self.qid2): "A"})
        plan = self.db.get_or_create_remedial_plan(sid, self.topic_id)
        self.assertIsNotNone(plan.get("id"))
        level = int(plan.get("current_level") or 1)
        res = self.db.submit_remedial_check(
            sid, plan["id"], level, "A")
        self.assertIsInstance(res, dict)

    def test_07_final_exam_flow(self):
        sid, _ = self._student()
        self.db.enroll_student_in_course(sid, self.course_id)
        # force eligibility: course has topics -> need all topics passed;
        # set topic completed via direct SQL instead
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO topic_progress (student_id, topic_id, completed,"
                " completed_at) VALUES (?, ?, 1, CURRENT_TIMESTAMP) "
                "ON CONFLICT(student_id, topic_id) DO UPDATE SET completed=1",
                (sid, self.topic_id))
            conn.commit()
        finally:
            conn.close()
        # submit exam attempt — answers keyed by question id
        sub = self.db.submit_exam_attempt(sid, self.paper_id, {str(self.eqid): "B"})
        self.assertIsInstance(sub, int)
        # evaluation may be sync or async; check submission status
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            row = cur.execute(
                "SELECT status, result, percentage FROM exam_submissions "
                "WHERE id = ?", (sub,)).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)

    def test_08_certificate_approval_flow(self):
        sid, _ = self._student()
        self.db.enroll_student_in_course(sid, self.course_id)
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            # fabricate approved PASS submission + completion state needed
            cur.execute(
                "INSERT INTO exam_submissions (paper_id, student_id, status,"
                " result, percentage, approved_at, approved_by) VALUES "
                "(?, ?, 'approved', 'PASS', 95.0, CURRENT_TIMESTAMP, ?)",
                (self.paper_id, sid, self.teacher_id))
            sub_id = cur.lastrowid
            cur.execute(
                "INSERT INTO topic_progress (student_id, topic_id, completed,"
                " completed_at) VALUES (?, ?, 1, CURRENT_TIMESTAMP) "
                "ON CONFLICT(student_id, topic_id) DO UPDATE SET completed=1",
                (sid, self.topic_id))
            conn.commit()
        finally:
            conn.close()
        # teacher approves certificate
        res = self.db.approve_certificate_for_course(
            self.teacher_id, sid, self.course_id, "PG test approval")
        self.assertFalse(res.get("already_issued", False) or res.get("error"))
        certs = self.db.get_student_certificates(sid)
        self.assertTrue(len(certs) >= 1)
        code = certs[0].get("certificate_code") or certs[0].get("code")
        if code:
            v = self.db.get_certificate_by_code(code)
            self.assertIsNotNone(v)

    def test_09_foreign_key_failure(self):
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            import sqlite3
            with self.assertRaises(sqlite3.IntegrityError):
                cur.execute(
                    "INSERT INTO enrollments (student_id, course_id) "
                    "VALUES (?, ?)", (99999999, self.course_id))
            conn.rollback()
        finally:
            conn.close()

    def test_10_concurrent_style_upsert(self):
        # two sequential upserts on same key — last write wins
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            for pct in (10, 55, 90):
                cur.execute(
                    "INSERT INTO enrollments (student_id, course_id, progress_pct)"
                    " VALUES (?, ?, ?) ON CONFLICT(student_id, course_id) DO "
                    "UPDATE SET progress_pct = excluded.progress_pct",
                    (self._student_id_once(), self.course_id, pct))
            conn.commit()
            row = cur.execute(
                "SELECT progress_pct FROM enrollments WHERE student_id=? "
                "AND course_id=?",
                (self._student_id_once(), self.course_id)).fetchone()
            self.assertEqual(row[0], 90)
        finally:
            conn.close()

    _sid_cache = None

    def _student_id_once(self):
        if self._sid_cache is None:
            self._sid_cache, _ = self._student()
        return self._sid_cache


if __name__ == "__main__":
    unittest.main()
