from datetime import date, datetime, time
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator, model_validator


NameStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
TitleStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortCodeStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
DepartmentStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
ClassroomStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
WeekdayStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
CommentStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class StudentBase(BaseModel):
    first_name: NameStr
    last_name: NameStr
    email: EmailStr
    enrollment_year: int = Field(..., ge=2000, le=2100)

    @field_validator("enrollment_year")
    @classmethod
    def validate_enrollment_year(cls, value: int) -> int:
        if value > date.today().year:
            raise ValueError("Enrollment year cannot be in the future")
        return value


class StudentCreate(StudentBase):
    pass


class StudentUpdate(BaseModel):
    first_name: NameStr | None = None
    last_name: NameStr | None = None
    email: EmailStr | None = None
    enrollment_year: int | None = Field(default=None, ge=2000, le=2100)

    @field_validator("enrollment_year")
    @classmethod
    def validate_enrollment_year(cls, value: int | None) -> int | None:
        if value is not None and value > date.today().year:
            raise ValueError("Enrollment year cannot be in the future")
        return value


class StudentRead(StudentBase):
    id: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TeacherBase(BaseModel):
    first_name: NameStr
    last_name: NameStr
    email: EmailStr
    department: DepartmentStr
    hired_on: date

    @field_validator("hired_on")
    @classmethod
    def validate_hired_on(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("Hire date cannot be in the future")
        return value


class TeacherCreate(TeacherBase):
    pass


class TeacherRead(TeacherBase):
    id: int

    model_config = ConfigDict(from_attributes=True)


class CourseBase(BaseModel):
    title: TitleStr
    code: ShortCodeStr
    credits: int = Field(..., ge=1, le=10)
    teacher_id: int


class CourseCreate(CourseBase):
    pass


class CourseUpdate(BaseModel):
    title: TitleStr | None = None
    code: ShortCodeStr | None = None
    credits: int | None = Field(default=None, ge=1, le=10)
    teacher_id: int | None = None


class CourseRead(CourseBase):
    id: int

    model_config = ConfigDict(from_attributes=True)


class ClassSessionBase(BaseModel):
    course_id: int
    classroom: ClassroomStr
    weekday: WeekdayStr
    start_time: time
    end_time: time
    capacity: int = Field(..., gt=0)

    @field_validator("weekday")
    @classmethod
    def normalize_weekday(cls, value: str) -> str:
        return value.capitalize()

    @model_validator(mode="after")
    def validate_time_range(self) -> "ClassSessionBase":
        if self.end_time <= self.start_time:
            raise ValueError("End time must be later than start time")
        return self


class ClassSessionCreate(ClassSessionBase):
    pass


class ClassSessionRead(ClassSessionBase):
    id: int

    model_config = ConfigDict(from_attributes=True)


class GradeBase(BaseModel):
    student_id: int
    class_session_id: int
    value: int = Field(..., ge=0, le=100)
    comment: CommentStr | None = None


class GradeCreate(GradeBase):
    pass


class GradeBulkCreate(BaseModel):
    grades: list[GradeCreate] = Field(..., min_length=1)


class GradeBulkUpdateItem(BaseModel):
    grade_id: int = Field(..., gt=0)
    value: int = Field(..., ge=0, le=100)
    comment: CommentStr | None = None


class GradeBulkUpdate(BaseModel):
    grades: list[GradeBulkUpdateItem] = Field(..., min_length=1)


class GradeUpdate(BaseModel):
    value: int | None = Field(default=None, ge=0, le=100)
    comment: CommentStr | None = None


class GradeRead(GradeBase):
    id: int
    graded_at: datetime

    model_config = ConfigDict(from_attributes=True)


class GradeDetails(BaseModel):
    id: int
    value: int
    comment: str | None
    graded_at: datetime
    student_id: int
    student_name: str
    course_code: str
    course_title: str
    classroom: str
    weekday: str


class CourseDetails(BaseModel):
    id: int
    title: str
    code: str
    credits: int
    teacher_id: int
    teacher_name: str
    classes_count: int
