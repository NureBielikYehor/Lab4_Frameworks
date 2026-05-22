from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Response, status
from fastapi.openapi.utils import get_openapi
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.cache import cache_service
from app.database import Base, engine, get_db
from app.exceptions import register_exception_handlers
from app.models import ClassSession, Course, Grade, Student, Teacher
from app.schemas import (
    ClassSessionCreate,
    ClassSessionRead,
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
    TeacherCreate,
    TeacherRead,
)


COURSES_CACHE_KEY = "courses:list"
GRADES_CACHE_KEY = "grades:list"


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="University Management API",
    version="1.0.0",
    lifespan=lifespan,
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


@app.get("/")
def root() -> dict[str, str]:
    return {"message": "University Management API is running"}


@app.post("/students", response_model=StudentRead, status_code=status.HTTP_201_CREATED)
def create_student(payload: StudentCreate, db: Session = Depends(get_db)) -> Student:
    student = Student(**payload.model_dump())
    db.add(student)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Student with this email already exists") from exc
    db.refresh(student)
    return student


@app.get("/students", response_model=list[StudentRead])
def list_students(db: Session = Depends(get_db)) -> list[Student]:
    return db.scalars(select(Student).order_by(Student.id)).all()


@app.get("/students/{student_id}", response_model=StudentRead)
def get_student(student_id: int, db: Session = Depends(get_db)) -> Student:
    return get_or_404(db, Student, student_id)


