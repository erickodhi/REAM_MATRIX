from datetime import datetime
from functools import wraps
from flask import Blueprint, render_template, redirect, url_for, request, flash
from flask_login import login_required, current_user
from ..models import db, School, SchoolSetting, Student, BookBatch, BookCopy, GroupLoanMember

# Isolated blueprint for all Phase 1 Library & Book Chain operations
library_bp = Blueprint('library', __name__, url_prefix='/library')


def library_role_required(allowed_roles):
    """Restricts access to specified roles within an active school tenant."""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated or current_user.school_id is None:
                flash('Unauthorized access. Please log in.', 'danger')
                return redirect(url_for('auth.login'))
            if current_user.role not in allowed_roles:
                flash('You do not have permission to access this library section.', 'danger')
                return redirect(url_for('auth.login'))
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def get_school_context(school_id):
    """Helper to fetch the current school and its active academic year/term settings."""
    school = School.query.get(school_id)
    settings = SchoolSetting.query.filter_by(school_id=school_id).first()
    if not settings:
        settings = SchoolSetting(school_id=school_id, current_term='Term 1', current_academic_year='2026')
        db.session.add(settings)
        db.session.commit()
    return school, settings


def _resolve_student_by_adm(school_id, admission_no, academic_year):
    """Finds a student in the school for the active academic year first, then latest fallback."""
    cleaned = (admission_no or '').strip()
    if not cleaned:
        return None
    student = Student.query.filter_by(
        school_id=school_id,
        admission_no=cleaned,
        academic_year=academic_year
    ).first()
    if not student:
        student = (
            Student.query
            .filter_by(school_id=school_id, admission_no=cleaned)
            .order_by(Student.id.desc())
            .first()
        )
    return student


# ==============================================================================
# STEP 1 OF BOOK CHAIN: PRINCIPAL (HOI) — REGISTER NEW BOOK TITLES & QUANTITIES
# ==============================================================================

@library_bp.route('/hoi-books', methods=['GET', 'POST'])
@login_required
@library_role_required(['hoi', 'school_admin'])
def hoi_books():
    """
    Allows the Principal (HOI) to register newly procured book titles and quantities,
    and monitor real-time handover status (Pending Serials -> Not Yet Received -> Submitted to Library).
    """
    school_id = current_user.school_id
    school, settings = get_school_context(school_id)

    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        subject = request.form.get('subject', '').strip()
        expected_qty_raw = request.form.get('expected_qty', '0').strip()
        replacement_cost_raw = request.form.get('replacement_cost', '0').strip()

        if not title:
            flash('Please enter the book title.', 'danger')
            return redirect(url_for('library.hoi_books'))

        try:
            expected_qty = int(expected_qty_raw)
            replacement_cost = float(replacement_cost_raw) if replacement_cost_raw else 0.0
        except ValueError:
            flash('Quantity and replacement cost must be valid numbers.', 'danger')
            return redirect(url_for('library.hoi_books'))

        if expected_qty <= 0:
            flash('Expected quantity must be greater than zero.', 'danger')
            return redirect(url_for('library.hoi_books'))

        new_batch = BookBatch(
            school_id=school_id,
            academic_year=settings.current_academic_year,
            title=title,
            subject=subject or None,
            expected_qty=expected_qty,
            replacement_cost=replacement_cost,
            serialized_qty=0,
            received_qty=0,
            status='pending_serials',
            created_by=current_user.username
        )
        db.session.add(new_batch)
        db.session.commit()

        flash(f'Book batch "{title}" ({expected_qty} copies) logged. Ready for School Admin serialization.', 'success')
        return redirect(url_for('library.hoi_books'))

    batches = BookBatch.query.filter_by(school_id=school_id).order_by(BookBatch.created_at.desc()).all()

    return render_template(
        'library/hoi_books.html',
        school=school,
        settings=settings,
        batches=batches
    )


