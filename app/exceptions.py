from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


FIELD_LABELS = {
    "first_name": "Ім'я",
    "last_name": "Прізвище",
    "email": "Email",
    "password": "Пароль",
    "enrollment_year": "Рік вступу",
    "department": "Кафедра",
    "hired_on": "Дата прийняття на роботу",
    "title": "Назва курсу",
    "code": "Код курсу",
    "credits": "Кредити",
    "teacher_id": "ID викладача",
    "course_id": "ID курсу",
    "session_date": "Дата заняття",
    "classroom": "Аудиторія",
    "start_time": "Час початку",
    "end_time": "Час завершення",
    "student_id": "ID студента",
    "class_session_id": "ID заняття",
    "value": "Оцінка",
    "comment": "Коментар",
    "grade_id": "ID оцінки",
}


def _field_name(location: tuple) -> str:
    body_path = [str(item) for item in location if item != "body"]
    if not body_path:
        return "Поле"
    last = body_path[-1]
    return FIELD_LABELS.get(last, ".".join(body_path))


def _format_validation_error(error: dict) -> str:
    field_name = _field_name(tuple(error.get("loc", ())))
    error_type = error.get("type")
    context = error.get("ctx", {})

    if error_type == "missing":
        return f"{field_name} є обов'язковим"
    if error_type == "string_too_short":
        return f"{field_name} не може бути порожнім"
    if error_type == "string_too_long":
        return f"{field_name} перевищує допустиму довжину"
    if error_type == "greater_than":
        return f"{field_name} має бути більшим за {context.get('gt')}"
    if error_type == "greater_than_equal":
        return f"{field_name} має бути не меншим за {context.get('ge')}"
    if error_type == "less_than":
        return f"{field_name} має бути меншим за {context.get('lt')}"
    if error_type == "less_than_equal":
        return f"{field_name} має бути не більшим за {context.get('le')}"
    if error_type == "value_error":
        return str(context.get("error", "Некоректне значення"))

    return error.get("msg", "Некоректне значення")


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        messages = [_format_validation_error(error) for error in exc.errors()]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": messages},
        )