@app.patch("/students/{student_id}", response_model=StudentRead)
def update_student(student_id: int, payload: StudentUpdate, db: Session = Depends(get_db)) -> Student:
    student = get_or_404(db, Student, student_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(student, field, value)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Student email must be unique") from exc
    db.refresh(student)
    return student


@app.delete("/students/{student_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_student(student_id: int, db: Session = Depends(get_db)) -> Response:
    with db.begin():
        student = get_or_404(db, Student, student_id)
        db.delete(student)
    invalidate_cache()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/teachers", response_model=TeacherRead, status_code=status.HTTP_201_CREATED)
def create_teacher(payload: TeacherCreate, db: Session = Depends(get_db)) -> Teacher:
    teacher = Teacher(**payload.model_dump())
    db.add(teacher)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Teacher with this email already exists") from exc
    db.refresh(teacher)
    return teacher


@app.get("/teachers", response_model=list[TeacherRead])
def list_teachers(db: Session = Depends(get_db)) -> list[Teacher]:
    return db.scalars(select(Teacher).order_by(Teacher.id)).all()


@app.post("/courses", response_model=CourseRead, status_code=status.HTTP_201_CREATED)
def create_course(payload: CourseCreate, db: Session = Depends(get_db)) -> Course:
    get_or_404(db, Teacher, payload.teacher_id)
    course = Course(**payload.model_dump())
    db.add(course)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Course code must be unique") from exc
    db.refresh(course)
    invalidate_cache()
    return course


@app.get("/courses", response_model=list[CourseDetails])
def list_courses(db: Session = Depends(get_db)) -> list[CourseDetails]:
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


@app.get("/courses/{course_id}", response_model=CourseRead)
def get_course(course_id: int, db: Session = Depends(get_db)) -> Course:
    return get_or_404(db, Course, course_id)


@app.patch("/courses/{course_id}", response_model=CourseRead)
def update_course(course_id: int, payload: CourseUpdate, db: Session = Depends(get_db)) -> Course:
    course = get_or_404(db, Course, course_id)
    data = payload.model_dump(exclude_unset=True)
    if "teacher_id" in data:
        get_or_404(db, Teacher, data["teacher_id"])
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


@app.delete("/courses/{course_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_course(course_id: int, db: Session = Depends(get_db)) -> Response:
    with db.begin():
        course = get_or_404(db, Course, course_id)
        db.delete(course)
    invalidate_cache()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.post("/classes", response_model=ClassSessionRead, status_code=status.HTTP_201_CREATED)
def create_class_session(payload: ClassSessionCreate, db: Session = Depends(get_db)) -> ClassSession:
    get_or_404(db, Course, payload.course_id)
    class_session = ClassSession(**payload.model_dump())
    db.add(class_session)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Class session violates schedule uniqueness or capacity constraints",
        ) from exc
    db.refresh(class_session)
    invalidate_cache()
    return class_session


@app.get("/classes", response_model=list[ClassSessionRead])
def list_class_sessions(db: Session = Depends(get_db)) -> list[ClassSession]:
    return db.scalars(select(ClassSession).order_by(ClassSession.id)).all()


@app.post("/grades", response_model=GradeRead, status_code=status.HTTP_201_CREATED)
def create_grade(payload: GradeCreate, db: Session = Depends(get_db)) -> Grade:
    get_or_404(db, Student, payload.student_id)
    get_or_404(db, ClassSession, payload.class_session_id)
    grade = Grade(**payload.model_dump())
    db.add(grade)
    db.commit()
    db.refresh(grade)
    invalidate_cache()
    return grade


@app.post("/grades/bulk", response_model=list[GradeRead], status_code=status.HTTP_201_CREATED)
def create_grades_bulk(payload: GradeBulkCreate, db: Session = Depends(get_db)) -> list[Grade]:
    created: list[Grade] = []
    with db.begin():
        for item in payload.grades:
            get_or_404(db, Student, item.student_id)
            get_or_404(db, ClassSession, item.class_session_id)
            grade = Grade(**item.model_dump())
            db.add(grade)
            created.append(grade)
    for grade in created:
        db.refresh(grade)
    invalidate_cache()
    return created


@app.patch("/grades/bulk-review", response_model=list[GradeRead])
def update_grades_bulk(payload: GradeBulkUpdate, db: Session = Depends(get_db)) -> list[Grade]:
    updated: list[Grade] = []
    with db.begin():
        for item in payload.grades:
            grade = get_or_404(db, Grade, item.grade_id)
            grade.value = item.value
            grade.comment = item.comment
            updated.append(grade)
    for grade in updated:
        db.refresh(grade)
    invalidate_cache()
    return updated


@app.get("/grades", response_model=list[GradeDetails])
def list_grades(db: Session = Depends(get_db)) -> list[GradeDetails]:
    cached = cache_service.get_json(GRADES_CACHE_KEY)
    if cached is not None:
        return [GradeDetails(**item) for item in cached]

    query = (
        select(
            Grade.id,
            Grade.value,
            Grade.comment,
            Grade.graded_at,
            Student.id.label("student_id"),
            (Student.first_name + " " + Student.last_name).label("student_name"),
            Course.code.label("course_code"),
            Course.title.label("course_title"),
            ClassSession.classroom,
            ClassSession.weekday,
        )
        .join(Student, Student.id == Grade.student_id)
        .join(ClassSession, ClassSession.id == Grade.class_session_id)
        .join(Course, Course.id == ClassSession.course_id)
        .order_by(Grade.id)
    )
    rows = [GradeDetails(**row._mapping) for row in db.execute(query).all()]
    cache_service.set_json(GRADES_CACHE_KEY, [row.model_dump() for row in rows])
    return rows


@app.get("/grades/{grade_id}", response_model=GradeRead)
def get_grade(grade_id: int, db: Session = Depends(get_db)) -> Grade:
    grade = db.scalar(select(Grade).options(joinedload(Grade.class_session)).where(Grade.id == grade_id))
    if grade is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grade not found")
    return grade


@app.patch("/grades/{grade_id}", response_model=GradeRead)
def update_grade(grade_id: int, payload: GradeUpdate, db: Session = Depends(get_db)) -> Grade:
    grade = get_or_404(db, Grade, grade_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(grade, field, value)
    db.commit()
    db.refresh(grade)
    invalidate_cache()
    return grade


@app.delete("/grades/{grade_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_grade(grade_id: int, db: Session = Depends(get_db)) -> Response:
    with db.begin():
        grade = get_or_404(db, Grade, grade_id)
        db.delete(grade)
    invalidate_cache()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
