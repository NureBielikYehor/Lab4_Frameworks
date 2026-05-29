from collections.abc import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}

engine = create_engine(settings.database_url, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
    if settings.database_url.startswith("sqlite"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_sqlite_schema_compatibility() -> None:
    if not settings.database_url.startswith("sqlite"):
        return

    with engine.begin() as connection:
        teacher_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(teachers)").fetchall()
        }
        if "password_hash" not in teacher_columns:
            connection.exec_driver_sql(
                "ALTER TABLE teachers ADD COLUMN password_hash VARCHAR(255) NOT NULL DEFAULT ''"
            )

        class_session_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(class_sessions)").fetchall()
        }
        if "session_date" not in class_session_columns:
            connection.exec_driver_sql(
                "ALTER TABLE class_sessions ADD COLUMN session_date DATE DEFAULT '2026-01-01'"
            )

        class_session_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(class_sessions)").fetchall()
        }
        needs_class_session_rebuild = {"weekday", "capacity"} & class_session_columns
        if needs_class_session_rebuild:
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.exec_driver_sql(
                """
                CREATE TABLE class_sessions_new (
                    id INTEGER NOT NULL PRIMARY KEY,
                    course_id INTEGER NOT NULL,
                    session_date DATE NOT NULL,
                    classroom VARCHAR(50) NOT NULL,
                    start_time TIME NOT NULL,
                    end_time TIME NOT NULL,
                    FOREIGN KEY(course_id) REFERENCES courses (id) ON DELETE CASCADE,
                    CONSTRAINT uq_class_schedule UNIQUE (course_id, session_date, start_time, classroom),
                    CONSTRAINT ck_classroom_not_blank CHECK (length(trim(classroom)) > 0),
                    CONSTRAINT ck_class_time_order CHECK (end_time > start_time)
                )
                """
            )
            connection.exec_driver_sql(
                """
                INSERT INTO class_sessions_new (id, course_id, session_date, classroom, start_time, end_time)
                SELECT id, course_id, COALESCE(session_date, '2026-01-01'), classroom, start_time, end_time
                FROM class_sessions
                """
            )
            connection.exec_driver_sql("DROP TABLE class_sessions")
            connection.exec_driver_sql("ALTER TABLE class_sessions_new RENAME TO class_sessions")
            connection.exec_driver_sql("CREATE INDEX ix_class_sessions_id ON class_sessions (id)")
            connection.exec_driver_sql("CREATE INDEX ix_class_sessions_course_id ON class_sessions (course_id)")
            connection.exec_driver_sql("CREATE INDEX ix_class_sessions_session_date ON class_sessions (session_date)")
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")

        grade_indexes = {
            row[1] for row in connection.exec_driver_sql("PRAGMA index_list(grades)").fetchall()
        }
        if "sqlite_autoindex_grades_1" not in grade_indexes:
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.exec_driver_sql(
                """
                CREATE TABLE grades_new (
                    id INTEGER NOT NULL PRIMARY KEY,
                    student_id INTEGER NOT NULL,
                    class_session_id INTEGER NOT NULL,
                    value INTEGER NOT NULL,
                    graded_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    comment VARCHAR(255),
                    FOREIGN KEY(student_id) REFERENCES students (id) ON DELETE CASCADE,
                    FOREIGN KEY(class_session_id) REFERENCES class_sessions (id) ON DELETE CASCADE,
                    CONSTRAINT ck_grades_value CHECK (value BETWEEN 0 AND 100),
                    CONSTRAINT ck_grades_comment_not_blank CHECK (comment IS NULL OR length(trim(comment)) > 0),
                    CONSTRAINT uq_grades_student_class_session UNIQUE (student_id, class_session_id)
                )
                """
            )
            connection.exec_driver_sql(
                """
                INSERT OR IGNORE INTO grades_new (id, student_id, class_session_id, value, graded_at, comment)
                SELECT id, student_id, class_session_id, value, graded_at, comment
                FROM grades
                """
            )
            connection.exec_driver_sql("DROP TABLE grades")
            connection.exec_driver_sql("ALTER TABLE grades_new RENAME TO grades")
            connection.exec_driver_sql("CREATE INDEX ix_grades_id ON grades (id)")
            connection.exec_driver_sql("CREATE INDEX ix_grades_student_id ON grades (student_id)")
            connection.exec_driver_sql("CREATE INDEX ix_grades_class_session_id ON grades (class_session_id)")
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")

        # Normalize legacy rows so reads and ordering don't break on NULL.
        connection.execute(
            text(
                "UPDATE teachers SET password_hash = :placeholder "
                "WHERE password_hash IS NULL OR password_hash = ''"
            ),
            {"placeholder": ""},
        )
        connection.execute(
            text(
                "UPDATE class_sessions SET session_date = :fallback_date "
                "WHERE session_date IS NULL"
            ),
            {"fallback_date": "2026-01-01"},
        )
