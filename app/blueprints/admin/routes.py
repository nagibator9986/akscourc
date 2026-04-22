import os
import re
import uuid

from flask import (
    render_template,
    redirect,
    url_for,
    flash,
    abort,
    request,
    current_app,
)
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename

from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileAllowed
from wtforms import StringField, SubmitField
from wtforms.validators import DataRequired, Optional, Length

from ...extensions import db
from ...models import (
    Course,
    CourseModule,
    Lesson,
    Test,
    Question,
    AnswerOption,
    CourseTheme,
    LessonBlock,
    CertificateBranding,
)
from ...forms import (
    CourseForm,
    ModuleForm,
    LessonForm,
    TestForm,
    QuestionForm,
    CourseThemeForm,
    LessonBlockForm,
)
from . import admin_bp


# --------------------------
# Хелпер: только админ
# --------------------------
def admin_required():
    if not current_user.is_authenticated or not current_user.is_admin():
        abort(403)


@admin_bp.before_request
def check_admin():
    admin_required()


# --------------------------
# Хелпер для загрузки файлов
# --------------------------
def allowed_file(filename):
    if "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in current_app.config.get("ALLOWED_EXTENSIONS", set())


def safe_filename(original: str) -> str:
    """Создаёт безопасное имя файла с уникальным хвостом, сохраняет расширение и кириллицу транслитом через secure_filename."""
    name = secure_filename(original or "file")
    if not name:
        name = "file"
    base, dot, ext = name.rpartition(".")
    if dot:
        unique = f"{base}-{uuid.uuid4().hex[:8]}.{ext.lower()}"
    else:
        unique = f"{name}-{uuid.uuid4().hex[:8]}"
    return unique


def save_upload(file_storage, subdir: str) -> str | None:
    """Сохраняет файл и возвращает относительный путь (относительно UPLOAD_FOLDER), либо None."""
    if not file_storage or not getattr(file_storage, "filename", ""):
        return None
    if not allowed_file(file_storage.filename):
        return None
    filename = safe_filename(file_storage.filename)
    upload_root = current_app.config["UPLOAD_FOLDER"]
    dir_full = os.path.join(upload_root, subdir)
    os.makedirs(dir_full, exist_ok=True)
    full_path = os.path.join(dir_full, filename)
    file_storage.save(full_path)
    rel_path = os.path.join(subdir, filename).replace("\\", "/")
    return rel_path


def delete_upload(rel_path: str | None):
    """Удаляет файл, сохранённый через save_upload, если он существует."""
    if not rel_path:
        return
    upload_root = current_app.config["UPLOAD_FOLDER"]
    full = os.path.join(upload_root, rel_path)
    try:
        if os.path.isfile(full):
            os.remove(full)
    except OSError:
        pass


def normalize_video_url(url: str | None) -> str | None:
    """
    Преобразует обычные ссылки YouTube/Vimeo в embed-формат,
    подходящий для вставки в <iframe>.
    """
    if not url:
        return url
    url = url.strip()
    if not url:
        return None

    # уже embed — ничего не делаем
    if "youtube.com/embed/" in url or "player.vimeo.com/video/" in url:
        return url

    # youtu.be/<id>
    m = re.match(r"https?://youtu\.be/([A-Za-z0-9_-]{6,})", url)
    if m:
        return f"https://www.youtube.com/embed/{m.group(1)}"

    # youtube.com/watch?v=<id>
    m = re.match(r"https?://(?:www\.)?youtube\.com/watch\?(?:.*&)?v=([A-Za-z0-9_-]{6,})", url)
    if m:
        return f"https://www.youtube.com/embed/{m.group(1)}"

    # youtube shorts
    m = re.match(r"https?://(?:www\.)?youtube\.com/shorts/([A-Za-z0-9_-]{6,})", url)
    if m:
        return f"https://www.youtube.com/embed/{m.group(1)}"

    # vimeo.com/<id>
    m = re.match(r"https?://(?:www\.)?vimeo\.com/(\d+)", url)
    if m:
        return f"https://player.vimeo.com/video/{m.group(1)}"

    return url


