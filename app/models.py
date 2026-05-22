from datetime import date, datetime, time

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, String, Time, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Student(Base):
    __tablename__ = "students"
    __table_args__ = (
        CheckConstraint("length(trim(first_name)) > 0", name="ck_students_first_name_not_blank"),
        CheckConstraint("length(trim(last_name)) > 0", name="ck_students_last_name_not_blank"),
        CheckConstraint("length(trim(email)) > 0", name="ck_students_email_not_blank"),
        CheckConstraint("enrollment_year BETWEEN 2000 AND 2100", name="ck_students_enrollment_year"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    enrollment_year: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())

    grades: Mapped[list["Grade"]] = relationship(
        back_populates="student",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Teacher(Base):
    __tablename__ = "teachers"
    __table_args__ = (
        CheckConstraint("length(trim(first_name)) > 0", name="ck_teachers_first_name_not_blank"),
        CheckConstraint("length(trim(last_name)) > 0", name="ck_teachers_last_name_not_blank"),
        CheckConstraint("length(trim(email)) > 0", name="ck_teachers_email_not_blank"),
        CheckConstraint("length(trim(department)) > 0", name="ck_teachers_department_not_blank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    department: Mapped[str] = mapped_column(String(150), nullable=False)
    hired_on: Mapped[date] = mapped_column(Date, nullable=False)

    courses: Mapped[list["Course"]] = relationship(back_populates="teacher")


class Course(Base):
    __tablename__ = "courses"
    __table_args__ = (
        CheckConstraint("credits BETWEEN 1 AND 10", name="ck_courses_credits"),
        CheckConstraint("length(trim(title)) > 0", name="ck_courses_title_not_blank"),
        CheckConstraint("length(trim(code)) > 0", name="ck_courses_code_not_blank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(20), nullable=False, unique=True, index=True)
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.id", ondelete="RESTRICT"), nullable=False)

    teacher: Mapped["Teacher"] = relationship(back_populates="courses")
    class_sessions: Mapped[list["ClassSession"]] = relationship(
        back_populates="course",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class ClassSession(Base):
    __tablename__ = "class_sessions"
    __table_args__ = (
        UniqueConstraint("course_id", "weekday", "start_time", "classroom", name="uq_class_schedule"),
        CheckConstraint("capacity > 0", name="ck_class_capacity"),
        CheckConstraint("length(trim(classroom)) > 0", name="ck_classroom_not_blank"),
        CheckConstraint("length(trim(weekday)) > 0", name="ck_weekday_not_blank"),
        CheckConstraint("end_time > start_time", name="ck_class_time_order"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True)
    classroom: Mapped[str] = mapped_column(String(50), nullable=False)
    weekday: Mapped[str] = mapped_column(String(20), nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)

    course: Mapped["Course"] = relationship(back_populates="class_sessions")
    grades: Mapped[list["Grade"]] = relationship(
        back_populates="class_session",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Grade(Base):
    __tablename__ = "grades"
    __table_args__ = (
        CheckConstraint("value BETWEEN 0 AND 100", name="ck_grades_value"),
        CheckConstraint("comment IS NULL OR length(trim(comment)) > 0", name="ck_grades_comment_not_blank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    class_session_id: Mapped[int] = mapped_column(
        ForeignKey("class_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    value: Mapped[int] = mapped_column(Integer, nullable=False)
    graded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    comment: Mapped[str | None] = mapped_column(String(255), nullable=True)

    student: Mapped["Student"] = relationship(back_populates="grades")
    class_session: Mapped["ClassSession"] = relationship(back_populates="grades")
