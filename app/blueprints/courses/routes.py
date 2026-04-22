import io
import os
import uuid
from datetime import datetime

from flask import (
    render_template,
    redirect,
    url_for,
    flash,
    abort,
    request,
    send_file,
    current_app,
)
from flask_login import login_required, current_user

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from ...extensions import db, csrf
from ...models import (
    Course,
    CourseModule,
    Lesson,
    UserCourse,
    UserLessonProgress,
    Test,
    Question,
    AnswerOption,
    UserTestAttempt,
    Certificate,
    CertificateBranding,
    LessonBlock,
)

from . import courses_bp


# ==========================
#   ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ==========================

def ensure_enrolled(user, course):
    """Гарантируем, что пользователь записан на курс."""
    user_course = UserCourse.query.filter_by(user_id=user.id, course_id=course.id).first()
    if not user_course:
        user_course = UserCourse(
            user_id=user.id,
            course_id=course.id,
            status="enrolled",
            progress_percent=0,
        )
        db.session.add(user_course)
        db.session.commit()
    return user_course


def maybe_create_certificate(user, course):
    """Создаём сертификат, если его ещё нет."""
    existing = Certificate.query.filter_by(user_id=user.id, course_id=course.id).first()
    if existing:
        return existing

    code = f"{course.id}-{user.id}-{uuid.uuid4().hex[:8]}"
    cert = Certificate(
        user_id=user.id,
        course_id=course.id,
        certificate_code=code,
    )
    db.session.add(cert)
    db.session.commit()
    return cert


def recompute_course_progress(user, course):
    """Пересчитывает прогресс курса для пользователя."""
    user_course = ensure_enrolled(user, course)

    total_lessons = (
        Lesson.query
        .join(CourseModule, Lesson.module_id == CourseModule.id)
        .filter(CourseModule.course_id == course.id)
        .count()
    )
    completed_lessons = (
        UserLessonProgress.query
        .join(Lesson, UserLessonProgress.lesson_id == Lesson.id)
        .join(CourseModule, Lesson.module_id == CourseModule.id)
        .filter(
            UserLessonProgress.user_id == user.id,
            UserLessonProgress.is_completed.is_(True),
            CourseModule.course_id == course.id,
        )
        .count()
    )

    if total_lessons > 0:
        user_course.progress_percent = int(completed_lessons / total_lessons * 100)
        if user_course.progress_percent > 0 and user_course.status == "enrolled":
            user_course.status = "in_progress"
        if completed_lessons >= total_lessons:
            user_course.status = "completed"
    else:
        user_course.progress_percent = 0

    db.session.commit()
    return user_course, total_lessons, completed_lessons


# ==========================
#   СЕРТИФИКАТЫ (PDF)
# ==========================