# ==============================================================================
# STEP 2 OF BOOK CHAIN: SCHOOL ADMIN — ASSIGN SERIAL NUMBERS TO HOI BOOK BATCHES
# ==============================================================================

@library_bp.route('/admin-serialize', methods=['GET', 'POST'])
@login_required
@library_role_required(['school_admin'])
def admin_serialize():
    """
    Allows the School Admin to select a book title entered by the HOI from a dropdown
    and assign individual serial numbers (either via auto-range or manual list).
    """
    school_id = current_user.school_id
    school, settings = get_school_context(school_id)

    if request.method == 'POST':
        batch_id = request.form.get('batch_id', type=int)
        mode = request.form.get('mode', 'range')

        batch = BookBatch.query.filter_by(id=batch_id, school_id=school_id).first()
        if not batch:
            flash('Selected book batch was not found.', 'danger')
            return redirect(url_for('library.admin_serialize'))

        serials_to_add = []

        if mode == 'range':
            prefix = request.form.get('prefix', '').strip()
            start_num = request.form.get('start_num', type=int)
            count = request.form.get('count', type=int)
            pad_digits = request.form.get('pad_digits', 3, type=int)

            if not prefix or start_num is None or count is None or count <= 0:
                flash('Please provide a valid prefix, starting number, and count.', 'danger')
                return redirect(url_for('library.admin_serialize'))

            for i in range(count):
                num_str = str(start_num + i).zfill(pad_digits)
                serials_to_add.append(f"{prefix}{num_str}")
        else:
            raw_serials = request.form.get('manual_serials', '')
            for line in raw_serials.replace(',', '\n').splitlines():
                cleaned = line.strip()
                if cleaned:
                    serials_to_add.append(cleaned)

        if not serials_to_add:
            flash('No valid serial numbers were provided.', 'danger')
            return redirect(url_for('library.admin_serialize'))

        added_count = 0
        duplicate_count = 0
        initial_copy_status = 'available' if batch.status == 'submitted_to_library' else 'pending_receipt'

        for serial in serials_to_add:
            exists = BookCopy.query.filter_by(school_id=school_id, serial_number=serial).first()
            if exists:
                duplicate_count += 1
                continue

            copy = BookCopy(
                school_id=school_id,
                batch_id=batch.id,
                serial_number=serial,
                status=initial_copy_status
            )
            db.session.add(copy)
            added_count += 1

        batch.serialized_qty = BookCopy.query.filter_by(batch_id=batch.id).count()
        if batch.status == 'pending_serials' and added_count > 0:
            batch.status = 'not_received'

        db.session.commit()

        msg = f'Assigned {added_count} serial number(s) to "{batch.title}".'
        if duplicate_count:
            msg += f' ({duplicate_count} duplicate serials skipped.)'
        flash(msg, 'success' if added_count > 0 else 'warning')
        return redirect(url_for('library.admin_serialize'))

    batches = BookBatch.query.filter_by(school_id=school_id).order_by(BookBatch.created_at.desc()).all()
    recent_copies = BookCopy.query.filter_by(school_id=school_id).order_by(BookCopy.id.desc()).limit(30).all()

    return render_template(
        'library/admin_serialize.html',
        school=school,
        settings=settings,
        batches=batches,
        recent_copies=recent_copies
    )