# --------------------------
# Форма брендинга сертификатов
# --------------------------
class CertificateBrandingForm(FlaskForm):
    company_name = StringField(
        "Название компании на сертификате",
        validators=[DataRequired(), Length(max=255)],
    )
    company_subtitle = StringField(
        "Подзаголовок (описание компании / платформы)",
        validators=[Optional(), Length(max=255)],
    )
    director_title = StringField(
        "Должность подписанта",
        default="Руководитель",
        validators=[Optional(), Length(max=255)],
    )
    director_name = StringField(
        "ФИО подписанта",
        validators=[Optional(), Length(max=255)],
    )
    logo_image = FileField(
        "Логотип (PNG / JPG, опционально)",
        validators=[Optional(), FileAllowed(["png", "jpg", "jpeg"], "Разрешены только изображения PNG/JPG")],
    )
    seal_image = FileField(
        "Печать (PNG / JPG, опционально)",
        validators=[Optional(), FileAllowed(["png", "jpg", "jpeg"], "Разрешены только изображения PNG/JPG")],
    )
    submit = SubmitField("Сохранить настройки")


@admin_bp.route("/certificate-branding", methods=["GET", "POST"])
def certificate_branding():
    branding = CertificateBranding.get_singleton()
    form = CertificateBrandingForm(obj=branding)

    if form.validate_on_submit():
        branding.company_name = form.company_name.data.strip()
        branding.company_subtitle = (form.company_subtitle.data or "").strip()
        branding.director_title = (form.director_title.data or "").strip()
        branding.director_name = (form.director_name.data or "").strip()

        upload_root = os.path.join(
            current_app.root_path,
            "static",
            "uploads",
            "certificate_branding",
        )
        os.makedirs(upload_root, exist_ok=True)

        if form.logo_image.data:
            logo_file = form.logo_image.data
            filename = secure_filename(logo_file.filename)
            _, ext = os.path.splitext(filename)
            ext = ext.lower() or ".png"
            logo_filename = f"logo_{branding.id}{ext}"
            logo_path_abs = os.path.join(upload_root, logo_filename)
            logo_file.save(logo_path_abs)
            branding.logo_image_path = os.path.join(
                "uploads", "certificate_branding", logo_filename
            ).replace("\\", "/")

        if form.seal_image.data:
            seal_file = form.seal_image.data
            filename = secure_filename(seal_file.filename)
            _, ext = os.path.splitext(filename)
            ext = ext.lower() or ".png"
            seal_filename = f"seal_{branding.id}{ext}"
            seal_path_abs = os.path.join(upload_root, seal_filename)
            seal_file.save(seal_path_abs)
            branding.seal_image_path = os.path.join(
                "uploads", "certificate_branding", seal_filename
            ).replace("\\", "/")

        db.session.commit()
        flash("Настройки сертификата успешно обновлены.", "success")
        return redirect(url_for("admin.certificate_branding"))

    return render_template(
        "admin_certificate_branding.html",
        form=form,
        branding=branding,
    )


# --------------------------
# Дашборд
# --------------------------
@admin_bp.route("/")
def dashboard():
    courses_count = Course.query.count()
    tests_count = Test.query.count()
    themes_count = CourseTheme.query.count()
    lessons_count = Lesson.query.count()
    from ...models import User
    students_count = User.query.filter_by(role="student").count()
    return render_template(
        "admin_dashboard.html",
        courses_count=courses_count,
        tests_count=tests_count,
        themes_count=themes_count,
        lessons_count=lessons_count,
        students_count=students_count,
    )


# --------------------------
# Темы оформления
# --------------------------
@admin_bp.route("/themes")
def themes_list():
    themes = CourseTheme.query.all()
    return render_template("admin_themes.html", themes=themes)


@admin_bp.route("/themes/create", methods=["GET", "POST"])
def theme_create():
    form = CourseThemeForm()
    if form.validate_on_submit():
        theme = CourseTheme(
            name=form.name.data,
            primary_color=form.primary_color.data or "#6366F1",
            accent_color=form.accent_color.data or "#22C55E",
            background_color=form.background_color.data or "#F8FAFF",
            card_style=form.card_style.data or "flat",
            font_family=form.font_family.data or "Inter",
        )
        db.session.add(theme)
        db.session.commit()
        flash("Тема создана", "success")
        return redirect(url_for("admin.themes_list"))
    return render_template("admin_theme_form.html", form=form)