@courses_bp.route("/certificate/<int:cert_id>/pdf")
@login_required
def certificate_pdf(cert_id):
    cert = Certificate.query.get_or_404(cert_id)

    if cert.user_id != current_user.id and not current_user.is_admin():
        abort(403)

    branding = CertificateBranding.get_singleton()
    issued_date = cert.issue_date

    font_name = "Helvetica"
    try:
        font_path = os.path.join(current_app.root_path, "static", "fonts", "DejaVuSans.ttf")
        if os.path.exists(font_path):
            pdfmetrics.registerFont(TTFont("DejaVuSans", font_path))
            font_name = "DejaVuSans"
    except Exception:
        pass

    buffer = io.BytesIO()
    page_width, page_height = A4
    c = canvas.Canvas(buffer, pagesize=A4)

    margin = 20 * mm

    c.setStrokeColor(colors.HexColor("#0EA5E9"))
    c.setLineWidth(2)
    c.roundRect(
        margin / 2,
        margin / 2,
        page_width - margin,
        page_height - margin,
        10 * mm,
        stroke=1,
        fill=0,
    )

    c.setFont(font_name, 10)
    c.setFillColor(colors.HexColor("#94A3B8"))
    c.drawString(margin, page_height - margin, "Официальный документ")

    company_name = branding.company_name if branding.company_name else "Aksim Cources"
    company_subtitle = branding.company_subtitle or "Образовательная платформа Aksim Cources"

    c.setFont(font_name, 14)
    c.setFillColor(colors.HexColor("#0F172A"))
    c.drawString(margin, page_height - margin - 18, company_name)

    c.setFont(font_name, 9)
    c.setFillColor(colors.HexColor("#64748B"))
    c.drawString(margin, page_height - margin - 32, company_subtitle)

    code_text = f"Сертификат № {cert.certificate_code}"
    date_text = f"Выдан: {issued_date.strftime('%d.%m.%Y')}" if issued_date else "Дата выдачи: —"

    c.setFont(font_name, 9)
    c.setFillColor(colors.HexColor("#64748B"))
    c.drawRightString(page_width - margin, page_height - margin, code_text)
    c.drawRightString(page_width - margin, page_height - margin - 14, date_text)

    c.setFont(font_name, 24)
    c.setFillColor(colors.HexColor("#0F172A"))
    c.drawCentredString(page_width / 2, page_height - 120, "СЕРТИФИКАТ")

    c.setFont(font_name, 10)
    c.setFillColor(colors.HexColor("#64748B"))
    c.drawCentredString(page_width / 2, page_height - 145, "Настоящим подтверждается, что")

    owner_name = (
        cert.user.full_name
        if cert.user and getattr(cert.user, "full_name", None)
        else (cert.user.email if cert.user else "Участник курса")
    )
    c.setFont(font_name, 16)
    c.setFillColor(colors.HexColor("#0F172A"))
    c.drawCentredString(page_width / 2, page_height - 170, owner_name)

    c.setFont(font_name, 11)
    c.setFillColor(colors.HexColor("#475569"))
    course_line = f"успешно прошёл(а) обучение по программе «{cert.course.title}»"
    c.drawCentredString(page_width / 2, page_height - 200, course_line)

    c.setFont(font_name, 10)
    text_y = page_height - 225
    text_lines = [
        "в рамках которой изучил(а) материалы курса, прошёл(а) тематические модули и успешно сдал(а)",
        "итоговое тестирование, подтвердив необходимый уровень усвоения программы.",
    ]
    for line in text_lines:
        c.drawCentredString(page_width / 2, text_y, line)
        text_y -= 15

    info_y = page_height - 280
    c.setFont(font_name, 9)
    c.setFillColor(colors.HexColor("#64748B"))
    c.drawCentredString(
        page_width / 2,
        info_y,
        "Формат обучения: онлайн, с фиксацией прогресса и результатами тестирования.",
    )
    c.drawCentredString(
        page_width / 2,
        info_y - 14,
        "Сертификат может быть использован в портфолио и при отклике на вакансии.",
    )

    bottom_margin = 80
    director_title = branding.director_title or "Руководитель"
    director_name = branding.director_name or company_name

    c.setFont(font_name, 9)
    c.setFillColor(colors.HexColor("#64748B"))
    c.drawString(margin, bottom_margin + 40, f"{director_title} {company_name}")

    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.setLineWidth(1)
    c.line(margin, bottom_margin + 25, margin + 120, bottom_margin + 25)
    c.setFont(font_name, 8)
    c.setFillColor(colors.HexColor("#94A3B8"))
    if director_name:
        c.drawString(margin, bottom_margin + 15, director_name)
    else:
        c.drawString(margin, bottom_margin + 15, "(подпись)")

    center_x = page_width - margin - 60
    center_y = bottom_margin + 40
    radius_outer = 35
    radius_inner = 26

    c.setStrokeColor(colors.HexColor("#0EA5E9"))
    c.setLineWidth(2)
    c.circle(center_x, center_y, radius_outer, stroke=1, fill=0)

    c.setLineWidth(1)
    c.setStrokeColor(colors.HexColor("#38BDF8"))
    c.circle(center_x, center_y, radius_inner, stroke=1, fill=0)

    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont(font_name, 8)
    c.drawCentredString(center_x, center_y + 5, company_name)
    c.setFont(font_name, 6)
    c.setFillColor(colors.HexColor("#0369A1"))
    c.drawCentredString(center_x, center_y - 7, "Образовательные услуги")

    c.showPage()
    c.save()

    buffer.seek(0)
    filename = f"certificate_{cert.certificate_code or cert.id}.pdf"

    return send_file(
        buffer,
        as_attachment=True,
        download_name=filename,
        mimetype="application/pdf",
    )


# ==========================
#   КУРСЫ
# ==========================

@courses_bp.route("/course/<slug>")
@login_required
def course_detail(slug):
    course = Course.query.filter_by(slug=slug, is_published=True).first_or_404()
    modules = (
        CourseModule.query
        .filter_by(course_id=course.id)
        .order_by(CourseModule.order_index)
        .all()
    )

    user_course = None
    if current_user.is_authenticated:
        user_course = UserCourse.query.filter_by(
            user_id=current_user.id,
            course_id=course.id,
        ).first()

    return render_template(
        "course_detail.html",
        course=course,
        modules=modules,
        user_course=user_course,
    )


@courses_bp.route("/course/<slug>/enroll", methods=["POST"])
@login_required
@csrf.exempt
def enroll_course(slug):
    course = Course.query.filter_by(slug=slug, is_published=True).first_or_404()
    ensure_enrolled(current_user, course)
    flash("Вы записаны на курс", "success")
    return redirect(url_for("courses.course_learn", slug=slug))