@library_bp.route('/serial-copy/<int:copy_id>/edit', methods=['POST'])
@login_required
@library_role_required(['school_admin'])
def edit_serial_copy(copy_id):
    """
    School Admin only: Edits an unconfirmed BookCopy serial number before the
    Librarian confirms receipt of the batch.
    """
    school_id = current_user.school_id
    copy = BookCopy.query.filter_by(id=copy_id, school_id=school_id).first_or_404()
    batch = BookBatch.query.filter_by(id=copy.batch_id, school_id=school_id).first()

    if not batch or batch.status == 'submitted_to_library' or copy.status != 'pending_receipt' or copy.student_id is not None:
        flash(
            f'Cannot edit serial "{copy.serial_number}" because the batch has already been confirmed by the Librarian or is no longer pending receipt.',
            'danger'
        )
        return redirect(url_for('library.admin_serialize'))

    new_serial = request.form.get('serial_number', '').strip()
    if not new_serial:
        flash('Serial number cannot be empty.', 'danger')
        return redirect(url_for('library.admin_serialize'))

    duplicate = BookCopy.query.filter(
        BookCopy.school_id == school_id,
        BookCopy.serial_number == new_serial,
        BookCopy.id != copy.id
    ).first()
    if duplicate:
        flash(f'Serial number "{new_serial}" is already assigned to another book copy.', 'danger')
        return redirect(url_for('library.admin_serialize'))

    old_serial = copy.serial_number
    copy.serial_number = new_serial
    batch.serialized_qty = BookCopy.query.filter_by(batch_id=batch.id).count()

    db.session.commit()
    flash(f'Updated serial number from "{old_serial}" to "{new_serial}".', 'success')
    return redirect(url_for('library.admin_serialize'))


@library_bp.route('/serial-copy/<int:copy_id>/delete', methods=['POST'])
@login_required
@library_role_required(['school_admin'])
def delete_serial_copy(copy_id):
    """
    School Admin only: Deletes an unconfirmed BookCopy serial number before the
    Librarian confirms receipt of the batch.
    """
    school_id = current_user.school_id
    copy = BookCopy.query.filter_by(id=copy_id, school_id=school_id).first_or_404()
    batch = BookBatch.query.filter_by(id=copy.batch_id, school_id=school_id).first()

    if not batch or batch.status == 'submitted_to_library' or copy.status != 'pending_receipt' or copy.student_id is not None:
        flash(
            f'Cannot delete serial "{copy.serial_number}" because the batch has already been confirmed by the Librarian or is no longer pending receipt.',
            'danger'
        )
        return redirect(url_for('library.admin_serialize'))

    removed_serial = copy.serial_number
    db.session.delete(copy)
    db.session.flush()

    remaining_count = BookCopy.query.filter_by(batch_id=batch.id).count()
    batch.serialized_qty = remaining_count
    if remaining_count == 0 and batch.status == 'not_received':
        batch.status = 'pending_serials'

    db.session.commit()
    flash(f'Deleted unconfirmed serial number "{removed_serial}".', 'success')
    return redirect(url_for('library.admin_serialize'))


# ==============================================================================
# STEP 3 OF BOOK CHAIN: LIBRARIAN — RECEIVE BATCHES & ISSUE/RETURN STUDENT BOOKS
# ==============================================================================