# --------------------------
# Курсы
# --------------------------
@admin_bp.route("/courses")
def courses_list():
    courses = Course.query.order_by(Course.id.desc()).all()
    return render_template("admin_courses.html", courses=courses)


@admin_bp.route("/courses/<int:course_id>/delete", methods=["POST"])
def delete_course(course_id):
    course = Course.query.get_or_404(course_id)
    title = course.title
    db.session.delete(course)
    db.session.commit()
    flash(f"Курс «{title}» был окончательно удалён.", "success")
    return redirect(url_for("admin.courses_list"))


@admin_bp.route("/courses/create", methods=["GET", "POST"])
def course_create():
    form = CourseForm()
    themes = CourseTheme.query.all()
    form.theme_id.choices = [(0, "Без темы")] + [(t.id, t.name) for t in themes]

    if form.validate_on_submit():
        theme_id = form.theme_id.data or None
        if theme_id == 0:
            theme_id = None

        course = Course(
            title=form.title.data,
            slug=form.slug.data,
            description=form.description.data,
            category=form.category.data,
            level=form.level.data,
            image_url=form.image_url.data,
            hero_image_url=form.hero_image_url.data,
            estimated_duration_minutes=form.estimated_duration_minutes.data or 0,
            requirements=form.requirements.data,
            outcomes=form.outcomes.data,
            is_sequential=form.is_sequential.data,
            is_published=form.is_published.data,
            theme_id=theme_id,
        )
        db.session.add(course)
        db.session.commit()
        flash("Курс создан", "success")
        return redirect(url_for("admin.courses_list"))
    return render_template("admin_course_form.html", form=form)


@admin_bp.route("/courses/<int:course_id>/edit", methods=["GET", "POST"])
def course_edit(course_id):
    course = Course.query.get_or_404(course_id)
    form = CourseForm(obj=course)
    themes = CourseTheme.query.all()
    form.theme_id.choices = [(0, "Без темы")] + [(t.id, t.name) for t in themes]
    if request.method == "GET":
        form.theme_id.data = course.theme_id or 0

    if form.validate_on_submit():
        theme_id = form.theme_id.data or None
        if theme_id == 0:
            theme_id = None

        course.title = form.title.data
        course.slug = form.slug.data
        course.description = form.description.data
        course.category = form.category.data
        course.level = form.level.data
        course.image_url = form.image_url.data
        course.hero_image_url = form.hero_image_url.data
        course.estimated_duration_minutes = form.estimated_duration_minutes.data or 0
        course.requirements = form.requirements.data
        course.outcomes = form.outcomes.data
        course.is_sequential = form.is_sequential.data
        course.is_published = form.is_published.data
        course.theme_id = theme_id
        db.session.commit()
        flash("Курс сохранён", "success")
        return redirect(url_for("admin.courses_list"))
    return render_template("admin_course_form.html", form=form, course=course)


# --------------------------
# Модули
# --------------------------
@admin_bp.route("/courses/<int:course_id>/modules")
def modules_list(course_id):
    course = Course.query.get_or_404(course_id)
    modules = CourseModule.query.filter_by(course_id=course.id).order_by(CourseModule.order_index).all()
    return render_template("admin_modules.html", course=course, modules=modules)


@admin_bp.route("/courses/<int:course_id>/modules/create", methods=["GET", "POST"])
def module_create(course_id):
    course = Course.query.get_or_404(course_id)
    form = ModuleForm()
    if form.validate_on_submit():
        module = CourseModule(
            course_id=course.id,
            title=form.title.data,
            description=form.description.data,
            order_index=form.order_index.data or 0,
        )
        db.session.add(module)
        db.session.commit()
        flash("Модуль создан", "success")
        return redirect(url_for("admin.modules_list", course_id=course.id))
    return render_template("admin_module_form.html", form=form, course=course)


@admin_bp.route("/modules/<int:module_id>/edit", methods=["GET", "POST"])
def module_edit(module_id):
    module = CourseModule.query.get_or_404(module_id)
    form = ModuleForm(obj=module)
    if form.validate_on_submit():
        module.title = form.title.data
        module.description = form.description.data
        module.order_index = form.order_index.data or 0
        db.session.commit()
        flash("Модуль сохранён", "success")
        return redirect(url_for("admin.modules_list", course_id=module.course_id))
    return render_template("admin_module_form.html", form=form, course=module.course, module=module)