@courses_bp.route("/course/<slug>/learn")
@login_required
def course_learn(slug):
    course = Course.query.filter_by(slug=slug, is_published=True).first_or_404()
    modules = (
        CourseModule.query
        .filter_by(course_id=course.id)
        .order_by(CourseModule.order_index)
        .all()
    )

    user_course, total_lessons, completed_lessons = recompute_course_progress(current_user, course)
    all_lessons_completed = total_lessons > 0 and completed_lessons >= total_lessons

    completed_lesson_ids = {
        p.lesson_id
        for p in UserLessonProgress.query.filter_by(
            user_id=current_user.id,
            is_completed=True,
        ).all()
    }

    return render_template(
        "course_learn.html",
        course=course,
        modules=modules,
        user_course=user_course,
        all_lessons_completed=all_lessons_completed,
        completed_lesson_ids=completed_lesson_ids,
        total_lessons=total_lessons,
        completed_lessons=completed_lessons,
    )


# ==========================
#   ТЕСТ
# ==========================

@courses_bp.route("/test/<int:test_id>", methods=["GET", "POST"])
@login_required
def take_test(test_id):
    """
    Прохождение теста (модульного или финального).
    Поддерживает одиночный и множественный выбор.
    """
    test = Test.query.get_or_404(test_id)

    course = None
    if test.course_id:
        course = test.course
    elif test.module_id:
        course = test.module.course

    user_course = None
    if course:
        user_course = ensure_enrolled(current_user, course)

        if test.type == "final":
            total_lessons = (
                Lesson.query
                .join(CourseModule, Lesson.module_id == CourseModule.id)
                .filter(CourseModule.course_id == course.id)
                .count()
            )
            completed_lessons = (
                UserLessonProgress.query
                .join(Lesson, UserLessonProgress.lesson_id == Lesson.id)
                .join(CourseModule, Lesson.module_id == CourseModule.id)
                .filter(
                    UserLessonProgress.user_id == current_user.id,
                    UserLessonProgress.is_completed.is_(True),
                    CourseModule.course_id == course.id,
                )
                .count()
            )

            if total_lessons == 0 or completed_lessons < total_lessons:
                flash(
                    "Финальный тест доступен только после прохождения всех модулей и уроков курса.",
                    "warning",
                )
                return redirect(url_for("courses.course_learn", slug=course.slug))

    # Проверка лимита попыток
    if test.max_attempts:
        attempts_count = UserTestAttempt.query.filter_by(
            user_id=current_user.id,
            test_id=test.id,
        ).count()
        if attempts_count >= test.max_attempts:
            # уже использованы все попытки — но если уже пройден, позволяем смотреть
            passed_attempt = UserTestAttempt.query.filter_by(
                user_id=current_user.id,
                test_id=test.id,
                is_passed=True,
            ).first()
            if not passed_attempt and request.method == "POST":
                flash("Вы исчерпали максимальное количество попыток для этого теста.", "danger")
                if course:
                    return redirect(url_for("courses.course_learn", slug=course.slug))
                return redirect(url_for("courses.dashboard"))

    questions = (
        Question.query
        .filter_by(test_id=test.id)
        .order_by(Question.order_index)
        .all()
    )

    if request.method == "POST":
        total_points = 0
        earned_points = 0

        for q in questions:
            total_points += q.points

            # Поддержка формата q_ID (из шаблона) и qID (для совместимости)
            raw_values = request.form.getlist(f"q_{q.id}")
            if not raw_values:
                raw_values = request.form.getlist(f"q{q.id}")

            try:
                chosen_ids = {int(v) for v in raw_values if v}
            except ValueError:
                chosen_ids = set()

            if not chosen_ids:
                continue

            correct_ids = {
                opt.id for opt in q.answer_options if opt.is_correct
            }

            if q.type == "single":
                # выбран один ответ (radio); начислим балл если он среди правильных
                if chosen_ids and chosen_ids.issubset(correct_ids) and len(chosen_ids) == 1:
                    earned_points += q.points
            elif q.type == "multiple":
                # начислим полный балл, только если выбраны ВСЕ правильные и ни одного неправильного
                if chosen_ids == correct_ids and correct_ids:
                    earned_points += q.points
            else:
                # fallback
                if chosen_ids.issubset(correct_ids) and correct_ids:
                    earned_points += q.points

        score_percent = int(earned_points / total_points * 100) if total_points > 0 else 0
        is_passed = score_percent >= test.pass_score_percent

        attempt = UserTestAttempt(
            user_id=current_user.id,
            test_id=test.id,
            score_percent=score_percent,
            is_passed=is_passed,
            finished_at=datetime.utcnow(),
        )
        db.session.add(attempt)
        db.session.commit()

        if course and is_passed and test.type == "final":
            if user_course:
                user_course.status = "completed"
                user_course.completed_at = datetime.utcnow()
                db.session.commit()
            maybe_create_certificate(current_user, course)

        if is_passed:
            flash(
                f"Тест пройден! Результат: {score_percent}% (проходной: {test.pass_score_percent}%)",
                "success",
            )
        else:
            flash(
                f"Тест не пройден. Результат: {score_percent}% (проходной: {test.pass_score_percent}%). "
                f"Вы можете попробовать ещё раз.",
                "warning",
            )

        if course:
            return redirect(url_for("courses.course_learn", slug=course.slug))
        return redirect(url_for("courses.dashboard"))

    return render_template(
        "take_test.html",
        test=test,
        questions=questions,
        course=course,
    )


