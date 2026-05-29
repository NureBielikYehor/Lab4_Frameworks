from datetime import date, datetime, time
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator, model_validator


NameStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
TitleStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortCodeStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
DepartmentStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
ClassroomStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
CommentStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
PasswordStr = Annotated[str, StringConstraints(min_length=8, max_length=128)]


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


class TeacherRegister(TeacherBase):
    password: PasswordStr


class TeacherUpdate(BaseModel):
    first_name: NameStr | None = None
    last_name: NameStr | None = None
    email: EmailStr | None = None
    department: DepartmentStr | None = None
    password: PasswordStr | None = None
    hired_on: date | None = None

    @field_validator("hired_on")
    @classmethod
    def validate_hired_on(cls, value: date | None) -> date | None:
        if value is not None and value > date.today():
            raise ValueError("Hire date cannot be in the future")
        return value


class TeacherRead(TeacherBase):
    id: int

    model_config = ConfigDict(from_attributes=True)


class TeacherLogin(BaseModel):
    email: EmailStr
    password: PasswordStr


class TeacherAuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    teacher: TeacherRead


class CoursePayload(BaseModel):
    title: TitleStr
    code: ShortCodeStr
    credits: int = Field(..., ge=1, le=10)


class CourseCreate(CoursePayload):
    pass


class CourseUpdate(BaseModel):
    title: TitleStr | None = None
    code: ShortCodeStr | None = None
    credits: int | None = Field(default=None, ge=1, le=10)


class CourseRead(CoursePayload):
    id: int
    teacher_id: int

    model_config = ConfigDict(from_attributes=True)


class ClassSessionBase(BaseModel):
    course_id: int
    session_date: date
    classroom: ClassroomStr
    start_time: time
    end_time: time

    @model_validator(mode="after")
    def validate_time_range(self) -> "ClassSessionBase":
        if self.end_time <= self.start_time:
            raise ValueError("End time must be later than start time")
        return self


class ClassSessionCreate(ClassSessionBase):
    pass


class ClassSessionUpdate(BaseModel):
    course_id: int | None = None
    session_date: date | None = None
    classroom: ClassroomStr | None = None
    start_time: time | None = None
    end_time: time | None = None

    @model_validator(mode="after")
    def validate_time_range(self) -> "ClassSessionUpdate":
        if self.start_time is not None and self.end_time is not None and self.end_time <= self.start_time:
            raise ValueError("End time must be later than start time")
        return self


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
    class_session_id: int
    session_date: date
    classroom: str


class CourseDetails(BaseModel):
    id: int
    title: str
    code: str
    credits: int
    teacher_id: int
    teacher_name: str
    classes_count: int