@admin_bp.route("/modules/<int:module_id>/delete", methods=["POST"])
def module_delete(module_id):
    module = CourseModule.query.get_or_404(module_id)
    course_id = module.course_id
    db.session.delete(module)
    db.session.commit()
    flash("Модуль удалён", "success")
    return redirect(url_for("admin.modules_list", course_id=course_id))


# --------------------------
# Уроки
# --------------------------
@admin_bp.route("/modules/<int:module_id>/lessons")
def lessons_list(module_id):
    module = CourseModule.query.get_or_404(module_id)
    lessons = Lesson.query.filter_by(module_id=module.id).order_by(Lesson.order_index).all()
    return render_template("admin_lessons.html", module=module, lessons=lessons)


@admin_bp.route("/modules/<int:module_id>/lessons/create", methods=["GET", "POST"])
def lesson_create(module_id):
    module = CourseModule.query.get_or_404(module_id)
    form = LessonForm()
    if form.validate_on_submit():
        lesson = Lesson(
            module_id=module.id,
            title=form.title.data,
            summary=form.summary.data,
            order_index=form.order_index.data or 0,
            is_preview=form.is_preview.data,
        )
        db.session.add(lesson)
        db.session.commit()
        flash("Урок создан", "success")
        return redirect(url_for("admin.lessons_list", module_id=module.id))
    return render_template("admin_lesson_form.html", form=form, module=module)