# ==========================
#   УРОКИ
# ==========================

@courses_bp.route("/lesson/<int:lesson_id>/complete", methods=["POST"])
@login_required
@csrf.exempt
def complete_lesson(lesson_id):
    """Отметить урок как пройденный."""
    lesson = Lesson.query.get_or_404(lesson_id)
    course = lesson.module.course

    progress = UserLessonProgress.query.filter_by(
        user_id=current_user.id,
        lesson_id=lesson.id,
    ).first()

    if not progress:
        progress = UserLessonProgress(
            user_id=current_user.id,
            lesson_id=lesson.id,
            is_completed=True,
            completed_at=datetime.utcnow(),
        )
        db.session.add(progress)
    else:
        if not progress.is_completed:
            progress.is_completed = True
            progress.completed_at = datetime.utcnow()

    db.session.commit()

    recompute_course_progress(current_user, course)

    flash("Урок отмечен как пройденный", "success")
    return redirect(url_for("courses.lesson_view", slug=course.slug, lesson_id=lesson.id))


@courses_bp.route("/course/<slug>/lesson/<int:lesson_id>")
@login_required
def lesson_view(slug, lesson_id):
    """Просмотр конкретного урока внутри курса."""
    course = Course.query.filter_by(slug=slug, is_published=True).first_or_404()
    lesson = Lesson.query.get_or_404(lesson_id)

    if lesson.module.course_id != course.id:
        abort(404)

    user_course = ensure_enrolled(current_user, course)

    blocks = (
        LessonBlock.query
        .filter_by(lesson_id=lesson.id)
        .order_by(LessonBlock.order_index)
        .all()
    )
    modules = (
        CourseModule.query
        .filter_by(course_id=course.id)
        .order_by(CourseModule.order_index)
        .all()
    )

    # навигация: предыдущий/следующий урок в пределах курса
    all_lessons = []
    for m in modules:
        for l in sorted(m.lessons, key=lambda x: x.order_index):
            all_lessons.append(l)

    prev_lesson = None
    next_lesson = None
    for i, l in enumerate(all_lessons):
        if l.id == lesson.id:
            if i > 0:
                prev_lesson = all_lessons[i - 1]
            if i < len(all_lessons) - 1:
                next_lesson = all_lessons[i + 1]
            break

    completed_lesson_ids = {
        p.lesson_id
        for p in UserLessonProgress.query.filter_by(
            user_id=current_user.id,
            is_completed=True,
        ).all()
    }

    is_completed = lesson.id in completed_lesson_ids

    return render_template(
        "lesson_view.html",
        course=course,
        lesson=lesson,
        blocks=blocks,
        modules=modules,
        user_course=user_course,
        prev_lesson=prev_lesson,
        next_lesson=next_lesson,
        completed_lesson_ids=completed_lesson_ids,
        is_completed=is_completed,
    )


# ==========================
#   ЛИЧНЫЙ КАБИНЕТ / СЕРТИФИКАТЫ
# ==========================

@courses_bp.route("/dashboard")
@login_required
def dashboard():
    user_courses = UserCourse.query.filter_by(user_id=current_user.id).all()
    certificates = Certificate.query.filter_by(user_id=current_user.id).all()
    return render_template(
        "dashboard.html",
        user_courses=user_courses,
        certificates=certificates,
    )


@courses_bp.route("/certificates")
@login_required
def certificates():
    certificates_list = Certificate.query.filter_by(user_id=current_user.id).all()
    return render_template("certificates.html", certificates=certificates_list)


@courses_bp.route("/certificates/<int:cert_id>")
@login_required
def certificate_view(cert_id):
    certificate = Certificate.query.get_or_404(cert_id)

    if certificate.user_id != current_user.id and not current_user.is_admin():
        abort(403)

    branding = CertificateBranding.get_singleton()

    return render_template(
        "certificate_view.html",
        certificate=certificate,
        branding=branding,
    )