@library_bp.route('/dashboard', methods=['GET'])
@login_required
@library_role_required(['librarian', 'school_admin', 'hoi'])
def dashboard():
    """
    Main Librarian Workspace:
1. Incoming serialized book batches awaiting physical count & 'Confirm Received'.
2. Student book issuance form (Individual + Group Issuance).
3. Active borrowed books ledger (including group loans) with Mark Returned / Mark Lost actions.
4. Available books on shelf grouped by Book Title.
    """
    school_id = current_user.school_id
    school, settings = get_school_context(school_id)
    search_query = request.args.get('search', '').strip()

    incoming_batches = BookBatch.query.filter_by(
        school_id=school_id,
        status='not_received'
    ).order_by(BookBatch.created_at.desc()).all()

    confirmed_batches = BookBatch.query.filter_by(
        school_id=school_id,
        status='submitted_to_library'
    ).order_by(BookBatch.received_at.desc()).all()

    available_copies = (
        BookCopy.query
        .join(BookBatch, BookCopy.batch_id == BookBatch.id)
        .filter(BookCopy.school_id == school_id, BookCopy.status == 'available')
        .order_by(BookBatch.title.asc(), BookCopy.serial_number.asc())
        .all()
    )

    shelf_by_title = {}
    for copy in available_copies:
        title_key = copy.batch.title
        if title_key not in shelf_by_title:
            shelf_by_title[title_key] = {
                'title': copy.batch.title,
                'subject': copy.batch.subject,
                'available_count': 0
            }
        shelf_by_title[title_key]['available_count'] += 1

    shelf_summary = sorted(shelf_by_title.values(), key=lambda item: item['title'].lower())

    GroupStudent = db.aliased(Student)

    # Include group members in active loans and search so any member reflects captured serials
    issued_query = (
        BookCopy.query
        .join(BookBatch, BookCopy.batch_id == BookBatch.id)
        .outerjoin(Student, BookCopy.student_id == Student.id)
        .outerjoin(GroupLoanMember, GroupLoanMember.copy_id == BookCopy.id)
        .outerjoin(GroupStudent, GroupLoanMember.student_id == GroupStudent.id)
        .filter(BookCopy.school_id == school_id, BookCopy.status.in_(['issued', 'lost']))
    )
    if search_query:
        issued_query = issued_query.filter(
            db.or_(
                Student.admission_no.ilike(f'%{search_query}%'),
                Student.full_name.ilike(f'%{search_query}%'),
                GroupStudent.admission_no.ilike(f'%{search_query}%'),
                GroupStudent.full_name.ilike(f'%{search_query}%'),
                GroupLoanMember.group_label.ilike(f'%{search_query}%'),
                BookCopy.condition_note.ilike(f'%{search_query}%'),
                BookCopy.serial_number.ilike(f'%{search_query}%'),
                BookBatch.title.ilike(f'%{search_query}%')
            )
        )
    active_loans = issued_query.distinct().order_by(BookCopy.issued_at.desc()).all()

    total_available = len(available_copies)
    total_issued = sum(1 for c in active_loans if c.status == 'issued')
    total_lost = sum(1 for c in active_loans if c.status == 'lost')

    school_students = (
        Student.query
        .filter_by(school_id=school_id)
        .order_by(Student.admission_no.asc())
        .all()
    )
    students_lookup = [
        {
            'admission_no': (s.admission_no or '').strip(),
            'full_name': s.full_name,
            'class_label': f"{s.form_grade or ''} {s.stream or ''}".strip() or '—',
            'academic_year': s.academic_year or ''
        }
        for s in school_students
    ]

    return render_template(
        'library/dashboard.html',
        school=school,
        settings=settings,
        incoming_batches=incoming_batches,
        confirmed_batches=confirmed_batches,
        available_copies=available_copies,
        shelf_summary=shelf_summary,
        active_loans=active_loans,
        search_query=search_query,
        total_available=total_available,
        total_issued=total_issued,
        total_lost=total_lost,
        students_lookup=students_lookup
    )


@library_bp.route('/receive-batch/<int:batch_id>', methods=['POST'])
@login_required
@library_role_required(['librarian', 'school_admin'])
def receive_batch(batch_id):
    """
    Librarian enters the physical quantity received and clicks 'Confirm Received'.
    Flips the HOI's batch status to 'submitted_to_library' (Green) and makes copies available.
    """
    school_id = current_user.school_id
    batch = BookBatch.query.filter_by(id=batch_id, school_id=school_id).first_or_404()

    received_qty_raw = request.form.get('received_qty', '0').strip()
    try:
        received_qty = int(received_qty_raw)
    except ValueError:
        flash('Please enter a valid number for quantity received.', 'danger')
        return redirect(url_for('library.dashboard'))

    if received_qty <= 0:
        flash('Quantity received must be greater than zero.', 'danger')
        return redirect(url_for('library.dashboard'))

    batch.received_qty = received_qty
    batch.status = 'submitted_to_library'
    batch.received_by = current_user.username
    batch.received_at = datetime.utcnow()

    pending_copies = BookCopy.query.filter_by(
        school_id=school_id,
        batch_id=batch.id,
        status='pending_receipt'
    ).all()
    for copy in pending_copies:
        copy.status = 'available'

    db.session.commit()

    if received_qty != batch.expected_qty:
        flash(
            f'Confirmed receipt of {received_qty} copies of "{batch.title}" '
            f'(Note: HOI logged {batch.expected_qty} copies). Status updated to Submitted to Library.',
            'warning'
        )
    else:
        flash(f'Confirmed receipt of all {received_qty} copies of "{batch.title}". Status updated to Submitted to Library.', 'success')

    return redirect(url_for('library.dashboard'))


