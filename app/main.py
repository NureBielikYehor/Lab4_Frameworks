from contextlib import asynccontextmanager
import base64
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, HTTPException, Response, status
from fastapi.openapi.utils import get_openapi
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cache import cache_service
from app.config import settings
from app.database import Base, engine, ensure_sqlite_schema_compatibility, get_db
from app.exceptions import register_exception_handlers
from app.models import ClassSession, Course, Grade, Student, Teacher
from app.schemas import (
    ClassSessionCreate,
    ClassSessionRead,
    ClassSessionUpdate,
    CourseCreate,
    CourseDetails,
    CourseRead,
    CourseUpdate,
    GradeBulkCreate,
    GradeBulkUpdate,
    GradeCreate,
    GradeDetails,
    GradeRead,
    GradeUpdate,
    StudentCreate,
    StudentRead,
    StudentUpdate,
    TeacherAuthResponse,
    TeacherRegister,
    TeacherLogin,
    TeacherRead,
    TeacherUpdate,
)


COURSES_CACHE_KEY = "courses:list"
GRADES_CACHE_KEY = "grades:list"
bearer_scheme = HTTPBearer(auto_error=False)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_sqlite_schema_compatibility()
    yield


app = FastAPI(
    title="University Management API",
    version="1.0.0",
    lifespan=lifespan,
    swagger_ui_parameters={"persistAuthorization": True},
    openapi_tags=[
        {"name": "auth", "description": "Teacher authentication"},
        {"name": "system", "description": "Service status and system endpoints"},
        {"name": "students", "description": "Student management"},
        {"name": "teachers", "description": "Teacher management"},
        {"name": "courses", "description": "Course management"},
        {"name": "classes", "description": "Class session management"},
        {"name": "grades", "description": "Grade management"},
    ],
)
register_exception_handlers(app)


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        routes=app.routes,
    )

    for path_item in openapi_schema.get("paths", {}).values():
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            for response in operation.get("responses", {}).values():
                response.pop("content", None)
                if response.get("description") in {"Successful Response", "Validation Error"}:
                    response["description"] = ""

    app.openapi_schema = openapi_schema
    return app.openapi_schema


app.openapi = custom_openapi


def get_or_404(db: Session, model: type[Student | Teacher | Course | ClassSession | Grade], object_id: int):
    instance = db.get(model, object_id)
    if instance is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{model.__name__} not found")
    return instance


def invalidate_cache() -> None:
    cache_service.delete_many(COURSES_CACHE_KEY, GRADES_CACHE_KEY)


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    iterations = 100_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${digest.hex()}"


