import math
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.models import db, ExamRequisition, StoreCollection, Student, SchoolSetting

exam_bp = Blueprint('exam', __name__)

@exam_bp.route('/dashboard', methods=['GET', 'POST'])
@login_required
def dashboard():
    school_id = current_user.school_id
    
    # Get the school's active academic year so requisitions only affect the current year
    setting = SchoolSetting.query.filter_by(school_id=school_id).first()
    active_year = setting.current_academic_year if setting and setting.current_academic_year else '2026'
    
    # Fetch requisitions strictly for the active academic year
    requisitions = ExamRequisition.query.filter_by(
        school_id=school_id,
        academic_year=active_year
    ).order_by(ExamRequisition.date_requested.desc()).all()
    
    # 1. Calculate Total Collected for the active academic year (case-insensitive)
    t1_submitted = Student.query.filter_by(school_id=school_id, academic_year=active_year).filter(db.func.lower(Student.term_1_status) == 'submitted').count()
    t2_submitted = Student.query.filter_by(school_id=school_id, academic_year=active_year).filter(db.func.lower(Student.term_2_status) == 'submitted').count()
    t3_submitted = Student.query.filter_by(school_id=school_id, academic_year=active_year).filter(db.func.lower(Student.term_3_status) == 'submitted').count()
    
    total_collected_reams = t1_submitted + t2_submitted + t3_submitted
    total_collected = total_collected_reams * 500
    
    # 2. Calculate Total Issued (Only full reams pull from the main store inventory)
    total_issued = sum(
        r.full_reams_to_issue * 500 
        for r in requisitions 
        if r.status != 'Rejected' and not r.is_loose_disbursement
    )
    
    # 3. Calculate current loose leftover pool minus already disbursed loose sheets
    total_loose_generated = sum(
        r.leftover_loose_sheets for r in requisitions 
        if r.status in ['Pending', 'Approved', 'Issued'] and not r.is_loose_disbursement
    )
    
    total_loose_disbursed = sum(
        r.total_sheets_required for r in requisitions 
        if r.is_loose_disbursement and r.status != 'Rejected'
    )
    
    current_loose_leftovers = total_loose_generated - total_loose_disbursed
    
    available_balance = total_collected - total_issued
    
    # Handle Full Ream Requisition Submission from Verification Modal
    if request.method == 'POST' and request.form.get('action_type') == 'ream_requisition':
        # Safety Check 1: No collection made yet
        if total_collected <= 0:
            flash('Cannot process requisition: No paper reams have been collected into the store yet!', 'danger')
            return redirect(url_for('exam.dashboard'))
            
        num_students = int(request.form.get('num_students', 0))
        sheets_per_student = int(request.form.get('sheets_per_student', 0))
        exam_sheets = num_students * sheets_per_student
        padding_sheets = 100
        total_required = exam_sheets + padding_sheets
        
        full_reams = math.ceil(total_required / 500)
        required_sheets_from_store = full_reams * 500
        
        # Safety Check 2: Request exceeds total store inventory balance
        if required_sheets_from_store > available_balance:
            flash(f'Requisition exceeds store balance! Requested {full_reams} reams ({required_sheets_from_store} sheets), but only {available_balance} sheets remain in store.', 'danger')
            return redirect(url_for('exam.dashboard'))

        leftover_loose = required_sheets_from_store - total_required

        new_req = ExamRequisition(
            school_id=school_id,
            academic_year=active_year,  # Tag requisition with the active academic year
            department_subject=request.form.get('department_subject'),
            teacher_name=request.form.get('teacher_name'),
            purpose=request.form.get('purpose'),
            form_grade=request.form.get('form_grade'),
            num_students=num_students,
            sheets_per_student=sheets_per_student,
            padding_sheets=padding_sheets,
            total_sheets_required=total_required,
            full_reams_to_issue=full_reams,
            leftover_loose_sheets=leftover_loose,
            is_loose_disbursement=False,
            status='Approved'
        )
        db.session.add(new_req)
        db.session.commit()

        flash('Exam ream requisition successfully verified and approved!', 'success')
        return redirect(url_for('exam.dashboard'))

    return render_template(
        'exam/dashboard.html',
        requisitions=requisitions,
        total_collected=total_collected,
        total_issued=total_issued,
        current_loose_leftovers=current_loose_leftovers,
        available_balance=available_balance
    )

@exam_bp.route('/disburse-loose', methods=['POST'])
@login_required
def disburse_loose():
    school_id = current_user.school_id
    sheets_requested = int(request.form.get('sheets_requested', 0))
    
    # Get the school's active academic year
    setting = SchoolSetting.query.filter_by(school_id=school_id).first()
    active_year = setting.current_academic_year if setting and setting.current_academic_year else '2026'
    
    # Recalculate loose leftovers securely for the active academic year
    requisitions = ExamRequisition.query.filter_by(school_id=school_id, academic_year=active_year).all()
    current_loose_leftovers = sum(
        r.leftover_loose_sheets for r in requisitions 
        if r.status in ['Pending', 'Approved', 'Issued'] and not r.is_loose_disbursement
    )
    
    if sheets_requested > current_loose_leftovers:
        flash(f'Disbursement failed: Requested {sheets_requested} sheets exceeds available loose pool ({current_loose_leftovers} sheets).', 'danger')
        return redirect(url_for('exam.dashboard'))

    new_disburse = ExamRequisition(
        school_id=school_id,
        academic_year=active_year,  # Tag loose disbursement with the active academic year
        department_subject=request.form.get('department_subject'),
        teacher_name=request.form.get('teacher_name'),
        purpose=request.form.get('purpose'),
        form_grade=request.form.get('form_grade'),
        num_students=0,
        sheets_per_student=0,
        padding_sheets=0,
        total_sheets_required=sheets_requested,
        full_reams_to_issue=0,
        leftover_loose_sheets=0,
        is_loose_disbursement=True,
        status='Completed'
    )
    db.session.add(new_disburse)
    db.session.commit()
    flash(f'Successfully disbursed {sheets_requested} loose sheets from the store pool!', 'success')
    return redirect(url_for('exam.dashboard'))