@library_bp.route('/issue-book', methods=['POST'])
@login_required
@library_role_required(['librarian'])
def issue_book():
    """Issues an available serialized book copy to an individual student (Librarian only)."""
    school_id = current_user.school_id
    _, settings = get_school_context(school_id)

    admission_no = request.form.get('admission_no', '').strip()
    copy_id = request.form.get('copy_id', type=int)

    if not admission_no or not copy_id:
        flash('Please enter a Student Admission Number and select a book copy.', 'danger')
        return redirect(url_for('library.dashboard'))

    student = _resolve_student_by_adm(school_id, admission_no, settings.current_academic_year)
    if not student:
        flash(f'No student found with Admission Number "{admission_no}".', 'danger')
        return redirect(url_for('library.dashboard'))

    copy = BookCopy.query.filter_by(id=copy_id, school_id=school_id, status='available').first()
    if not copy:
        flash('Selected book copy is no longer available.', 'danger')
        return redirect(url_for('library.dashboard'))

    GroupLoanMember.query.filter_by(copy_id=copy.id, school_id=school_id).delete()

    copy.status = 'issued'
    copy.student_id = student.id
    copy.issued_by = current_user.username
    copy.issued_at = datetime.utcnow()
    copy.returned_at = None
    copy.allow_admin_drop = False
    copy.condition_note = None

    db.session.commit()

    flash(f'Issued "{copy.batch.title}" (Serial: {copy.serial_number}) to {student.full_name} ({student.admission_no}). Marked as Don\'t Drop by default.', 'success')
    return redirect(url_for('library.dashboard'))


