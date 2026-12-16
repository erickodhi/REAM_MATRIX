from datetime import datetime
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash

# Initialize the SQLAlchemy extension
db = SQLAlchemy()


class School(db.Model):
    """Represents a registered institution (tenant) on the platform."""
    __tablename__ = 'school'
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False, unique=True)
    code = db.Column(db.String(50), unique=True, nullable=False)
    is_active = db.Column(db.Boolean, default=True)  # True = Active, False = Suspended for non-payment
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    # Relationships to link data strictly to this school
    users = db.relationship('User', backref='school', lazy=True, cascade='all, delete-orphan')
    students = db.relationship('Student', backref='school', lazy=True, cascade='all, delete-orphan')
    forms = db.relationship('FormGrade', backref='school', lazy=True, cascade='all, delete-orphan')
    streams = db.relationship('Stream', backref='school', lazy=True, cascade='all, delete-orphan')
    settings = db.relationship('SchoolSetting', backref='school', uselist=False, cascade='all, delete-orphan')


class SchoolSetting(db.Model):
    """Tracks active term and academic year parameters for an institution."""
    __tablename__ = 'school_setting'
    
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=False, unique=True)
    current_term = db.Column(db.String(20), default='Term 1')      # 'Term 1', 'Term 2', or 'Term 3'
    current_academic_year = db.Column(db.String(20), default='2026') # e.g., '2026'


class FormGrade(db.Model):
    """Custom forms or grades created by the school (e.g., Form 1, Grade 9)."""
    __tablename__ = 'form_grade'
    
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=False)
    name = db.Column(db.String(50), nullable=False)


class Stream(db.Model):
    """Custom streams created by the school (e.g., East, North, Blue)."""
    __tablename__ = 'stream'
    
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=False)
    name = db.Column(db.String(50), nullable=False)


class User(db.Model, UserMixin):
    """Platform users including Super Admin and school-level staff."""
    __tablename__ = 'user'
    
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    # Roles: 'super_admin', 'school_admin', 'hoi', 'ream_collection', 'exam_officer', 'librarian', 'lab_tech'
    role = db.Column(db.String(50), nullable=False)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Student(db.Model):
    __tablename__ = 'student'
    
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=False)
    admission_no = db.Column(db.String(50), nullable=False)
    full_name = db.Column(db.String(100), nullable=False)
    gender = db.Column(db.String(10), nullable=False)
    form_grade = db.Column(db.String(50), nullable=False)
    stream = db.Column(db.String(50), nullable=False)
    enrollment_term = db.Column(db.String(20), nullable=False)
    academic_year = db.Column(db.String(20), nullable=False)
    term_1_status = db.Column(db.String(20), default='Pending')
    term_2_status = db.Column(db.String(20), default='Pending')
    term_3_status = db.Column(db.String(20), default='Pending')
    account_owed = db.Column(db.Integer, default=3)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Ensure admission number is unique per school PER academic year (allows multi-year history)
    __table_args__ = (
        db.UniqueConstraint('school_id', 'admission_no', 'academic_year', name='_school_adm_year_uc'),
    )

    def get_active_book_entries(self):
        """
        Returns a list of dicts for every active ('issued' or 'lost') BookCopy
        linked to this student either via a group loan or individually, flagging
        group loans so clearance forms clearly indicate 'Group'.
        """
        entries = []
        seen_copy_ids = set()

        for gm in getattr(self, 'group_book_loans', []):
            copy = gm.copy
            if copy and copy.id not in seen_copy_ids and copy.status in ('issued', 'lost'):
                seen_copy_ids.add(copy.id)
                entries.append({
                    'copy': copy,
                    'is_group': True,
                    'group_label': gm.group_label or 'Group',
                    'loan_type': 'Group'
                })

        for copy in getattr(self, 'borrowed_books', []):
            if copy.id not in seen_copy_ids and copy.status in ('issued', 'lost'):
                seen_copy_ids.add(copy.id)
                has_group = bool(getattr(copy, 'group_members', []))
                first_label = copy.group_members[0].group_label if has_group else None
                entries.append({
                    'copy': copy,
                    'is_group': has_group,
                    'group_label': first_label or ('Group' if has_group else None),
                    'loan_type': 'Group' if has_group else 'Individual'
                })

        return entries

    @property
    def has_library_clearance_block(self):
        return len(self.get_active_book_entries()) > 0


class ExamRequisition(db.Model):
    __tablename__ = 'exam_requisitions'
    
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=False)
    academic_year = db.Column(db.String(20), nullable=False, default='2026')  # Isolates requisitions per year
    
    department_subject = db.Column(db.String(150), nullable=False)
    teacher_name = db.Column(db.String(100), nullable=False)
    purpose = db.Column(db.String(150), nullable=False)
    form_grade = db.Column(db.String(50), nullable=False)
    num_students = db.Column(db.Integer, nullable=False)
    sheets_per_student = db.Column(db.Integer, nullable=False)
    
    padding_sheets = db.Column(db.Integer, default=100)
    total_sheets_required = db.Column(db.Integer, nullable=False)
    full_reams_to_issue = db.Column(db.Integer, nullable=False)
    leftover_loose_sheets = db.Column(db.Integer, nullable=False)
    
    sheets_returned = db.Column(db.Integer, default=0)
    
    # Flag to track direct loose sheet disbursements
    is_loose_disbursement = db.Column(db.Boolean, default=False)
    
    status = db.Column(db.String(20), default='Pending')
    date_requested = db.Column(db.DateTime, default=datetime.utcnow)
    
    school = db.relationship('School', backref=db.backref('exam_requisitions', lazy=True))