def verify_password(password: str, password_hash: str) -> bool:
    try:
        algorithm, iterations_raw, salt, expected_hash = password_hash.split("$", 3)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        int(iterations_raw),
    )
    return hmac.compare_digest(digest.hex(), expected_hash)


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(teacher: Teacher) -> tuple[str, int]:
    expires_in = settings.auth_token_ttl_seconds
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": teacher.id,
        "exp": int(expires_at.timestamp()),
        "email": teacher.email,
    }
    header_b64 = _b64encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    payload_b64 = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}"
    signature = hmac.new(
        settings.auth_secret_key.encode("utf-8"),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{signing_input}.{_b64encode(signature)}", expires_in


def decode_access_token(token: str) -> dict:
    try:
        header_b64, payload_b64, signature_b64 = token.split(".", 2)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token") from exc

    try:
        header = json.loads(_b64decode(header_b64).decode("utf-8"))
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token") from exc
    if header.get("alg") != "HS256" or header.get("typ") != "JWT":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token")

    signing_input = f"{header_b64}.{payload_b64}"
    expected_signature = hmac.new(
        settings.auth_secret_key.encode("utf-8"),
        signing_input.encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(_b64encode(expected_signature), signature_b64):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token")

    try:
        payload = json.loads(_b64decode(payload_b64).decode("utf-8"))
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token") from exc
    if payload.get("exp", 0) < int(datetime.now(timezone.utc).timestamp()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication token expired")
    return payload


def get_current_teacher(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> Teacher:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    payload = decode_access_token(credentials.credentials)
    teacher = db.get(Teacher, payload.get("sub"))
    if teacher is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Teacher not found for token")
    return teacher


def get_teacher_course_or_403(db: Session, course_id: int, teacher_id: int) -> Course:
    course = get_or_404(db, Course, course_id)
    if course.teacher_id != teacher_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only manage your own courses")
    return course


def get_teacher_class_session_or_403(db: Session, class_session_id: int, teacher_id: int) -> ClassSession:
    class_session = get_or_404(db, ClassSession, class_session_id)
    if class_session.course.teacher_id != teacher_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only manage your own class sessions")
    return class_session


def get_teacher_grade_or_403(db: Session, grade_id: int, teacher_id: int) -> Grade:
    grade = get_or_404(db, Grade, grade_id)
    if grade.class_session.course.teacher_id != teacher_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only manage grades for your own courses")
    return grade


def grade_exists(db: Session, student_id: int, class_session_id: int) -> bool:
    query = select(Grade.id).where(
        Grade.student_id == student_id,
        Grade.class_session_id == class_session_id,
    )
    return db.scalar(query) is not None


def class_session_conflict_exists(
    db: Session,
    course_id: int,
    session_date,
    start_time,
    classroom: str,
    exclude_id: int | None = None,
) -> bool:
    query = select(ClassSession.id).where(
        ClassSession.course_id == course_id,
        ClassSession.session_date == session_date,
        ClassSession.start_time == start_time,
        ClassSession.classroom == classroom,
    )
    if exclude_id is not None:
        query = query.where(ClassSession.id != exclude_id)
    return db.scalar(query) is not None


@app.get("/", tags=["system"])
def root() -> dict[str, str]:
    return {"message": "University Management API is running"}


@app.post("/auth/teacher-register", response_model=TeacherAuthResponse, status_code=status.HTTP_201_CREATED, tags=["auth"], summary="Register Teacher")
@app.post("/auth/register", response_model=TeacherAuthResponse, status_code=status.HTTP_201_CREATED, tags=["auth"], include_in_schema=False)
def register_teacher(payload: TeacherRegister, db: Session = Depends(get_db)) -> TeacherAuthResponse:
    data = payload.model_dump()
    password = data.pop("password")
    teacher = Teacher(**data, password_hash=hash_password(password))
    db.add(teacher)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Teacher with this email already exists") from exc
    db.refresh(teacher)
    access_token, expires_in = create_access_token(teacher)
    return TeacherAuthResponse(access_token=access_token, expires_in=expires_in, teacher=teacher)


@app.post("/auth/teacher-login", response_model=TeacherAuthResponse, tags=["auth"], summary="Teacher Login")
def teacher_login(payload: TeacherLogin, db: Session = Depends(get_db)) -> TeacherAuthResponse:
    teacher = db.scalar(select(Teacher).where(Teacher.email == payload.email))
    if teacher is None or not verify_password(payload.password, teacher.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid teacher credentials")
    access_token, expires_in = create_access_token(teacher)
    return TeacherAuthResponse(access_token=access_token, expires_in=expires_in, teacher=teacher)


@app.get("/auth/me", response_model=TeacherRead, tags=["auth"], summary="Get Current Teacher")
def auth_me(current_teacher: Teacher = Depends(get_current_teacher)) -> Teacher:
    return current_teacher


@app.post("/students", response_model=StudentRead, status_code=status.HTTP_201_CREATED, tags=["students"])
def create_student(
    payload: StudentCreate,
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> Student:
    student = Student(**payload.model_dump())
    db.add(student)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Student with this email already exists") from exc
    db.refresh(student)
    return student


@app.get("/students", response_model=list[StudentRead], tags=["students"])
def list_students(
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> list[Student]:
    return db.scalars(select(Student).order_by(Student.id)).all()


@app.get("/students/{student_id}", response_model=StudentRead, tags=["students"])
def get_student(
    student_id: int,
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> Student:
    return get_or_404(db, Student, student_id)


@app.patch("/students/{student_id}", response_model=StudentRead, tags=["students"])
def update_student(
    student_id: int,
    payload: StudentUpdate,
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> Student:
    student = get_or_404(db, Student, student_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(student, field, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Student email must be unique") from exc
    db.refresh(student)
    invalidate_cache()
    return student


@app.delete("/students/{student_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["students"])
def delete_student(
    student_id: int,
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> Response:
    student = get_or_404(db, Student, student_id)
    db.delete(student)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Student deletion violates data integrity") from exc
    invalidate_cache()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/teachers", response_model=list[TeacherRead], tags=["teachers"])
def list_teachers(
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> list[Teacher]:
    return db.scalars(select(Teacher).order_by(Teacher.id)).all()


@app.get("/teachers/{teacher_id}", response_model=TeacherRead, tags=["teachers"])
def get_teacher(
    teacher_id: int,
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> Teacher:
    return get_or_404(db, Teacher, teacher_id)


@app.patch("/teachers/me", response_model=TeacherRead, tags=["teachers"])
def update_current_teacher(
    payload: TeacherUpdate,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> Teacher:
    teacher = get_or_404(db, Teacher, current_teacher.id)
    data = payload.model_dump(exclude_unset=True)
    password = data.pop("password", None)
    for field, value in data.items():
        setattr(teacher, field, value)
    if password is not None:
        teacher.password_hash = hash_password(password)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Teacher email must be unique") from exc
    db.refresh(teacher)
    invalidate_cache()
    return teacher


@app.post("/courses", response_model=CourseRead, status_code=status.HTTP_201_CREATED, tags=["courses"])
def create_course(
    payload: CourseCreate,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> Course:
    course = Course(**payload.model_dump(), teacher_id=current_teacher.id)
    db.add(course)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Course code must be unique") from exc
    db.refresh(course)
    invalidate_cache()
    return course


@app.get("/courses", response_model=list[CourseDetails], tags=["courses"])
def list_courses(
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> list[CourseDetails]:
    cached = cache_service.get_json(COURSES_CACHE_KEY)
    if cached is not None:
        return [CourseDetails(**item) for item in cached]

    query = (
        select(
            Course.id,
            Course.title,
            Course.code,
            Course.credits,
            Course.teacher_id,
            (Teacher.first_name + " " + Teacher.last_name).label("teacher_name"),
            func.count(ClassSession.id).label("classes_count"),
        )
        .join(Teacher, Teacher.id == Course.teacher_id)
        .outerjoin(ClassSession, ClassSession.course_id == Course.id)
        .group_by(
            Course.id,
            Course.title,
            Course.code,
            Course.credits,
            Course.teacher_id,
            Teacher.first_name,
            Teacher.last_name,
        )
        .order_by(Course.id)
    )
    rows = [CourseDetails(**row._mapping) for row in db.execute(query).all()]
    cache_service.set_json(COURSES_CACHE_KEY, [row.model_dump() for row in rows])
    return rows


@app.get("/courses/my", response_model=list[CourseDetails], tags=["courses"])
def list_my_courses(
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> list[CourseDetails]:
    cached = cache_service.get_json(COURSES_CACHE_KEY)
    if cached is not None:
        teacher_rows = [item for item in cached if item["teacher_id"] == current_teacher.id]
        return [CourseDetails(**item) for item in teacher_rows]

    query = (
        select(
            Course.id,
            Course.title,
            Course.code,
            Course.credits,
            Course.teacher_id,
            (Teacher.first_name + " " + Teacher.last_name).label("teacher_name"),
            func.count(ClassSession.id).label("classes_count"),
        )
        .join(Teacher, Teacher.id == Course.teacher_id)
        .outerjoin(ClassSession, ClassSession.course_id == Course.id)
        .group_by(
            Course.id,
            Course.title,
            Course.code,
            Course.credits,
            Course.teacher_id,
            Teacher.first_name,
            Teacher.last_name,
        )
        .order_by(Course.id)
    )
    rows = [CourseDetails(**row._mapping) for row in db.execute(query).all()]
    cache_service.set_json(COURSES_CACHE_KEY, [row.model_dump() for row in rows])
    return [row for row in rows if row.teacher_id == current_teacher.id]


@app.get("/courses/{course_id}", response_model=CourseRead, tags=["courses"])
def get_course(
    course_id: int,
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> Course:
    return get_or_404(db, Course, course_id)


@app.patch("/courses/{course_id}", response_model=CourseRead, tags=["courses"])
def update_course(
    course_id: int,
    payload: CourseUpdate,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> Course:
    course = get_teacher_course_or_403(db, course_id, current_teacher.id)
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(course, field, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Course code must be unique") from exc
    db.refresh(course)
    invalidate_cache()
    return course


@app.delete("/courses/{course_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["courses"])
def delete_course(
    course_id: int,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> Response:
    course = get_teacher_course_or_403(db, course_id, current_teacher.id)
    db.delete(course)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Course deletion violates data integrity") from exc
    invalidate_cache()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/classes", response_model=ClassSessionRead, status_code=status.HTTP_201_CREATED, tags=["classes"])
def create_class_session(
    payload: ClassSessionCreate,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> ClassSession:
    get_teacher_course_or_403(db, payload.course_id, current_teacher.id)
    if class_session_conflict_exists(db, payload.course_id, payload.session_date, payload.start_time, payload.classroom):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Class session violates schedule uniqueness constraints")
    class_session = ClassSession(**payload.model_dump())
    db.add(class_session)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Class session violates schedule uniqueness constraints",
        ) from exc
    db.refresh(class_session)
    invalidate_cache()
    return class_session


@app.get("/classes", response_model=list[ClassSessionRead], tags=["classes"])
def list_class_sessions(
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> list[ClassSession]:
    return db.scalars(
        select(ClassSession).order_by(ClassSession.session_date, ClassSession.start_time, ClassSession.id)
    ).all()


@app.get("/classes/my", response_model=list[ClassSessionRead], tags=["classes"])
def list_my_class_sessions(
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> list[ClassSession]:
    query = (
        select(ClassSession)
        .join(Course, Course.id == ClassSession.course_id)
        .where(Course.teacher_id == current_teacher.id)
        .order_by(ClassSession.session_date, ClassSession.start_time, ClassSession.id)
    )
    return db.scalars(query).all()


@app.get("/classes/{class_session_id}", response_model=ClassSessionRead, tags=["classes"])
def get_class_session(
    class_session_id: int,
    db: Session = Depends(get_db),
    _: Teacher = Depends(get_current_teacher),
) -> ClassSession:
    return get_or_404(db, ClassSession, class_session_id)


@app.patch("/classes/{class_session_id}", response_model=ClassSessionRead, tags=["classes"])
def update_class_session(
    class_session_id: int,
    payload: ClassSessionUpdate,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> ClassSession:
    class_session = get_teacher_class_session_or_403(db, class_session_id, current_teacher.id)
    data = payload.model_dump(exclude_unset=True)
    if "course_id" in data:
        get_teacher_course_or_403(db, data["course_id"], current_teacher.id)
    if "start_time" in data and "end_time" not in data:
        data["end_time"] = class_session.end_time
    if "end_time" in data and "start_time" not in data:
        data["start_time"] = class_session.start_time
    effective_course_id = data.get("course_id", class_session.course_id)
    effective_session_date = data.get("session_date", class_session.session_date)
    effective_start_time = data.get("start_time", class_session.start_time)
    effective_classroom = data.get("classroom", class_session.classroom)
    if class_session_conflict_exists(
        db,
        effective_course_id,
        effective_session_date,
        effective_start_time,
        effective_classroom,
        exclude_id=class_session.id,
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Class session violates schedule uniqueness constraints")
    for field, value in data.items():
        setattr(class_session, field, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Class session violates schedule uniqueness constraints",
        ) from exc
    db.refresh(class_session)
    invalidate_cache()
    return class_session


@app.delete("/classes/{class_session_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["classes"])
def delete_class_session(
    class_session_id: int,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> Response:
    class_session = get_teacher_class_session_or_403(db, class_session_id, current_teacher.id)
    db.delete(class_session)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Class session deletion violates data integrity") from exc
    invalidate_cache()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/grades", response_model=list[GradeDetails], tags=["grades"])
def list_grades(
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> list[GradeDetails]:
    cached = cache_service.get_json(GRADES_CACHE_KEY)
    if cached is not None:
        teacher_rows = [item for item in cached if item["teacher_id"] == current_teacher.id]
        return [GradeDetails(**item) for item in teacher_rows]

    query = (
        select(
            Grade.id,
            Grade.value,
            Grade.comment,
            Grade.graded_at,
            Student.id.label("student_id"),
            (Student.first_name + " " + Student.last_name).label("student_name"),
            Course.teacher_id.label("teacher_id"),
            Course.code.label("course_code"),
            Course.title.label("course_title"),
            ClassSession.id.label("class_session_id"),
            ClassSession.session_date,
            ClassSession.classroom,
        )
        .join(Student, Student.id == Grade.student_id)
        .join(ClassSession, ClassSession.id == Grade.class_session_id)
        .join(Course, Course.id == ClassSession.course_id)
        .order_by(ClassSession.session_date, ClassSession.start_time, Grade.id)
    )
    raw_rows = [dict(row._mapping) for row in db.execute(query).all()]
    cache_service.set_json(GRADES_CACHE_KEY, raw_rows)
    teacher_rows = [item for item in raw_rows if item["teacher_id"] == current_teacher.id]
    return [GradeDetails(**item) for item in teacher_rows]


@app.patch("/grades/bulk-review", response_model=list[GradeRead], tags=["grades"])
def update_grades_bulk(
    payload: GradeBulkUpdate,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> list[Grade]:
    updated: list[Grade] = []
    try:
        for item in payload.grades:
            grade = get_teacher_grade_or_403(db, item.grade_id, current_teacher.id)
            grade.value = item.value
            grade.comment = item.comment
            updated.append(grade)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Bulk grade update violates data integrity") from exc
    for grade in updated:
        db.refresh(grade)
    invalidate_cache()
    return updated


@app.get("/grades/{grade_id}", response_model=GradeRead, tags=["grades"])
def get_grade(
    grade_id: int,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> Grade:
    return get_teacher_grade_or_403(db, grade_id, current_teacher.id)


@app.post("/grades", response_model=GradeRead, status_code=status.HTTP_201_CREATED, tags=["grades"])
def create_grade(
    payload: GradeCreate,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> Grade:
    get_or_404(db, Student, payload.student_id)
    get_teacher_class_session_or_403(db, payload.class_session_id, current_teacher.id)
    if grade_exists(db, payload.student_id, payload.class_session_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Grade for this student and class session already exists",
        )
    grade = Grade(**payload.model_dump())
    db.add(grade)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Grade for this student and class session already exists",
        ) from exc
    db.refresh(grade)
    invalidate_cache()
    return grade


@app.patch("/grades/{grade_id}", response_model=GradeRead, tags=["grades"])
def update_grade(
    grade_id: int,
    payload: GradeUpdate,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> Grade:
    grade = get_teacher_grade_or_403(db, grade_id, current_teacher.id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(grade, field, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Grade update violates data integrity") from exc
    db.refresh(grade)
    invalidate_cache()
    return grade


@app.post("/grades/bulk", response_model=list[GradeRead], status_code=status.HTTP_201_CREATED, tags=["grades"])
def create_grades_bulk(
    payload: GradeBulkCreate,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> list[Grade]:
    created: list[Grade] = []
    try:
        for item in payload.grades:
            get_or_404(db, Student, item.student_id)
            get_teacher_class_session_or_403(db, item.class_session_id, current_teacher.id)
            if grade_exists(db, item.student_id, item.class_session_id):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="One or more grades already exist for the provided student and class session pairs",
                )
            grade = Grade(**item.model_dump())
            db.add(grade)
            created.append(grade)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="One or more grades already exist for the provided student and class session pairs",
        ) from exc
    for grade in created:
        db.refresh(grade)
    invalidate_cache()
    return created



@app.delete("/grades/{grade_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["grades"])
def delete_grade(
    grade_id: int,
    db: Session = Depends(get_db),
    current_teacher: Teacher = Depends(get_current_teacher),
) -> Response:
    grade = get_teacher_grade_or_403(db, grade_id, current_teacher.id)
    db.delete(grade)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Grade deletion violates data integrity") from exc
    invalidate_cache()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