@library_bp.route('/issue-group', methods=['POST'])
@login_required
@library_role_required(['librarian'])
def issue_group():
    """
    Issues one or more available serialized copies to a group of students so the
    captured serial number(s) are reflected across all group members (Librarian only).
    """
    school_id = current_user.school_id
    _, settings = get_school_context(school_id)

    raw_adms = request.form.get('admission_nos', '')
    group_label = request.form.get('group_label', '').strip() or None
    raw_copy_ids = request.form.get('copy_ids', '').strip()
    book_title = request.form.get('book_title', '').strip()
    quantity = request.form.get('quantity', type=int) or 0

    adm_tokens = []
    seen_adm = set()
    for tok in raw_adms.replace(',', '\n').replace(';', '\n').replace(' ', '\n').splitlines():
        cleaned = tok.strip()
        if cleaned and cleaned.lower() not in seen_adm:
            seen_adm.add(cleaned.lower())
            adm_tokens.append(cleaned)

    if not adm_tokens:
        flash('Please enter at least one student admission number for the group.', 'danger')
        return redirect(url_for('library.dashboard'))

    resolved_students = []
    missing_adms = []
    for adm in adm_tokens:
        st = _resolve_student_by_adm(school_id, adm, settings.current_academic_year)
        if st:
            resolved_students.append(st)
        else:
            missing_adms.append(adm)

    if missing_adms:
        flash(f'Student admission number(s) not found: {", ".join(missing_adms)}.', 'danger')
        return redirect(url_for('library.dashboard'))

    copies_to_issue = []
    if raw_copy_ids:
        requested_ids = []
        for piece in raw_copy_ids.split(','):
            piece = piece.strip()
            if piece.isdigit():
                requested_ids.append(int(piece))

        if requested_ids:
            found_copies = (
                BookCopy.query
                .filter(
                    BookCopy.school_id == school_id,
                    BookCopy.id.in_(requested_ids),
                    BookCopy.status == 'available'
                )
                .all()
            )
            copy_map = {c.id: c for c in found_copies}
            for cid in requested_ids:
                if cid in copy_map:
                    copies_to_issue.append(copy_map[cid])

    if not copies_to_issue and book_title and quantity > 0:
        copies_to_issue = (
            BookCopy.query
            .join(BookBatch, BookCopy.batch_id == BookBatch.id)
            .filter(
                BookCopy.school_id == school_id,
                BookBatch.title == book_title,
                BookCopy.status == 'available'
            )
            .order_by(BookCopy.serial_number.asc())
            .limit(quantity)
            .all()
        )
        if len(copies_to_issue) < quantity:
            flash(
                f'Only {len(copies_to_issue)} available copy/copies found for "{book_title}" (requested {quantity}).',
                'danger'
            )
            return redirect(url_for('library.dashboard'))

    if not copies_to_issue:
        flash('Please choose a book title and quantity (or serial copies) to issue to the group.', 'danger')
        return redirect(url_for('library.dashboard'))

    now = datetime.utcnow()
    note_text = f"Group: {group_label}" if group_label else "Group Issuance"
    issued_serials = []

    for copy in copies_to_issue:
        GroupLoanMember.query.filter_by(copy_id=copy.id, school_id=school_id).delete()

        copy.status = 'issued'
        copy.student_id = resolved_students[0].id
        copy.issued_by = current_user.username
        copy.issued_at = now
        copy.returned_at = None
        copy.allow_admin_drop = False
        copy.condition_note = note_text

        for st in resolved_students:
            db.session.add(
                GroupLoanMember(
                    school_id=school_id,
                    copy_id=copy.id,
                    student_id=st.id,
                    group_label=group_label
                )
            )
        issued_serials.append(copy.serial_number)

    db.session.commit()

    member_names = ", ".join(f"{s.full_name} ({s.admission_no})" for s in resolved_students)
    serial_list = ", ".join(issued_serials)
    flash(
        f'Group issued serial(s) [{serial_list}] across {len(resolved_students)} group member(s): {member_names}.',
        'success'
    )
    return redirect(url_for('library.dashboard'))


@library_bp.route('/return-book/<int:copy_id>', methods=['POST'])
@login_required
@library_role_required(['librarian'])
def return_book(copy_id):
    """Marks an issued or lost book as returned to the shelf (clears student liability, Librarian only)."""
    school_id = current_user.school_id
    copy = BookCopy.query.filter_by(id=copy_id, school_id=school_id).first_or_404()

    student_name = copy.student.full_name if copy.student else 'Group/Student'
    GroupLoanMember.query.filter_by(copy_id=copy.id, school_id=school_id).delete()

    copy.status = 'available'
    copy.student_id = None
    copy.returned_at = datetime.utcnow()
    copy.allow_admin_drop = False
    copy.condition_note = request.form.get('condition_note', '').strip() or None

    db.session.commit()
    flash(f'Book "{copy.batch.title}" ({copy.serial_number}) returned from {student_name} and placed back on shelf.', 'success')
    return redirect(url_for('library.dashboard'))


@library_bp.route('/mark-lost/<int:copy_id>', methods=['POST'])
@login_required
@library_role_required(['librarian'])
def mark_lost(copy_id):
    """Flags an issued book as lost (keeps it linked to the student/group so clearance remains blocked, Librarian only)."""
    school_id = current_user.school_id
    copy = BookCopy.query.filter_by(id=copy_id, school_id=school_id).first_or_404()

    copy.status = 'lost'
    copy.allow_admin_drop = False
    existing_note = (copy.condition_note or '').strip()
    custom_note = request.form.get('condition_note', '').strip()
    if custom_note:
        copy.condition_note = f"{existing_note} | {custom_note}" if existing_note else custom_note
    elif not existing_note:
        copy.condition_note = 'Reported lost'

    db.session.commit()
    student_name = copy.student.full_name if copy.student else 'Group/Student'
    flash(f'Book "{copy.batch.title}" ({copy.serial_number}) marked as LOST under {student_name}.', 'warning')
    return redirect(url_for('library.dashboard'))