@admin_bp.route("/lessons/<int:lesson_id>/edit", methods=["GET", "POST"])
def lesson_edit(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    form = LessonForm(obj=lesson)
    if form.validate_on_submit():
        lesson.title = form.title.data
        lesson.summary = form.summary.data
        lesson.order_index = form.order_index.data or 0
        lesson.is_preview = form.is_preview.data
        db.session.commit()
        flash("Урок сохранён", "success")
        return redirect(url_for("admin.lessons_list", module_id=lesson.module_id))
    return render_template("admin_lesson_form.html", form=form, module=lesson.module, lesson=lesson)


@admin_bp.route("/lessons/<int:lesson_id>/delete", methods=["POST"])
def lesson_delete(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    module_id = lesson.module_id
    # Удаляем файлы блоков
    for block in lesson.blocks:
        delete_upload(block.video_file_path)
        delete_upload(block.image_path)
        delete_upload(block.file_path)
    db.session.delete(lesson)
    db.session.commit()
    flash("Урок удалён", "success")
    return redirect(url_for("admin.lessons_list", module_id=module_id))


# --------------------------
# Блоки урока (ТЕКСТ/ВИДЕО/ФАЙЛЫ/ИЗОБРАЖЕНИЯ/ЦИТАТЫ)
# --------------------------
@admin_bp.route("/lessons/<int:lesson_id>/blocks")
def lesson_blocks_list(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    blocks = LessonBlock.query.filter_by(lesson_id=lesson.id).order_by(LessonBlock.order_index).all()
    return render_template("admin_lesson_blocks.html", lesson=lesson, blocks=blocks)


def _apply_block_content(block, form, lesson):
    """Общая логика обработки типов блоков и файлов для create/edit."""
    block.block_type = form.block_type.data
    block.title = form.title.data
    block.text_content = form.text_content.data
    block.order_index = form.order_index.data or 0
    block.alt_text = form.alt_text.data

    course_id = lesson.module.course_id
    subdir_base = f"course_{course_id}/lessons/{lesson.id}"

    # ВИДЕО
    if block.block_type == "video":
        # Приоритет: загруженный файл
        upload = form.video_upload.data
        if upload and getattr(upload, "filename", ""):
            # Удалим предыдущий файл, если был
            delete_upload(block.video_file_path)
            rel_path = save_upload(upload, f"{subdir_base}/video")
            if rel_path:
                block.video_source = "upload"
                block.video_file_path = rel_path
                block.video_url = None
        elif form.video_url.data:
            block.video_source = "youtube"
            block.video_url = normalize_video_url(form.video_url.data)
            # оставляем video_file_path как было (если перешли с upload на url — не удаляем, можно оставить fallback)

    # ИЗОБРАЖЕНИЕ
    elif block.block_type == "image":
        upload = form.image_upload.data
        if upload and getattr(upload, "filename", ""):
            delete_upload(block.image_path)
            rel_path = save_upload(upload, f"{subdir_base}/images")
            if rel_path:
                block.image_path = rel_path

    # ФАЙЛ
    elif block.block_type == "file":
        upload = form.file_upload.data
        if upload and getattr(upload, "filename", ""):
            delete_upload(block.file_path)
            rel_path = save_upload(upload, f"{subdir_base}/files")
            if rel_path:
                block.file_path = rel_path
                block.file_name = upload.filename


@admin_bp.route("/lessons/<int:lesson_id>/blocks/create", methods=["GET", "POST"])
def lesson_block_create(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    form = LessonBlockForm()
    if form.validate_on_submit():
        block = LessonBlock(lesson_id=lesson.id, block_type=form.block_type.data)
        _apply_block_content(block, form, lesson)
        db.session.add(block)
        db.session.commit()
        flash("Блок урока создан", "success")
        return redirect(url_for("admin.lesson_blocks_list", lesson_id=lesson.id))
    return render_template("admin_lesson_block_form.html", form=form, lesson=lesson)


@admin_bp.route("/lesson-blocks/<int:block_id>/edit", methods=["GET", "POST"])
def lesson_block_edit(block_id):
    block = LessonBlock.query.get_or_404(block_id)
    lesson = block.lesson
    form = LessonBlockForm(obj=block)
    if form.validate_on_submit():
        _apply_block_content(block, form, lesson)
        db.session.commit()
        flash("Блок урока сохранён", "success")
        return redirect(url_for("admin.lesson_blocks_list", lesson_id=lesson.id))
    return render_template("admin_lesson_block_form.html", form=form, lesson=lesson, block=block)


@admin_bp.route("/lesson-blocks/<int:block_id>/delete", methods=["POST"])
def lesson_block_delete(block_id):
    block = LessonBlock.query.get_or_404(block_id)
    lesson_id = block.lesson_id
    # Удаляем связанные файлы
    delete_upload(block.video_file_path)
    delete_upload(block.image_path)
    delete_upload(block.file_path)
    db.session.delete(block)
    db.session.commit()
    flash("Блок урока удалён", "success")
    return redirect(url_for("admin.lesson_blocks_list", lesson_id=lesson_id))


# --------------------------
# Тесты / вопросы
# --------------------------
@admin_bp.route("/modules/<int:module_id>/tests")
def module_tests(module_id):
    module = CourseModule.query.get_or_404(module_id)
    tests = Test.query.filter_by(module_id=module.id, type="module").all()
    return render_template("admin_tests.html", module=module, tests=tests)


@admin_bp.route("/courses/<int:course_id>/final-tests")
def course_tests(course_id):
    course = Course.query.get_or_404(course_id)
    tests = Test.query.filter_by(course_id=course.id, type="final").all()
    return render_template("admin_tests.html", course=course, tests=tests)


@admin_bp.route("/modules/<int:module_id>/tests/create", methods=["GET", "POST"])
def module_test_create(module_id):
    module = CourseModule.query.get_or_404(module_id)
    form = TestForm()
    if form.validate_on_submit():
        max_attempts = form.max_attempts.data or None
        test = Test(
            module_id=module.id,
            type="module",
            title=form.title.data,
            description=form.description.data,
            pass_score_percent=form.pass_score_percent.data,
            max_attempts=max_attempts,
        )
        db.session.add(test)
        db.session.commit()
        flash("Тест по модулю создан", "success")
        return redirect(url_for("admin.module_tests", module_id=module.id))
    return render_template("admin_test_form.html", form=form, module=module)


@admin_bp.route("/courses/<int:course_id>/final-tests/create", methods=["GET", "POST"])
def course_test_create(course_id):
    course = Course.query.get_or_404(course_id)
    form = TestForm()
    if form.validate_on_submit():
        max_attempts = form.max_attempts.data or None
        test = Test(
            course_id=course.id,
            type="final",
            title=form.title.data,
            description=form.description.data,
            pass_score_percent=form.pass_score_percent.data,
            max_attempts=max_attempts,
        )
        db.session.add(test)
        db.session.commit()
        flash("Финальный тест создан", "success")
        return redirect(url_for("admin.course_tests", course_id=course.id))
    return render_template("admin_test_form.html", form=form, course=course)


@admin_bp.route("/tests/<int:test_id>/edit", methods=["GET", "POST"])
def test_edit(test_id):
    test = Test.query.get_or_404(test_id)
    form = TestForm(obj=test)
    if form.validate_on_submit():
        test.title = form.title.data
        test.description = form.description.data
        test.pass_score_percent = form.pass_score_percent.data
        test.max_attempts = form.max_attempts.data or None
        db.session.commit()
        flash("Тест обновлён", "success")
        if test.type == "module" and test.module_id:
            return redirect(url_for("admin.module_tests", module_id=test.module_id))
        return redirect(url_for("admin.course_tests", course_id=test.course_id))
    return render_template(
        "admin_test_form.html",
        form=form,
        test=test,
        module=test.module,
        course=test.course,
    )


@admin_bp.route("/tests/<int:test_id>/delete", methods=["POST"])
def test_delete(test_id):
    test = Test.query.get_or_404(test_id)
    module_id = test.module_id
    course_id = test.course_id
    db.session.delete(test)
    db.session.commit()
    flash("Тест удалён", "success")
    if module_id:
        return redirect(url_for("admin.module_tests", module_id=module_id))
    return redirect(url_for("admin.course_tests", course_id=course_id))


@admin_bp.route("/tests/<int:test_id>/questions")
def questions_list(test_id):
    test = Test.query.get_or_404(test_id)
    questions = Question.query.filter_by(test_id=test.id).order_by(Question.order_index).all()
    return render_template("admin_questions.html", test=test, questions=questions)


@admin_bp.route("/tests/<int:test_id>/questions/create", methods=["GET", "POST"])
def question_create(test_id):
    test = Test.query.get_or_404(test_id)
    form = QuestionForm()
    if form.validate_on_submit():
        max_order = db.session.query(db.func.max(Question.order_index)).filter_by(test_id=test.id).scalar() or 0
        q = Question(
            test_id=test.id,
            text=form.text.data,
            type=form.type.data,
            points=form.points.data,
            order_index=max_order + 1,
        )
        db.session.add(q)
        db.session.commit()
        flash("Вопрос создан. Теперь добавьте варианты ответов.", "success")
        return redirect(url_for("admin.answers_manage", question_id=q.id))
    return render_template("admin_question_form.html", form=form, test=test)


@admin_bp.route("/questions/<int:question_id>/edit", methods=["GET", "POST"])
def question_edit(question_id):
    question = Question.query.get_or_404(question_id)
    form = QuestionForm(obj=question)
    if form.validate_on_submit():
        question.text = form.text.data
        question.type = form.type.data
        question.points = form.points.data
        db.session.commit()
        flash("Вопрос обновлён", "success")
        return redirect(url_for("admin.answers_manage", question_id=question.id))
    return render_template("admin_question_form.html", form=form, test=question.test, question=question)


@admin_bp.route("/questions/<int:question_id>/delete", methods=["POST"])
def question_delete(question_id):
    question = Question.query.get_or_404(question_id)
    test_id = question.test_id
    db.session.delete(question)
    db.session.commit()
    flash("Вопрос удалён", "success")
    return redirect(url_for("admin.questions_list", test_id=test_id))


@admin_bp.route("/questions/<int:question_id>/answers", methods=["GET", "POST"])
def answers_manage(question_id):
    question = Question.query.get_or_404(question_id)
    if request.method == "POST":
        AnswerOption.query.filter_by(question_id=question.id).delete()
        for i in range(1, 7):  # до 6 вариантов
            text = request.form.get(f"opt_text_{i}")
            is_correct = bool(request.form.get(f"opt_correct_{i}"))
            if text and text.strip():
                opt = AnswerOption(question_id=question.id, text=text.strip(), is_correct=is_correct)
                db.session.add(opt)
        db.session.commit()
        flash("Варианты ответов сохранены", "success")
        return redirect(url_for("admin.questions_list", test_id=question.test_id))

    options = AnswerOption.query.filter_by(question_id=question.id).all()
    # Заполняем до 6 вариантов
    display_options = list(options)
    while len(display_options) < 6:
        display_options.append(None)
    return render_template("admin_answers_manage.html", question=question, options=display_options[:6])