class StoreCollection(db.Model):
    __tablename__ = 'store_collections'
    
    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=False)
    academic_year = db.Column(db.String(20), nullable=False, default='2026')  # Isolates store additions per year
    
    sheets_added = db.Column(db.Integer, nullable=False)  # Total sheets or reams converted to sheets
    date_collected = db.Column(db.DateTime, default=datetime.utcnow)
    collected_by = db.Column(db.String(100), nullable=True)


# ==============================================================================
# PHASE 1: LIBRARY & BOOK PROCUREMENT / HANDOVER CHAIN MODELS
# Workflow: HOI (Entry) -> School Admin (Serialization) -> Librarian (Receipt)
# ==============================================================================

class BookBatch(db.Model):
    """
    Tracks a batch of books registered by the Principal (HOI), serialized by the
    School Admin, and confirmed received by the Librarian.
    """
    __tablename__ = 'book_batches'

    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=False)
    academic_year = db.Column(db.String(20), nullable=False, default='2026')

    # Step 1: Entered by Principal (HOI)
    title = db.Column(db.String(150), nullable=False)          # e.g., "KLB Secondary Mathematics Form 3"
    subject = db.Column(db.String(100), nullable=True)         # Optional subject tag e.g., "Mathematics"
    expected_qty = db.Column(db.Integer, nullable=False)       # Quantity purchased/logged by HOI
    replacement_cost = db.Column(db.Float, default=0.0)        # Optional cost in KES if a copy is lost

    # Step 2: Updated by School Admin during serialization
    serialized_qty = db.Column(db.Integer, default=0)          # How many serial numbers Admin has assigned

    # Step 3: Updated by Librarian upon physical count and receipt
    received_qty = db.Column(db.Integer, default=0)            # Actual physical quantity confirmed by Librarian

    # Handover status visible on HOI dashboard:
    # 'pending_serials'      -> Logged by HOI, waiting for School Admin to assign serial numbers
    # 'not_received'         -> Serialized by Admin, waiting for Librarian to confirm receipt (Red)
    # 'submitted_to_library' -> Confirmed received by Librarian (Green)
    status = db.Column(db.String(30), default='pending_serials', nullable=False)

    # Audit trail fields
    created_by = db.Column(db.String(100), nullable=True)      # HOI username who logged the batch
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    received_by = db.Column(db.String(100), nullable=True)     # Librarian username who confirmed receipt
    received_at = db.Column(db.DateTime, nullable=True)

    # Relationships
    school = db.relationship('School', backref=db.backref('book_batches', lazy=True, cascade='all, delete-orphan'))
    copies = db.relationship('BookCopy', backref='batch', lazy=True, cascade='all, delete-orphan')


class BookCopy(db.Model):
    """
    Represents an individual serialized physical book copy belonging to a BookBatch.
    Tracks student issuance, returns, and lost status for clearance verification.
    """
    __tablename__ = 'book_copies'

    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey('book_batches.id'), nullable=False)

    # Unique serial code assigned by School Admin (e.g., "MATH-F3-001")
    serial_number = db.Column(db.String(80), nullable=False)

    # Lifecycle status of this individual book copy:
    # 'pending_receipt' -> Serialized by Admin, waiting for Librarian to confirm batch receipt
    # 'available'       -> Received in library and sitting on the shelf ready for student issuance
    # 'issued'          -> Currently borrowed by a student (blocks student clearance until returned)
    # 'lost'            -> Reported lost/unreturned (blocks student clearance until settled)
    status = db.Column(db.String(30), default='pending_receipt', nullable=False)

    # False = "Don't Drop" (default once issued); True = "Drop" (Librarian marked to allow School Admin drop)
    allow_admin_drop = db.Column(db.Boolean, default=False, nullable=False)

    # Student borrower link (populated when status == 'issued' or 'lost')
    student_id = db.Column(db.Integer, db.ForeignKey('student.id'), nullable=True)
    issued_by = db.Column(db.String(100), nullable=True)       # Librarian username who issued the book
    issued_at = db.Column(db.DateTime, nullable=True)
    returned_at = db.Column(db.DateTime, nullable=True)
    condition_note = db.Column(db.String(200), nullable=True)  # Optional note on return/loss

    # Relationships
    school = db.relationship('School', backref=db.backref('book_copies', lazy=True))
    student = db.relationship('Student', backref=db.backref('borrowed_books', lazy=True))

    # Ensure each serial number is unique within a single school
    __table_args__ = (
        db.UniqueConstraint('school_id', 'serial_number', name='_school_book_serial_uc'),
    )


class GroupLoanMember(db.Model):
    """
    Links multiple students to the same issued BookCopy serial(s) for group sharing
    so every member in the group reflects the captured serial number(s).
    """
    __tablename__ = 'group_loan_members'

    id = db.Column(db.Integer, primary_key=True)
    school_id = db.Column(db.Integer, db.ForeignKey('school.id'), nullable=False)
    copy_id = db.Column(db.Integer, db.ForeignKey('book_copies.id'), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey('student.id'), nullable=False)
    group_label = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    school = db.relationship('School', backref=db.backref('group_loan_members', lazy=True))
    copy = db.relationship('BookCopy', backref=db.backref('group_members', lazy=True, cascade='all, delete-orphan'))
    student = db.relationship('Student', backref=db.backref('group_book_loans', lazy=True))

    __table_args__ = (
        db.UniqueConstraint('copy_id', 'student_id', name='_copy_group_student_uc'),
    )