@library_bp.route('/toggle-drop/<int:copy_id>', methods=['POST'])
@login_required
@library_role_required(['librarian'])
def toggle_drop(copy_id):
    """
    Librarian only: Toggles whether a non-lost issued copy is marked as "Drop" (True)
    or "Don't Drop" (False) for School Admin issuance correction.
    """
    school_id = current_user.school_id
    copy = BookCopy.query.filter_by(id=copy_id, school_id=school_id).first_or_404()

    if copy.status == 'lost':
        copy.allow_admin_drop = False
        db.session.commit()
        flash(f'Serial {copy.serial_number} is marked LOST and cannot be set to Drop.', 'danger')
        return redirect(url_for('library.dashboard'))

    allow_drop = request.form.get('allow_admin_drop') == 'on'
    copy.allow_admin_drop = allow_drop
    db.session.commit()

    state_label = 'Drop (School Admin can drop issuance)' if allow_drop else "Don't Drop (Locked from School Admin drop)"
    flash(f'Serial {copy.serial_number} updated to: {state_label}.', 'info')
    return redirect(url_for('library.dashboard'))


@library_bp.route('/drop-issuance/<int:copy_id>', methods=['POST'])
@login_required
@library_role_required(['school_admin'])
def drop_issuance(copy_id):
    """
    School Admin only: Drops a mistaken book issuance only when the book is NOT marked 'lost'
    and the Librarian has explicitly flagged it as 'Drop' (allow_admin_drop == True).
    """
    school_id = current_user.school_id
    copy = BookCopy.query.filter_by(id=copy_id, school_id=school_id).first_or_404()

    if copy.status == 'lost':
        flash(
            f'Cannot drop serial {copy.serial_number} because it is marked as LOST.',
            'danger'
        )
        return redirect(url_for('library.dashboard'))

    if not copy.allow_admin_drop:
        flash(
            f'Cannot drop serial {copy.serial_number} because it is marked as "Don\'t Drop". '
            f'The Librarian must mark it as "Drop" first.',
            'danger'
        )
        return redirect(url_for('library.dashboard'))

    student_label = (
        f"{copy.student.full_name} ({copy.student.admission_no})"
        if copy.student else "unassigned student"
    )
    serial = copy.serial_number
    title = copy.batch.title if copy.batch else 'Book'

    GroupLoanMember.query.filter_by(copy_id=copy.id, school_id=school_id).delete()

    copy.status = 'available'
    copy.student_id = None
    copy.issued_by = None
    copy.issued_at = None
    copy.returned_at = None
    copy.allow_admin_drop = False
    copy.condition_note = None

    db.session.commit()
    flash(f'Dropped mistaken issuance of "{title}" ({serial}) from {student_label}. Copy is available again.', 'success')
    return redirect(url_for('library.dashboard'))
@library_bp.route('/hoi-books/<int:batch_id>/edit', methods=['POST'])
@login_required
@library_role_required(['hoi', 'school_admin'])
def edit_hoi_book(batch_id):
    """Allows HOI/Admin to edit a registered book batch while still pending serials."""
    school_id = current_user.school_id
    batch = BookBatch.query.filter_by(id=batch_id, school_id=school_id).first_or_404()

    if batch.status != 'pending_serials' or (batch.serialized_qty or 0) > 0:
        flash(
            f'Cannot edit "{batch.title}" because serial numbers have already been assigned or handed over.',
            'danger'
        )
        return redirect(url_for('library.hoi_books'))

    title = request.form.get('title', '').strip()
    subject = request.form.get('subject', '').strip()
    expected_qty_raw = request.form.get('expected_qty', '0').strip()
    replacement_cost_raw = request.form.get('replacement_cost', '0').strip()

    if not title:
        flash('Book title cannot be empty.', 'danger')
        return redirect(url_for('library.hoi_books'))

    try:
        expected_qty = int(expected_qty_raw)
        replacement_cost = float(replacement_cost_raw) if replacement_cost_raw else 0.0
    except ValueError:
        flash('Expected quantity and unit cost must be valid numbers.', 'danger')
        return redirect(url_for('library.hoi_books'))

    if expected_qty <= 0:
        flash('Expected quantity must be greater than zero.', 'danger')
        return redirect(url_for('library.hoi_books'))

    batch.title = title
    batch.subject = subject or None
    batch.expected_qty = expected_qty
    batch.replacement_cost = replacement_cost

    db.session.commit()
    flash(f'Updated book batch "{batch.title}" ({batch.expected_qty} copies).', 'success')
    return redirect(url_for('library.hoi_books'))


@library_bp.route('/hoi-books/<int:batch_id>/delete', methods=['POST'])
@login_required
@library_role_required(['hoi', 'school_admin'])
def delete_hoi_book(batch_id):
    """Allows HOI/Admin to delete a book batch that has not yet been serialized or received."""
    school_id = current_user.school_id
    batch = BookBatch.query.filter_by(id=batch_id, school_id=school_id).first_or_404()

    linked_copies = BookCopy.query.filter_by(school_id=school_id, batch_id=batch.id).count()
    if batch.status != 'pending_serials' or (batch.serialized_qty or 0) > 0 or linked_copies > 0:
        flash(
            f'Cannot delete "{batch.title}" because it already has serialized book copies or handover activity.',
            'danger'
        )
        return redirect(url_for('library.hoi_books'))

    title = batch.title
    db.session.delete(batch)
    db.session.commit()

    flash(f'Deleted book batch "{title}" from the registry.', 'success')
    return redirect(url_for('library.hoi_books'))
@library_bp.route('/hoi-books/clear-all', methods=['POST'])
@login_required
@library_role_required(['hoi'])
def clear_all_hoi_books():
    """
    HOI only: Clears all book batches and serialized copies for the current school
    after verifying there are no active issued or lost student book loans.
    """
    school_id = current_user.school_id

    confirm_text = request.form.get('confirm_clear', '').strip().upper()
    if confirm_text != 'CLEAR':
        flash('Please type CLEAR in the confirmation box to wipe all book batches and copies.', 'danger')
        return redirect(url_for('library.hoi_books'))

    active_loan_copies = (
        BookCopy.query
        .filter(
            BookCopy.school_id == school_id,
            BookCopy.status.in_(['issued', 'lost'])
        )
        .all()
    )
    if active_loan_copies:
        flash(
            f'Cannot clear book registry while {len(active_loan_copies)} copy/copies are still ISSUED or LOST. Resolve all student loans first.',
            'danger'
        )
        return redirect(url_for('library.hoi_books'))

    batch_count = BookBatch.query.filter_by(school_id=school_id).count()
    copy_count = BookCopy.query.filter_by(school_id=school_id).count()

    if batch_count == 0 and copy_count == 0:
        flash('There are no book batches or serialized copies to clear.', 'info')
        return redirect(url_for('library.hoi_books'))

    copy_ids = [c.id for c in BookCopy.query.filter_by(school_id=school_id).all()]
    if copy_ids:
        GroupLoanMember.query.filter(
            GroupLoanMember.school_id == school_id,
            GroupLoanMember.copy_id.in_(copy_ids)
        ).delete(synchronize_session=False)

    BookCopy.query.filter_by(school_id=school_id).delete(synchronize_session=False)
    BookBatch.query.filter_by(school_id=school_id).delete(synchronize_session=False)
    db.session.commit()

    flash(
        f'Cleared {batch_count} book batch(es) and {copy_count} serialized copy/copies for your school.',
        'success'
    )
    return redirect(url_for('library.hoi_books'))